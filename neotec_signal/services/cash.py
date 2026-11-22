"""Cash Lab: build inputs from ERPNext and run the Monte Carlo forecast."""

from __future__ import annotations

from dateutil.relativedelta import relativedelta

import frappe
from frappe.utils import add_days, getdate

from neotec_signal.engines import cash_sim, narrative
from neotec_signal.services import ai, registry


def opening_cash(company, as_of) -> float:
	val = frappe.db.sql(
		"""
		select sum(gle.debit - gle.credit) from `tabGL Entry` gle
		join `tabAccount` acc on acc.name = gle.account
		where gle.company = %s and gle.is_cancelled = 0 and gle.posting_date <= %s
			and acc.account_type in ('Bank', 'Cash')
		""", (company, as_of))
	return float(val[0][0] or 0) if val else 0.0


def open_items(company, doctype, party_field):
	rows = frappe.db.sql(
		f"""
		select name, {party_field} as party, coalesce(due_date, posting_date) as due_date,
			outstanding_amount * ifnull(conversion_rate, 1) as amount
		from `tab{doctype}`
		where company = %s and docstatus = 1 and outstanding_amount > 0
		""", (company,), as_dict=True)
	return [{"name": r.name, "party": r.party, "due_date": str(r.due_date), "amount": float(r.amount or 0)} for r in rows]


def payment_delays(company, as_of, lookback_days) -> dict:
	"""{'C::customer': [delay days, ...], 'S::supplier': [...]} for invoices settled
	in the lookback window. Delay = last settlement date - due date."""
	out = {}
	for doctype, prefix, party_field in (("Sales Invoice", "C", "customer"), ("Purchase Invoice", "S", "supplier")):
		rows = frappe.db.sql(
			f"""
			select inv.{party_field} as party, inv.due_date, max(ple.posting_date) as paid_on
			from `tab{doctype}` inv
			join `tabPayment Ledger Entry` ple on ple.against_voucher_type = %(dt)s and ple.against_voucher_no = inv.name
				and ple.voucher_no != inv.name and ple.delinked = 0
			where inv.company = %(c)s and inv.docstatus = 1 and inv.outstanding_amount <= 0 and inv.is_return = 0
				and inv.due_date is not null and inv.posting_date >= %(f)s
			group by inv.name, inv.{party_field}, inv.due_date
			""", {"dt": doctype, "c": company, "f": add_days(as_of, -int(lookback_days)), }, as_dict=True)
		for r in rows:
			if r.paid_on and r.due_date:
				out.setdefault(f"{prefix}::{r.party}", []).append((getdate(r.paid_on) - getdate(r.due_date)).days)
	return out


def recurring_items(company, start, weeks) -> list[dict]:
	end = add_days(start, weeks * 7)
	out = []
	step = {"Weekly": relativedelta(weeks=1), "Monthly": relativedelta(months=1),
		"Quarterly": relativedelta(months=3), "Annually": relativedelta(years=1)}
	for it in frappe.get_all("Recurring Cash Item", filters={"company": company, "enabled": 1},
			fields=["description", "direction", "amount", "frequency", "next_date", "end_date"]):
		d = getdate(it.next_date)
		sign = 1 if it.direction == "Inflow" else -1
		while d < getdate(end) and (not it.end_date or d <= getdate(it.end_date)):
			if d >= getdate(start):
				out.append({"date": str(d), "amount": sign * float(it.amount), "label": it.description})
			if it.frequency == "Once":
				break
			d = d + step[it.frequency]
	return out


def run(doc) -> None:
	with registry.run_logged("CASH_LAB", doc.company, lambda: ("Cash Forecast Run", doc.name)):
		s = frappe.get_cached_doc("Signal Settings")
		start = getdate(doc.start_date)
		weeks = int(doc.weeks or s.cash_weeks or 13)
		buffer = float(doc.buffer if doc.buffer is not None else (s.cash_buffer or 0))
		opening = opening_cash(doc.company, add_days(start, -1))
		ar = open_items(doc.company, "Sales Invoice", "customer")
		ap = open_items(doc.company, "Purchase Invoice", "supplier")
		delays = payment_delays(doc.company, start, s.delay_lookback_days or 365)
		fixed = recurring_items(doc.company, start, weeks)
		res = cash_sim.simulate(opening, start, weeks, ar, ap, delays, fixed, buffer,
			n_sims=int(doc.simulations or s.cash_simulations or 2000), pay_suppliers_on_time=bool(doc.suppliers_on_time))

		doc.opening_balance = opening
		doc.buffer = buffer
		doc.open_receivables = sum(i["amount"] for i in ar)
		doc.open_payables = sum(i["amount"] for i in ap)
		doc.overall_breach_prob = res["overall_breach_prob"] * 100
		doc.worst_week = res["worst_week"]["week"] if res["worst_week"] else None
		doc.worst_p10 = res["worst_week"]["p10"] if res["worst_week"] else None
		doc.set("forecast_weeks", [{**w, "breach_prob": w["breach_prob"] * 100} for w in res["weeks"]])
		prio = cash_sim.collection_priority(ar, delays, start)[:20]
		doc.set("collections", [{"customer": p["party"], "sales_invoice": p["name"], "due_date": p["due_date"],
			"amount": p["amount"], "expected_delay": p["expected_delay"],
			"expected_days_to_cash": p["expected_days_to_cash"]} for p in prio])
		cur = s.currency_label or "SAR"
		en = narrative.cash_text(res, buffer, cur, "en")
		ar_txt = narrative.cash_text(res, buffer, cur, "ar")
		facts = {"opening": round(opening), "buffer": round(buffer), "weakest_week": doc.worst_week,
			"weakest_week_p10": round(doc.worst_p10 or 0), "breach_probability_pct": round(doc.overall_breach_prob),
			"open_receivables": round(doc.open_receivables), "open_payables": round(doc.open_payables)}
		doc.narrative, doc.narrative_ar = ai.both(facts, en, ar_txt)
		doc.status = "Completed"
		doc.error = None


def run_all():
	for company in frappe.get_all("Statement Line Map", pluck="company"):
		doc = frappe.new_doc("Cash Forecast Run")
		doc.company = company
		doc.start_date = frappe.utils.today()
		doc.suppliers_on_time = 1
		doc.insert(ignore_permissions=True)
