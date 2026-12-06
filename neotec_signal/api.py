"""Whitelisted endpoints for the cockpit, forms and the ERP MCP Server."""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import add_days, today

ROLES = {"Signal Manager", "Signal User", "System Manager"}


def _guard(write: bool = False):
	roles = set(frappe.get_roles())
	allowed = {"Signal Manager", "System Manager"} if write else ROLES
	if not roles & allowed:
		frappe.throw(_("Not permitted: Neotec Signal role required."), frappe.PermissionError)


def _company(company=None):
	company = company or frappe.db.get_single_value("Signal Settings", "default_company") \
		or frappe.defaults.get_user_default("company")
	if not company:
		frappe.throw(_("Set a default company in Signal Settings."))
	frappe.has_permission("Company", "read", company, throw=True)
	return company


@frappe.whitelist()
def get_cockpit(company: str | None = None) -> dict:
	"""Everything the Signal Cockpit page shows, in one call."""
	_guard()
	company = _company(company)
	out = {"company": company, "currency": frappe.db.get_single_value("Signal Settings", "currency_label") or "SAR",
		"pulse": None, "health": None, "cash": None}

	pulses = frappe.get_all("Pulse Score", filters={"company": company, "pulse_date": [">=", add_days(today(), -120)]},
		fields=["name", "pulse_date", "score", "level"], order_by="pulse_date asc")
	out["pulse_trend"] = pulses
	if pulses:
		latest = frappe.get_doc("Pulse Score", pulses[-1].name)
		out["pulse"] = {"name": latest.name, "date": str(latest.pulse_date), "score": latest.score, "level": latest.level,
			"narrative": latest.narrative, "narrative_ar": latest.narrative_ar,
			"drivers": [{"line": d.line_code, "share": d.share, "direction": d.direction, "movement": d.movement,
				"typical": d.typical} for d in latest.drivers]}

	h = frappe.db.get_value("Financial Health Run", {"company": company, "status": "Completed"},
		["name", "grade", "altman_z", "altman_zone", "piotroski_score", "beneish_score", "beneish_flag",
			"distress_signals", "eva_amount", "eva_spread", "roic_value", "wacc_used",
			"narrative", "narrative_ar", "creation"], as_dict=True, order_by="creation desc")
	if h:
		ratios = frappe.get_all("Financial Health Ratio", filters={"parent": h.name},
			fields=["period_label", "category", "ratio_code", "ratio_label", "unit", "value", "higher_is_better", "idx"],
			order_by="idx asc")
		h["ratios"] = ratios
	out["health"] = h

	c = frappe.db.get_value("Cash Forecast Run", {"company": company, "status": "Completed"},
		["name", "start_date", "opening_balance", "buffer", "overall_breach_prob", "worst_week", "worst_p10",
			"narrative", "narrative_ar"], as_dict=True, order_by="creation desc")
	if c:
		c["weeks"] = frappe.get_all("Cash Forecast Week", filters={"parent": c.name},
			fields=["week", "week_start", "p10", "p50", "p90", "breach_prob"], order_by="idx asc")
		c["collections"] = frappe.get_all("Cash Collection Priority", filters={"parent": c.name},
			fields=["customer", "sales_invoice", "amount", "expected_days_to_cash"], order_by="idx asc", limit=5)
	out["cash"] = c

	portfolios = []
	for pf in frappe.get_all("Treasury Portfolio", filters={"company": company},
			fields=["name", "currency", "market_value", "unrealised_gain", "last_snapshot"]):
		snap = None
		if pf.last_snapshot:
			snap = frappe.db.get_value("Portfolio Snapshot", pf.last_snapshot,
				["as_of", "return_ytd", "volatility", "sharpe", "max_drawdown", "var_amount", "breaches",
					"liquid_7d_pct", "money_weighted_return", "current_drawdown", "fi_modified_duration", "fi_dv01",
					"narrative", "narrative_ar", "series_json"], as_dict=True)
			if snap:
				snap["allocation"] = frappe.get_all("Portfolio Snapshot Holding", filters={"parent": pf.last_snapshot},
					fields=["instrument", "instrument_type", "market_value", "weight"], order_by="idx asc")
				snap["series"] = json.loads(snap.pop("series_json") or "{}")
		pf["snapshot"] = snap
		portfolios.append(pf)
	out["portfolios"] = portfolios

	out["registry"] = frappe.get_all("Signal Definition", fields=["name", "title", "status", "last_run", "last_status"],
		order_by="name asc")
	out["qr"] = {s: frappe.db.count("Purchase Invoice", {"company": company, "docstatus": ["<", 2], "signal_qr_status": s})
		for s in ("Verified", "Mismatch", "Invalid")}
	return out


@frappe.whitelist()
def run_pulse(company: str | None = None) -> dict:
	_guard(write=True)
	from neotec_signal.services import pulse, registry
	company = _company(company)
	with registry.run_logged("LEDGER_PULSE", company):
		res = pulse.compute(company)
	return {"latest": res.get("latest"), "message": res.get("message")}


@frappe.whitelist()
def run_health(company: str | None = None, period_type: str = "Fiscal Year", periods: int = 3) -> str:
	_guard(write=True)
	doc = frappe.get_doc({"doctype": "Financial Health Run", "company": _company(company), "period_type": period_type,
		"periods": int(periods), "to_date": today()}).insert()
	return doc.name


@frappe.whitelist()
def run_cash(company: str | None = None) -> str:
	_guard(write=True)
	doc = frappe.get_doc({"doctype": "Cash Forecast Run", "company": _company(company), "start_date": today(),
		"suppliers_on_time": 1}).insert()
	return doc.name


@frappe.whitelist()
def snapshot_portfolio(portfolio: str, as_of: str | None = None) -> str:
	_guard(write=True)
	frappe.has_permission("Treasury Portfolio", "read", portfolio, throw=True)
	from neotec_signal.services.portfolio import snapshot
	return snapshot(portfolio, as_of)


@frappe.whitelist()
def screen_instrument(instrument: str) -> dict:
	_guard(write=True)
	from neotec_signal.services.portfolio import screen_instrument as _screen
	return _screen(instrument)


@frappe.whitelist()
def auto_map(company: str) -> str:
	_guard(write=True)
	from neotec_signal.services.statements import auto_map as _auto
	return _auto(_company(company))


@frappe.whitelist()
def check_purchase_invoice_qr(name: str) -> dict:
	frappe.has_permission("Purchase Invoice", "write", name, throw=True)
	from neotec_signal.services.qr_verify import check
	doc = frappe.get_doc("Purchase Invoice", name)
	res = check(doc)
	if doc.docstatus < 2:
		frappe.db.set_value("Purchase Invoice", name, {"signal_qr_status": res["status"],
			"signal_qr_detail": res["detail"]}, update_modified=False)
	return {"status": res["status"], "detail": res["detail"]}


@frappe.whitelist()
def decode_qr(text: str) -> dict:
	"""Decode QR text without saving anything (used by the form button)."""
	_guard()
	from neotec_signal.engines import zatca_qr
	try:
		return {"ok": True, "fields": zatca_qr.decode(text)}
	except zatca_qr.QRError as exc:
		return {"ok": False, "error": str(exc)}
