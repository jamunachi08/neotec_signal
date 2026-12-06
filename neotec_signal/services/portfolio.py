"""Treasury portfolio: ledger integrity, valuation, risk, ladder, liquidity plans.

Integrity: every submit or cancel of a Treasury Transaction locks the portfolio
row (SELECT ... FOR UPDATE), replays the full candidate ledger with the FIFO
engine and refuses the change if any later sale would no longer be covered.
Two users selling the same units at the same moment cannot both succeed.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, today

from neotec_signal.engines import fifo, fixed_income, liquidation, narrative, sharia
from neotec_signal.engines import portfolio_metrics as pm
from neotec_signal.services import ai, registry

PLACEMENT_TYPES = ("Murabaha Deposit", "Time Deposit")
FIXED_TYPES = PLACEMENT_TYPES + ("Sukuk",)


# ------------------------------------------------------------------ ledger
def ledger_rows(portfolio: str, exclude: str | None = None) -> list[dict]:
	rows = frappe.get_all("Treasury Transaction", filters={"portfolio": portfolio, "docstatus": 1},
		fields=["name", "transaction_type", "instrument", "transaction_date", "qty", "price", "fees", "amount", "creation"],
		order_by="transaction_date asc, creation asc")
	out = []
	for i, r in enumerate(rows):
		if exclude and r.name == exclude:
			continue
		out.append(_row(r, i))
	return out


def _row(r, seq):
	return {"seq": seq, "name": r.get("name"), "type": r.get("transaction_type"), "instrument": r.get("instrument"),
		"date": str(r.get("transaction_date")), "qty": r.get("qty"), "price": r.get("price"),
		"fees": r.get("fees"), "amount": r.get("amount")}


def lock_portfolio(portfolio: str):
	frappe.db.sql("select name from `tabTreasury Portfolio` where name = %s for update", portfolio)


def validate_submit(doc):
	lock_portfolio(doc.portfolio)
	existing = ledger_rows(doc.portfolio, exclude=doc.name)
	if doc.transaction_type == "Maturity":
		before = fifo.replay(existing)
		pos = before.positions.get(doc.instrument)
		if not flt(doc.qty) and pos:
			doc.qty = float(pos.qty)
		if not flt(doc.price):
			doc.price = 1.0
	candidate = _row(doc.as_dict(), 10**9)
	err = fifo.validate_candidate(existing, candidate)
	if err:
		frappe.throw(_("This transaction would break the portfolio ledger: {0}").format(err), title=_("Ledger check"))
	if doc.transaction_type in ("Sell", "Maturity"):
		# realised gain of this row = change in total realised gain
		before_gain = fifo.replay(existing).realised_gain
		after_gain = fifo.replay(existing + [candidate]).realised_gain
		doc.realised_gain = float(after_gain - before_gain)


def validate_cancel(doc):
	lock_portfolio(doc.portfolio)
	rows = ledger_rows(doc.portfolio)
	target = next((r["seq"] for r in rows if r["name"] == doc.name), None)
	err = fifo.validate_candidate(rows, remove_seq=target)
	if err:
		frappe.throw(_("Cancelling this transaction would leave a later sale uncovered: {0}").format(err),
			title=_("Ledger check"))


# ------------------------------------------------------------------ prices
def price_on(instrument: str, as_of) -> tuple[float | None, str | None]:
	r = frappe.db.sql("""select close, price_date from `tabSignal Price` where instrument = %s and price_date <= %s
		order by price_date desc limit 1""", (instrument, as_of))
	return (float(r[0][0]), str(r[0][1])) if r else (None, None)


def price_history(instruments, from_date, to_date) -> dict:
	out = {i: {} for i in instruments}
	if not instruments:
		return out
	for r in frappe.db.sql("""select instrument, price_date, close from `tabSignal Price`
			where instrument in %(i)s and price_date between %(f)s and %(t)s order by price_date""",
			{"i": tuple(instruments), "f": from_date, "t": to_date}, as_dict=True):
		out[r.instrument][str(r.price_date)] = float(r.close)
	return out


def on_price_change(doc, method=None):
	"""Keep the instrument's last price and daily volatility current."""
	last = frappe.db.sql("""select close, price_date from `tabSignal Price` where instrument=%s
		order by price_date desc limit 61""", doc.instrument)
	if not last:
		return
	closes = [float(x[0]) for x in reversed(last)]
	values = {"last_price": last[0][0], "last_price_date": last[0][1]}
	if len(closes) > 2:
		values["daily_volatility"] = pm.stdev(pm.simple_returns(closes)) * 100
	frappe.db.set_value("Signal Instrument", doc.instrument, values, update_modified=False)


def _accrual_valued(inst) -> bool:
	"""Placements always, and sukuk with no market prices loaded, are valued at
	principal plus accrued profit."""
	if inst.instrument_type in PLACEMENT_TYPES:
		return True
	if inst.instrument_type == "Sukuk" and inst.start_date and inst.maturity_date:
		return not frappe.db.exists("Signal Price", {"instrument": inst.name})
	return False


def _placement_unit_value(inst, as_of, last_income_date=None) -> float:
	"""Value per unit (principal 1) = 1 + profit accrued since start or last profit receipt."""
	if not inst.start_date or not inst.maturity_date:
		return 1.0
	since = max(getdate(inst.start_date), getdate(last_income_date)) if last_income_date else getdate(inst.start_date)
	acc = fixed_income.accrued_profit(1, inst.profit_rate or 0, since, inst.maturity_date, as_of, inst.day_count or "ACT/360")
	return 1.0 + float(acc)


# ------------------------------------------------------------------ snapshot
def snapshot(portfolio: str, as_of=None) -> str:
	as_of = getdate(as_of or today())
	pf = frappe.get_doc("Treasury Portfolio", portfolio)
	with registry.run_logged("TREASURY_RISK", pf.company, None):
		return _snapshot(pf, as_of)


def _snapshot(pf, as_of: date) -> str:
	settings = frappe.get_cached_doc("Signal Settings")
	rows = [r for r in ledger_rows(pf.name) if getdate(r["date"]) <= as_of]
	res = fifo.replay(rows)
	instruments = {n: frappe.get_cached_doc("Signal Instrument", n) for n in {r["instrument"] for r in rows}}
	last_income = {}
	for r in rows:
		if r["type"] in fifo.INCOME_TYPES:
			last_income[r["instrument"]] = r["date"]

	holdings, mv_map, groups = [], {}, {}
	placements = []
	liquid_7d = 0.0
	for name, pos in res.positions.items():
		inst = instruments[name]
		if _accrual_valued(inst):
			price = _placement_unit_value(inst, as_of, last_income.get(name))
		else:
			price, _d = price_on(name, as_of)
			if price is None:
				price = float(pos.avg_cost)
		qty, cost = float(pos.qty), float(pos.cost)
		mv = qty * price
		mv_map[name] = mv
		groups[name] = inst.sector or inst.instrument_type
		dtm = (getdate(inst.maturity_date) - as_of).days if inst.maturity_date else None
		if inst.instrument_type in FIXED_TYPES and inst.maturity_date and inst.start_date:
			placements.append({"name": name, "face": qty, "rate": inst.profit_rate or 0, "start": inst.start_date,
				"maturity": inst.maturity_date, "basis": inst.day_count or "ACT/360"})
		if (dtm is not None and dtm <= 7) or (inst.instrument_type in ("Equity", "Fund") and (inst.avg_daily_volume or 0) > 0):
			liquid_7d += mv
		holdings.append({"instrument": name, "instrument_type": inst.instrument_type, "qty": qty,
			"avg_cost": float(pos.avg_cost), "price": price, "market_value": mv, "cost": cost,
			"unrealised": mv - cost, "sector": inst.sector, "sharia_status": inst.sharia_status if inst.instrument_type == "Equity" else "",
			"days_to_maturity": dtm})
	w = pm.weights(mv_map)
	for h in holdings:
		h["weight"] = w.get(h["instrument"], 0) * 100
	total_mv = sum(mv_map.values())
	total_cost = sum(h["cost"] for h in holdings)

	# time-weighted series over the last year
	start = add_days(as_of, -366)
	dates, values, rets, bench_rets = _series(pf, rows, instruments, last_income, start, as_of)
	rf = flt(settings.risk_free_rate) / 100
	conf = flt(settings.var_confidence or 95) / 100
	horizon = int(settings.var_horizon_days or 1)
	ytd_idx = next((i for i, d in enumerate(dates[1:]) if d >= f"{as_of.year}-01-01"), None)
	ret_ytd = pm.cumulative_return(rets[ytd_idx:]) if ytd_idx is not None else None
	var_pct = pm.scale_var(pm.historical_var(rets, conf), horizon) if len(rets) >= 20 else None
	cvar_pct = pm.scale_var(pm.historical_cvar(rets, conf), horizon) if len(rets) >= 20 else None
	beta = alpha = None
	bench_1y = None
	if bench_rets and len(bench_rets) == len(rets) and len(rets) >= 20:
		beta, alpha, *_ = pm.beta_alpha(rets, bench_rets, rf)
		bench_1y = pm.cumulative_return(bench_rets)
	dd = pm.max_drawdown(values)[0] if values else None

	mwr = pm.xirr(_investor_flows(rows) + [(as_of, total_mv)]) if total_mv else None
	dds = pm.drawdown_statistics(values, dates) if len(values) > 2 else {}
	fi_stats = _rate_sensitivity(instruments, holdings, as_of)

	breaches = pm.limit_breaches(w, flt(pf.max_single_weight) / 100, groups, flt(pf.max_sector_weight) / 100)
	for h in holdings:
		if h["days_to_maturity"] is not None and h["days_to_maturity"] < 0 and h["instrument_type"] in FIXED_TYPES:
			breaches.append({"kind": "matured", "key": h["instrument"], "weight": h["weight"] / 100, "limit": 0,
				"days": -h["days_to_maturity"]})
	liquid_pct = liquid_7d / total_mv * 100 if total_mv else 0
	if pf.min_liquid_pct and total_mv and liquid_pct < flt(pf.min_liquid_pct):
		breaches.append({"kind": "liquidity", "key": "7-day liquid", "weight": liquid_pct / 100, "limit": flt(pf.min_liquid_pct) / 100})
	ladder = fixed_income.maturity_ladder(placements, as_of) if placements else []

	name = f"SNAP-{pf.name}-{as_of}"
	doc = frappe.get_doc("Portfolio Snapshot", name) if frappe.db.exists("Portfolio Snapshot", name) else frappe.new_doc("Portfolio Snapshot")
	doc.update({
		"portfolio": pf.name, "as_of": as_of, "currency": pf.currency,
		"market_value": total_mv, "cost_value": total_cost, "unrealised_gain": total_mv - total_cost,
		"realised_gain": float(res.realised_gain), "income_total": float(res.total_income),
		"liquid_7d_pct": liquid_pct,
		"return_ytd": ret_ytd * 100 if ret_ytd is not None else None,
		"return_1y": pm.cumulative_return(rets) * 100 if rets else None,
		"benchmark_return_1y": bench_1y * 100 if bench_1y is not None else None,
		"volatility": pm.annualised_volatility(rets) * 100 if len(rets) >= 20 else None,
		"sharpe": pm.sharpe_ratio(rets, rf) if len(rets) >= 20 else None,
		"sortino": pm.sortino_ratio(rets, rf) if len(rets) >= 20 else None,
		"max_drawdown": dd * 100 if dd is not None else None,
		"beta": beta, "alpha": alpha * 100 if alpha is not None else None,
		"var_amount": var_pct * total_mv if var_pct is not None else None,
		"cvar_amount": cvar_pct * total_mv if cvar_pct is not None else None,
		"var_basis": f"Historical, {conf * 100:.0f}% confidence, {horizon} day(s), {len(rets)} observations" if var_pct is not None else "Not enough history (20 days needed)",
		"concentration_hhi": pm.herfindahl(w),
		"weighted_profit_rate": float(fixed_income.weighted_average_rate(placements)) if placements else None,
		"breaches": "\n".join(_breach_text(b) for b in breaches) or None,
		"series_json": json.dumps({"dates": dates, "values": values}),
		"money_weighted_return": mwr * 100 if mwr is not None else None,
		"current_drawdown": dds.get("current_drawdown", 0) * 100 if dds else None,
		"ulcer_index": dds.get("ulcer_index"),
		"drawdown_days_to_trough": dds.get("days_to_trough"),
		"drawdown_days_to_recover": dds.get("days_to_recover"),
		"drawdown_recovered": 1 if dds.get("recovered") else 0,
		"calmar": dds.get("calmar"),
		"fi_value": fi_stats["value"], "fi_modified_duration": fi_stats["modified"],
		"fi_dv01": fi_stats["dv01"], "fi_convexity": fi_stats["convexity"],
	})
	doc.set("rate_shocks", [{"shift_bp": r["shift_bp"], "value_change": r["value_change"],
		"value_change_pct": r["value_change"] / fi_stats["value"] * 100 if fi_stats["value"] else 0}
		for r in fi_stats["ladder"]])
	doc.set("holdings", sorted(holdings, key=lambda h: -h["market_value"]))
	doc.set("ladder", [{"bucket": b["label"], "principal": float(b["principal"]), "profit": float(b["profit"]),
		"placements": b["count"]} for b in ladder if b["count"]])
	cur = pf.currency or "SAR"
	en = (f"Portfolio value {narrative.fmt_money(total_mv, cur)} against cost {narrative.fmt_money(total_cost, cur)}. "
		+ (f"One-year time-weighted return {pm.cumulative_return(rets) * 100:.1f}%. " if rets else "")
		+ (f"{conf * 100:.0f}% one-day VaR {narrative.fmt_money(doc.var_amount, cur)}. " if doc.var_amount else "")
		+ (f"Money-weighted return since inception {mwr * 100:.1f}% a year. " if mwr is not None else "")
		+ (f"Sukuk and placements: modified duration {fi_stats['modified']:.2f} years; a 1% rise in profit rates changes their value by {narrative.fmt_money(next((r['value_change'] for r in fi_stats['ladder'] if r['shift_bp'] == 100), 0), cur)}. " if fi_stats["modified"] else "")
		+ (f"{len(breaches)} limit breach(es). " if breaches else "All limits respected."))
	ar = (f"قيمة المحفظة {narrative.fmt_money(total_mv, cur)} مقابل تكلفة {narrative.fmt_money(total_cost, cur)}. "
		+ (f"العائد الموزون زمنياً لسنة {pm.cumulative_return(rets) * 100:.1f}%. " if rets else "")
		+ (f"القيمة المعرضة للخطر ليوم واحد {narrative.fmt_money(doc.var_amount, cur)}. " if doc.var_amount else "")
		+ (f"العائد الموزون بالمبالغ منذ البداية {mwr * 100:.1f}% سنوياً. " if mwr is not None else "")
		+ (f"المدة المعدلة للصكوك والودائع {fi_stats['modified']:.2f} سنة. " if fi_stats["modified"] else "")
		+ (f"عدد تجاوزات الحدود: {len(breaches)}." if breaches else "جميع الحدود ملتزم بها."))
	doc.narrative, doc.narrative_ar = en, ar
	doc.flags.ignore_permissions = True
	doc.save()

	frappe.db.set_value("Treasury Portfolio", pf.name, {
		"market_value": total_mv, "cost_value": total_cost, "unrealised_gain": total_mv - total_cost,
		"realised_gain": float(res.realised_gain), "income_total": float(res.total_income), "last_snapshot": doc.name,
	}, update_modified=False)
	return doc.name


def _investor_flows(rows):
	"""Dated cash flows from the investor's side for the money-weighted return."""
	out = []
	for r in rows:
		f = _flow(r)
		if f:
			out.append((r["date"], -f))
	return out


def _rate_sensitivity(instruments, holdings, as_of):
	"""Duration, DV01, convexity and parallel shocks for sukuk and placements."""
	positions, tot_value, w_mod, w_conv, dv01 = [], 0.0, 0.0, 0.0, 0.0
	for h in holdings:
		inst = instruments[h["instrument"]]
		if inst.instrument_type not in FIXED_TYPES or not (inst.start_date and inst.maturity_date and inst.profit_rate):
			continue
		flows = fixed_income.future_cash_flows(1, inst.profit_rate, inst.start_date, inst.maturity_date,
			inst.payment_frequency or "At Maturity", as_of, inst.day_count or "ACT/360")
		if not flows:
			continue
		m = fixed_income.FREQ.get(inst.payment_frequency or "At Maturity", 0)
		y = flt(inst.profit_rate) / 100
		rm = fixed_income.risk_measures(flows, y, m)
		value = h["market_value"]
		tot_value += value
		w_mod += value * rm["modified"]
		w_conv += value * rm["convexity"]
		dv01 += value * rm["modified"] * 0.0001
		positions.append({"name": h["instrument"], "flows": flows, "yield": y, "m": m, "value": value})
	return {"value": tot_value, "modified": w_mod / tot_value if tot_value else None,
		"convexity": w_conv / tot_value if tot_value else None, "dv01": dv01 if tot_value else None,
		"ladder": fixed_income.shock_ladder(positions) if positions else []}


def _breach_text(b):
	if b["kind"] == "single":
		return f"{b['key']}: {b['weight'] * 100:.1f}% exceeds single-instrument limit {b['limit'] * 100:.0f}%"
	if b["kind"] == "group":
		return f"Sector {b['key']}: {b['weight'] * 100:.1f}% exceeds sector limit {b['limit'] * 100:.0f}%"
	if b["kind"] == "matured":
		return f"{b['key']} matured {b['days']} day(s) ago but no Maturity transaction is recorded"
	return f"Only {b['weight'] * 100:.1f}% liquid within 7 days (minimum {b['limit'] * 100:.0f}%)"


def _series(pf, rows, instruments, last_income, start, as_of):
	"""Daily values and time-weighted returns between start and as_of."""
	accrual = {n for n, i in instruments.items() if _accrual_valued(i)}
	listed = [n for n in instruments if n not in accrual]
	prices = price_history(listed + ([pf.benchmark] if pf.benchmark else []), start, as_of)
	date_set = set()
	for n in listed:
		date_set.update(prices.get(n, {}).keys())
	date_set.update(r["date"] for r in rows if start <= getdate(r["date"]) <= as_of)
	if not date_set:
		return [], [], [], []
	dates = sorted(date_set)
	# holdings at end of each date and external flows
	holdings_by_date, flows = {}, {}
	qty = {}
	pointer = 0
	ordered = sorted(rows, key=lambda r: (r["date"], r["seq"]))
	pre = [r for r in ordered if r["date"] < dates[0]]
	for r in pre:
		_apply_qty(qty, r)
	ordered = [r for r in ordered if r["date"] >= dates[0]]
	for d in dates:
		while pointer < len(ordered) and ordered[pointer]["date"] <= d:
			r = ordered[pointer]
			_apply_qty(qty, r)
			flows[d] = flows.get(d, 0.0) + _flow(r)
			pointer += 1
		holdings_by_date[d] = {k: v for k, v in qty.items() if v > 0}
	# accrual-valued instruments: unit value per date
	for n in accrual:
		prices[n] = {d: _placement_unit_value(instruments[n], getdate(d), _last_income_before(rows, n, d)) for d in dates}
	# listed instruments: make sure a price exists on the first date (last known price, else purchase price)
	for n in listed:
		series = prices.setdefault(n, {})
		if dates[0] not in series:
			p0, _d = price_on(n, dates[0])
			if p0 is None:
				p0 = next((flt(r["price"]) for r in rows if r["instrument"] == n and r["type"] == "Buy"), None)
			if p0:
				series[dates[0]] = p0
		if series.get(dates[0]) is not None and not any(d in series for d in dates[1:]):
			# never priced in the window: hold the last known value instead of dropping to zero
			for d in dates:
				series.setdefault(d, series.get(dates[0]))
	values, rets = pm.time_weighted_returns(dates, holdings_by_date, prices, flows)
	bench = []
	if pf.benchmark and prices.get(pf.benchmark):
		bp, last = [], None
		for d in dates:
			last = prices[pf.benchmark].get(d, last)
			bp.append(last)
		if all(v is not None for v in bp):
			bench = pm.simple_returns(bp)
	return dates, values, rets, bench


def _last_income_before(rows, inst, d):
	last = None
	for r in rows:
		if r["instrument"] == inst and r["type"] in fifo.INCOME_TYPES and r["date"] <= d:
			last = r["date"]
	return last


def _apply_qty(qty, r):
	if r["type"] == "Buy":
		qty[r["instrument"]] = qty.get(r["instrument"], 0.0) + flt(r["qty"])
	elif r["type"] == "Sell":
		qty[r["instrument"]] = qty.get(r["instrument"], 0.0) - flt(r["qty"])
	elif r["type"] == "Maturity":
		held = qty.get(r["instrument"], 0.0)
		qty[r["instrument"]] = held - (flt(r["qty"]) or held)


def _flow(r):
	t = r["type"]
	if t == "Buy":
		return flt(r["qty"]) * flt(r["price"]) + flt(r["fees"])
	if t == "Sell":
		return -(flt(r["qty"]) * flt(r["price"]) - flt(r["fees"]))
	if t == "Maturity":
		return -(flt(r["qty"]) * (flt(r["price"]) or 1.0))
	if t in fifo.INCOME_TYPES:
		return -(flt(r["amount"]) - flt(r["fees"]))
	if t == "Fee":
		return flt(r["amount"]) or flt(r["fees"])
	return 0.0


def snapshot_all():
	for pf in frappe.get_all("Treasury Portfolio", pluck="name"):
		try:
			snapshot(pf)
		except Exception:
			frappe.log_error(title=f"Neotec Signal: snapshot failed for {pf}")


# ------------------------------------------------------------------ liquidity plan
AVERSION = {"Low": 1e-8, "Medium": 1e-6, "High": 1e-4}


def plan(doc) -> None:
	pf = frappe.get_doc("Treasury Portfolio", doc.portfolio)
	snap_name = snapshot(pf.name)
	snap = frappe.get_doc("Portfolio Snapshot", snap_name)
	holdings = []
	for h in snap.holdings:
		inst = frappe.get_cached_doc("Signal Instrument", h.instrument)
		is_placement = inst.instrument_type in PLACEMENT_TYPES or (inst.instrument_type == "Sukuk" and not inst.avg_daily_volume)
		holdings.append({"name": h.instrument, "kind": "placement" if is_placement else "listed", "qty": h.qty,
			"price": h.price, "avg_cost": h.avg_cost, "adv": inst.avg_daily_volume or 0,
			"spread": inst.bid_ask_spread or (h.price * 0.002), "daily_vol_pct": (inst.daily_volatility or 2) / 100,
			"maturity_days": h.days_to_maturity, "break_cost_pct": inst.break_cost_pct or 0})
	res = liquidation.plan_cash_raise(holdings, flt(doc.target_amount), int(doc.horizon_days or 5),
		tax_rate_on_gain=flt(pf.tax_rate_on_gain) / 100, max_participation=flt(doc.max_participation or 20) / 100,
		risk_aversion=AVERSION.get(doc.risk_aversion or "Medium", 1e-6))
	doc.raised = res["raised"]
	doc.shortfall = res["shortfall"]
	doc.total_cost = res["total_cost"]
	doc.cost_bps = res["total_cost"] / res["raised"] * 10000 if res["raised"] else None
	doc.set("lines", [{"instrument": l["name"], "kind": l["kind"], "qty": l["qty"], "value": l["value"],
		"est_cost": l["est_cost"], "cost_pct": l["cost_pct"] * 100, "days": l["days"], "note": l["note"],
		"schedule": ", ".join(f"{q:,.0f}" for q in l.get("schedule", []))} for l in res["lines"]])
	cur = pf.currency or "SAR"
	doc.narrative = (f"Raise {narrative.fmt_money(res['raised'], cur)} of {narrative.fmt_money(flt(doc.target_amount), cur)} "
		f"within {doc.horizon_days} trading days at an estimated cost of {narrative.fmt_money(res['total_cost'], cur)}"
		+ (f"; shortfall {narrative.fmt_money(res['shortfall'], cur)} — consider a short-term facility." if res["shortfall"] > 1 else "."))
	doc.status = "Completed"
	doc.error = None


# ------------------------------------------------------------------ sharia
def screen_instrument(name: str) -> dict:
	inst = frappe.get_doc("Signal Instrument", name)
	res = sharia.screen({"business_permissible": bool(inst.sharia_business_permissible),
		"denominator": inst.sharia_denominator, "interest_bearing_debt": inst.sharia_interest_debt,
		"interest_bearing_cash": inst.sharia_interest_cash, "impermissible_income": inst.sharia_impermissible_income,
		"total_income": inst.sharia_total_income})
	inst.sharia_status = res["status"]
	inst.sharia_screen_date = today()
	inst.flags.ignore_permissions = True
	inst.save()
	return res


# ------------------------------------------------------------------ journal entries
def draft_journal_entry(doc) -> str | None:
	pf = frappe.get_cached_doc("Treasury Portfolio", doc.portfolio)
	if not pf.create_journal_entries:
		return None
	need = ["investment_account", "bank_account"]
	if any(not pf.get(f) for f in need):
		frappe.msgprint(_("Draft journal entry skipped: set the investment and bank accounts on the portfolio."))
		return None
	t = doc.transaction_type
	lines = []
	gross = flt(doc.qty) * flt(doc.price)
	if t == "Buy":
		lines = [(pf.investment_account, gross + flt(doc.fees), 0), (pf.bank_account, 0, gross + flt(doc.fees))]
	elif t in ("Sell", "Maturity"):
		qty = flt(doc.qty)
		price = flt(doc.price) or (1.0 if t == "Maturity" else 0)
		proceeds = qty * price - flt(doc.fees)
		gain = flt(doc.realised_gain)
		cost = proceeds - gain
		lines = [(pf.bank_account, proceeds, 0), (pf.investment_account, 0, cost)]
		if gain and pf.gain_loss_account:
			lines.append((pf.gain_loss_account, 0, gain) if gain > 0 else (pf.gain_loss_account, -gain, 0))
	elif t in ("Dividend", "Profit", "Coupon") and pf.income_account:
		net = flt(doc.amount) - flt(doc.fees)
		lines = [(pf.bank_account, net, 0), (pf.income_account, 0, net)]
	elif t == "Fee" and pf.fees_account:
		amt = flt(doc.amount) or flt(doc.fees)
		lines = [(pf.fees_account, amt, 0), (pf.bank_account, 0, amt)]
	if not lines:
		return None
	je = frappe.get_doc({
		"doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": pf.company,
		"posting_date": doc.transaction_date, "user_remark": f"Treasury {t} {doc.instrument} ({doc.name})",
		"accounts": [{"account": a, "debit_in_account_currency": flt(d, 2), "credit_in_account_currency": flt(c, 2)}
			for a, d, c in lines if flt(d, 2) or flt(c, 2)],
	})
	je.flags.ignore_permissions = True
	je.insert()  # draft only: a person reviews and submits
	return je.name
