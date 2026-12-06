"""Neotec Signal MCP server — Model Context Protocol over Frappe HTTP.

Endpoint (stateless streamable HTTP, JSON responses):

	POST https://<site>/api/method/neotec_signal.mcp_server.mcp
	Authorization: token <api_key>:<api_secret>

Every call runs as the Frappe user behind the key, with that user's roles and
company permissions. Enable it in Signal Settings -> MCP Server.

Design
- Few tools, many indicators: each category tool takes `indicator` (one name or
  a list of up to five), so clients see a short tool list.
- `search_metrics` finds the right tool and indicator from plain words, short
  forms or misspellings.
- Answers are compact tables {"columns": [...], "rows": [[...]]} with `_notes`
  (assumptions, gaps) and `_sources` (ERPNext tables read). Rates, ratios and
  returns are decimals (0.05 = 5%). Large answers keep the most recent rows.
- Numbers always come from the Neotec Signal engines; the client only explains.
- Tools that create records (liquidity plans, new runs) are disabled unless
  "Allow Tools That Create Records" is on.

`get_manifest` and `call_tool` expose the same registry to other Frappe apps
(for example an ERP-wide MCP gateway) without HTTP.
"""

from __future__ import annotations

import difflib
import json
import re

import frappe
from frappe.utils import add_days, flt, today

from neotec_signal import __version__

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_INDICATORS = 5

INSTRUCTIONS = (
	"Neotec Signal reads this company's own ERPNext books and treasury the way a risk desk reads a market. "
	"Each tool groups indicators of one kind; pass the indicator by name (for example financial_health with "
	"indicator='get_scores'); up to five indicators of one tool can go in one call as a list. When unsure which tool "
	"or indicator fits, call search_metrics with what you want to know. Omit company to use the default company. "
	"Rates, ratios, returns and probabilities are decimal fractions (0.05 is 5%); money is in the company currency. "
	"Answers are tables {\"columns\": [...], \"rows\": [[...]]}; read _notes for assumptions and gaps (for example an "
	"estimated operating cash flow) and mention them. Never calculate figures yourself: quote the tools. "
	"limit=-5 keeps the last five rows, 5 the first five, 0 all. Tools that create records may be disabled by the administrator."
)

SOURCES = {
	"gl": "ERPNext GL Entry", "accounts": "ERPNext Account tree and Statement Line Map",
	"invoices": "ERPNext Sales and Purchase Invoices", "ple": "ERPNext Payment Ledger Entry",
	"treasury": "Neotec Signal Treasury Transactions and Signal Prices",
}


class ToolError(Exception):
	"""An error shown to the client as a tool result with isError=true."""


# ====================================================================== helpers
def _settings():
	return frappe.get_cached_doc("Signal Settings")


def _company(args):
	from neotec_signal.api import _company as resolve, _guard
	_guard()
	return resolve(args.get("company"))


def _need_actions():
	if not _settings().mcp_allow_actions:
		raise ToolError("This indicator creates records and is disabled. A Signal Manager can enable "
			"'Allow Tools That Create Records' in Signal Settings.")
	from neotec_signal.api import _guard
	_guard(write=True)


def _table(columns, rows, notes=None, sources=None):
	return {"columns": list(columns), "rows": [list(r) for r in rows], "_notes": notes or [], "_sources": sources or []}


def _r(v, nd=6):
	if v is None:
		return None
	if isinstance(v, float):
		return round(v, nd)
	return v


def _pct(v):
	"""Stored Percent fields (0-100) to decimals."""
	return None if v is None else round(flt(v) / 100, 6)


def _latest(doctype, filters, fields="*"):
	name = frappe.db.get_value(doctype, filters, "name", order_by="creation desc")
	return frappe.get_doc(doctype, name) if name else None


def _portfolio(args, company):
	name = args.get("portfolio")
	if not name:
		name = frappe.db.get_value("Treasury Portfolio", {"company": company}, "name", order_by="creation asc")
	if not name:
		raise ToolError(f"No treasury portfolio found for {company}.")
	frappe.has_permission("Treasury Portfolio", "read", name, throw=True)
	return frappe.get_doc("Treasury Portfolio", name)


def _snapshot(pf, args):
	from neotec_signal.services.portfolio import snapshot
	if args.get("refresh") or not pf.last_snapshot:
		name = snapshot(pf.name)
	else:
		name = pf.last_snapshot
	return frappe.get_doc("Portfolio Snapshot", name)


# ====================================================================== indicators
# ---- ledger pulse
def pulse_latest(a):
	c = _company(a)
	p = _latest("Pulse Score", {"company": c})
	if not p:
		return _table(["date", "score", "level", "narrative"], [], ["No pulse yet: run Ledger Pulse first."])
	return _table(["date", "score", "level", "narrative"], [[str(p.pulse_date), p.score, p.level, p.narrative]],
		["Score is the percentile (0-100) of today's distance from normal within recent history; 85+ elevated, 95+ turbulent."],
		[SOURCES["gl"], SOURCES["accounts"]])


def pulse_trend(a):
	c = _company(a)
	days = int(a.get("days") or 120)
	rows = frappe.get_all("Pulse Score", filters={"company": c, "pulse_date": [">=", add_days(today(), -days)]},
		fields=["pulse_date", "score", "level"], order_by="pulse_date asc")
	return _table(["date", "score", "level"], [[str(r.pulse_date), r.score, r.level] for r in rows], [], [SOURCES["gl"]])


def pulse_drivers(a):
	c = _company(a)
	p = _latest("Pulse Score", {"company": c})
	if not p:
		return _table(["line", "share", "direction", "movement", "typical"], [], ["No pulse yet."])
	return _table(["line", "share", "direction", "movement", "typical"],
		[[d.line_code, _pct(d.share), d.direction, _r(d.movement, 2), _r(d.typical, 2)] for d in p.drivers],
		[f"Drivers of the pulse on {p.pulse_date}; share is the part of the signal each line explains."], [SOURCES["gl"]])


# ---- financial health
def _health(a, c):
	if a.get("refresh"):
		_need_actions()
		doc = frappe.get_doc({"doctype": "Financial Health Run", "company": c,
			"period_type": a.get("period_type") or "Fiscal Year", "periods": int(a.get("periods") or 3), "to_date": today()})
		doc.insert()
		return doc
	doc = _latest("Financial Health Run", {"company": c, "status": "Completed"})
	if not doc:
		raise ToolError("No completed Financial Health Run yet. Create one (or call with refresh=true if record creation is allowed).")
	return doc


def _health_notes(doc):
	notes = [f"From Financial Health Run {doc.name} ({doc.period_type}, created {str(doc.creation)[:10]})."]
	if doc.cfo_estimated:
		notes.append("Operating cash flow is estimated with the indirect method from balance-sheet changes.")
	return notes


def health_ratios(a):
	c = _company(a)
	doc = _health(a, c)
	cat = (a.get("category") or "").strip().lower()
	rows = [[r.period_label, r.category, r.ratio_label, r.ratio_code, r.unit, _r(r.value)]
		for r in doc.ratios if not cat or r.category.lower() == cat]
	return _table(["period", "category", "ratio", "code", "unit", "value"], rows,
		_health_notes(doc) + ["unit pct = decimal fraction; days = days; times = multiple."], [SOURCES["gl"], SOURCES["accounts"]])


def health_scores(a):
	c = _company(a)
	doc = _health(a, c)
	rows = [
		["health_grade", doc.grade, "A best to E worst, combining Altman, Piotroski and Beneish"],
		["altman_z2", _r(doc.altman_z, 3), f"zone {doc.altman_zone}: >2.6 safe, 1.1-2.6 grey, <1.1 distress"],
		["piotroski_f", doc.piotroski_score, "0-9; 7+ strong, 0-3 weak"],
		["beneish_m", _r(doc.beneish_score, 3), "above -1.78 = review revenue, receivables and accruals" + (" (FLAGGED)" if doc.beneish_flag else "")],
		["springate_s", _r(doc.springate_score, 3), "below 0.862 signals likely failure"],
		["zmijewski_probability", _pct(doc.zmijewski_probability), "probability of distress; above 0.5 signals distress"],
		["grover_g", _r(doc.grover_score, 4), "<= -0.02 distress, >= 0.01 healthy"],
		["distress_models_signalling", doc.distress_signals, "of the four accounting distress models"],
		["dupont_roe", _pct(doc.dupont_roe), "net margin x asset turnover x equity multiplier"],
	]
	return _table(["model", "value", "reading"], rows, _health_notes(doc), [SOURCES["gl"], SOURCES["accounts"]])


def health_eva(a):
	c = _company(a)
	doc = _health(a, c)
	extra = []
	try:
		if json.loads(doc.scores_json or "{}").get("eva", {}).get("low_capital_base"):
			extra.append("Invested capital is under 10% of total assets (most capital is cash): ROIC and EVA are not meaningful.")
	except ValueError:
		pass
	return _table(["roic", "wacc", "spread", "economic_value_added"],
		[[_pct(doc.roic_value), _pct(doc.wacc_used), _pct(doc.eva_spread), _r(doc.eva_amount, 2)]],
		_health_notes(doc) + ["WACC comes from Signal Settings. Invested capital = debt + equity - cash, averaged over two periods."] + extra,
		[SOURCES["gl"]])


def health_statements(a):
	c = _company(a)
	doc = _health(a, c)
	stm = json.loads(doc.statements_json or "[]")
	periods = [s["period"] for s in stm]
	keys = ["revenue", "cogs", "gross_profit", "sga", "ebitda", "depreciation", "ebit", "interest_expense", "net_income",
		"cash", "receivables", "inventory", "current_assets", "total_assets", "payables", "current_liabilities",
		"total_debt", "total_liabilities", "equity", "cfo", "capex", "fcf"]
	rows = [[k] + [_r(s["lines"].get(k), 2) for s in stm] for k in keys]
	return _table(["line"] + periods, rows, _health_notes(doc), [SOURCES["gl"], SOURCES["accounts"]])


# ---- cash
def _cash(a, c):
	if a.get("refresh"):
		_need_actions()
		doc = frappe.get_doc({"doctype": "Cash Forecast Run", "company": c, "start_date": today(), "suppliers_on_time": 1})
		doc.insert()
		return doc
	doc = _latest("Cash Forecast Run", {"company": c, "status": "Completed"})
	if not doc:
		raise ToolError("No completed Cash Forecast Run yet.")
	return doc


def cash_summary(a):
	c = _company(a)
	d = _cash(a, c)
	return _table(["start_date", "opening_cash", "buffer", "breach_probability", "weakest_week", "weakest_week_p10",
		"open_receivables", "open_payables"],
		[[str(d.start_date), d.opening_balance, d.buffer, _pct(d.overall_breach_prob), d.worst_week, d.worst_p10,
			d.open_receivables, d.open_payables]],
		[f"From Cash Forecast Run {d.name}. P10 = 10% chance of being at or below that balance."],
		[SOURCES["invoices"], SOURCES["ple"], SOURCES["gl"]])


def cash_weeks(a):
	c = _company(a)
	d = _cash(a, c)
	return _table(["week", "week_start", "p10", "p50", "p90", "breach_probability"],
		[[w.week, str(w.week_start), w.p10, w.p50, w.p90, _pct(w.breach_prob)] for w in d.forecast_weeks],
		[f"From Cash Forecast Run {d.name}; breach probability is cumulative up to each week."], [SOURCES["invoices"], SOURCES["ple"]])


def cash_collections(a):
	c = _company(a)
	d = _cash(a, c)
	return _table(["customer", "sales_invoice", "due_date", "outstanding", "typical_delay_days", "expected_days_to_cash"],
		[[x.customer, x.sales_invoice, str(x.due_date), x.amount, _r(x.expected_delay, 1), _r(x.expected_days_to_cash, 1)]
			for x in d.collections],
		["Ranked by amount x expected days to cash: chase from the top."], [SOURCES["invoices"], SOURCES["ple"]])


# ---- treasury
def tr_holdings(a):
	c = _company(a)
	s = _snapshot(_portfolio(a, c), a)
	return _table(["instrument", "type", "quantity", "avg_cost", "price", "market_value", "unrealised", "weight", "sector",
		"sharia_status", "days_to_maturity"],
		[[h.instrument, h.instrument_type, h.qty, _r(h.avg_cost, 4), _r(h.price, 4), _r(h.market_value, 2), _r(h.unrealised, 2),
			_pct(h.weight), h.sector, h.sharia_status or None, h.days_to_maturity if h.instrument_type in ("Sukuk", "Murabaha Deposit", "Time Deposit") else None]
			for h in s.holdings],
		[f"Snapshot {s.name}. Placements and unpriced sukuk are valued at principal plus accrued profit."], [SOURCES["treasury"]])


def tr_performance(a):
	c = _company(a)
	s = _snapshot(_portfolio(a, c), a)
	rows = [["market_value", _r(s.market_value, 2)], ["cost", _r(s.cost_value, 2)], ["unrealised_gain", _r(s.unrealised_gain, 2)],
		["realised_gain", _r(s.realised_gain, 2)], ["income", _r(s.income_total, 2)],
		["time_weighted_return_ytd", _pct(s.return_ytd)], ["time_weighted_return_1y", _pct(s.return_1y)],
		["benchmark_return_1y", _pct(s.benchmark_return_1y)], ["money_weighted_return_annual", _pct(s.money_weighted_return)],
		["volatility_annual", _pct(s.volatility)], ["sharpe", _r(s.sharpe, 3)], ["sortino", _r(s.sortino, 3)],
		["beta", _r(s.beta, 3)], ["alpha_annual", _pct(s.alpha)]]
	return _table(["measure", "value"], rows,
		[f"Snapshot {s.name} as of {s.as_of}.", "Time-weighted returns remove the effect of flows; the money-weighted return "
			"(internal rate of return since inception) includes the timing and size of purchases and sales.",
			"Measures needing 20+ days of history show 0 when history is shorter."], [SOURCES["treasury"]])


def tr_risk(a):
	c = _company(a)
	s = _snapshot(_portfolio(a, c), a)
	rows = [["value_at_risk", _r(s.var_amount, 2)], ["expected_shortfall", _r(s.cvar_amount, 2)], ["var_basis", s.var_basis],
		["max_drawdown", _pct(s.max_drawdown)], ["current_drawdown", _pct(s.current_drawdown)],
		["days_peak_to_trough", s.drawdown_days_to_trough], ["days_to_recover", s.drawdown_days_to_recover if s.drawdown_recovered else None],
		["recovered", bool(s.drawdown_recovered)], ["ulcer_index", _r(s.ulcer_index, 4)], ["calmar", _r(s.calmar, 3)],
		["concentration_hhi", _r(s.concentration_hhi, 4)], ["liquid_within_7_days", _pct(s.liquid_7d_pct)]]
	return _table(["measure", "value"], rows, [f"Snapshot {s.name}. Historical-simulation VaR."], [SOURCES["treasury"]])


def tr_ladder(a):
	c = _company(a)
	s = _snapshot(_portfolio(a, c), a)
	return _table(["bucket", "principal", "profit_at_maturity", "count"],
		[[b.bucket, b.principal, b.profit, b.placements] for b in s.ladder],
		[f"Weighted average placement rate {(_pct(s.weighted_profit_rate) or 0):.4f}."], [SOURCES["treasury"]])


def tr_rates(a):
	c = _company(a)
	s = _snapshot(_portfolio(a, c), a)
	notes = [f"Snapshot {s.name}. Sukuk and placements only, repriced at their profit rate; full revaluation for each shift."]
	if not s.fi_value:
		notes.append("No sukuk or placements with profit rate and dates.")
	rows = [["fixed_income_value", None, _r(s.fi_value, 2), None], ["modified_duration_years", None, _r(s.fi_modified_duration, 4), None],
		["dv01", None, _r(s.fi_dv01, 2), None], ["convexity", None, _r(s.fi_convexity, 3), None]]
	rows += [["parallel_shift", r.shift_bp, _r(r.value_change, 2), _pct(r.value_change_pct)] for r in s.rate_shocks]
	return _table(["measure", "shift_bp", "value", "change"], rows, notes, [SOURCES["treasury"]])


def tr_breaches(a):
	c = _company(a)
	s = _snapshot(_portfolio(a, c), a)
	lines = [x for x in (s.breaches or "").split("\n") if x]
	return _table(["breach"], [[x] for x in lines], ["No limit breaches." if not lines else f"{len(lines)} breach(es)."],
		[SOURCES["treasury"]])


# ---- liquidity plan (creates a record)
def liq_plan(a):
	c = _company(a)
	_need_actions()
	pf = _portfolio(a, c)
	target = flt(a.get("target_amount"))
	if target <= 0:
		raise ToolError("target_amount must be greater than zero.")
	doc = frappe.get_doc({"doctype": "Liquidity Plan", "portfolio": pf.name, "target_amount": target,
		"horizon_days": int(a.get("horizon_days") or 5), "risk_aversion": a.get("risk_aversion") or "Medium"})
	doc.insert()
	rows = [[l.instrument, l.kind, _r(l.qty, 4), _r(l.value, 2), _r(l.est_cost, 2), _pct(l.cost_pct), l.days, l.note]
		for l in doc.lines]
	return _table(["instrument", "kind", "quantity", "cash_raised", "estimated_cost", "cost_rate", "days", "note"], rows,
		[f"Liquidity Plan {doc.name}: raised {doc.raised:,.0f}, shortfall {doc.shortfall:,.0f}, cost {doc.total_cost:,.0f}.",
			"A plan only: nothing is sold or posted."], [SOURCES["treasury"]])


# ---- supplier QR
def qr_summary(a):
	c = _company(a)
	rows = [[st, frappe.db.count("Purchase Invoice", {"company": c, "docstatus": ["<", 2], "signal_qr_status": st})]
		for st in ("Verified", "Mismatch", "Invalid", "Not checked")]
	return _table(["status", "invoices"], rows, [], ["ERPNext Purchase Invoice"])


def qr_mismatches(a):
	c = _company(a)
	rows = frappe.get_all("Purchase Invoice", filters={"company": c, "docstatus": ["<", 2],
		"signal_qr_status": ["in", ["Mismatch", "Invalid"]]},
		fields=["name", "supplier", "posting_date", "grand_total", "signal_qr_status", "signal_qr_detail"], order_by="posting_date desc")
	out = []
	for r in rows:
		if not frappe.has_permission("Purchase Invoice", "read", r.name):
			continue
		fails = [x for x in (r.signal_qr_detail or "").split("\n") if x.startswith("FAIL")]
		out.append([r.name, r.supplier, str(r.posting_date), r.grand_total, r.signal_qr_status, "; ".join(fails) or None])
	return _table(["purchase_invoice", "supplier", "posting_date", "grand_total", "status", "failed_checks"], out,
		["Content check of the QR text; the cryptographic signature is not verified."], ["ERPNext Purchase Invoice"])


def qr_check(a):
	name = a.get("purchase_invoice")
	if not name:
		raise ToolError("purchase_invoice is required.")
	frappe.has_permission("Purchase Invoice", "read", name, throw=True)
	from neotec_signal.services.qr_verify import check
	res = check(frappe.get_doc("Purchase Invoice", name))
	return _table(["check", "ok", "detail"], [[x["check"], x["ok"], x["detail"]] for x in res["checks"]],
		[f"Overall: {res['status']}. Read-only check; nothing saved."], ["ERPNext Purchase Invoice", "ERPNext Supplier"])


# ---- registry
def reg_status(a):
	from neotec_signal.api import _guard
	_guard()
	rows = frappe.get_all("Signal Definition", fields=["name", "title", "status", "last_run", "last_status", "schedule", "owner_role"],
		order_by="name asc")
	return _table(["signal", "title", "status", "last_run", "last_status", "schedule", "owner_role"],
		[[r.name, r.title, r.status, str(r.last_run) if r.last_run else None, r.last_status, r.schedule, r.owner_role] for r in rows],
		["Stale = has not run successfully within its window."], ["Neotec Signal Registry"])


def reg_runs(a):
	from neotec_signal.api import _guard
	_guard()
	filters = {"signal": a["signal"]} if a.get("signal") else {}
	rows = frappe.get_all("Signal Run", filters=filters, fields=["signal", "company", "status", "started", "duration", "message"],
		order_by="started desc", limit=int(a.get("max_runs") or 50))
	return _table(["signal", "company", "status", "started", "duration_s", "message"],
		[[r.signal, r.company, r.status, str(r.started), r.duration, r.message or None] for r in rows], [], ["Neotec Signal Registry"])


# ====================================================================== registry
COMMON = {
	"company": {"type": "string", "description": "Company name. Omit for the default company."},
	"limit": {"type": "integer", "description": "Rows to keep: -5 the last five, 5 the first five, 0 all."},
}
P_PORT = {"portfolio": {"type": "string", "description": "Treasury Portfolio name. Omit for the company's first portfolio."},
	"refresh": {"type": "boolean", "description": "Take a fresh snapshot first."}}
P_RUN = {"refresh": {"type": "boolean", "description": "Create a new run first (needs record creation allowed)."}}

TOOLS = {
	"ledger_pulse": {
		"title": "Ledger Pulse", "readOnly": True,
		"description": "Whole-ledger unusual-activity score (0-100) and the statement lines driving it.",
		"params": {"days": {"type": "integer", "description": "Trend window in days (default 120)."}},
		"indicators": {
			"get_latest_pulse": ("Latest pulse score, level and explanation.", pulse_latest),
			"get_pulse_trend": ("Daily pulse scores over a window.", pulse_trend),
			"get_pulse_drivers": ("Statement lines driving the latest pulse, with today's and typical movement.", pulse_drivers),
		},
	},
	"financial_health": {
		"title": "Financial Health Lab", "readOnly": False,
		"description": "Ratios, distress and quality scores, economic value added and normalised statements from the company's own books.",
		"params": {**P_RUN, "category": {"type": "string", "description": "Ratio category: Liquidity, Efficiency, Profitability, Solvency, Cash quality, Growth."},
			"period_type": {"type": "string", "enum": ["Fiscal Year", "Quarter"]}, "periods": {"type": "integer"}},
		"indicators": {
			"get_ratios": ("35+ ratios per period (current ratio, DSO, cash conversion cycle, margins, ROE, ROIC, debt to equity, interest coverage, growth).", health_ratios),
			"get_scores": ("Altman Z'', Piotroski F, Beneish M (earnings manipulation), Springate, Zmijewski, Grover, distress consensus, DuPont ROE, health grade.", health_scores),
			"get_economic_value_added": ("ROIC, WACC, EVA spread and economic value added.", health_eva),
			"get_statements": ("Normalised income statement, balance sheet and cash-flow lines per period.", health_statements),
		},
	},
	"cash_forecast": {
		"title": "Cash Lab", "readOnly": False,
		"description": "13-week probabilistic cash forecast from real customer and supplier payment behaviour.",
		"params": P_RUN,
		"indicators": {
			"get_cash_summary": ("Opening cash, buffer, probability of breaching it, weakest week, open receivables and payables.", cash_summary),
			"get_weekly_forecast": ("P10 / P50 / P90 balance and cumulative breach probability per week.", cash_weeks),
			"get_collection_priority": ("Open invoices to chase first, with each customer's typical delay.", cash_collections),
		},
	},
	"treasury": {
		"title": "Treasury Portfolio", "readOnly": True,
		"description": "Corporate investments and placements: holdings, returns, risk, maturity ladder, profit-rate sensitivity, limits.",
		"params": P_PORT,
		"indicators": {
			"get_holdings": ("Positions with cost, value, weight, sector, Sharia status and days to maturity.", tr_holdings),
			"get_performance": ("Time-weighted and money-weighted returns, benchmark return, volatility, Sharpe, Sortino, beta, alpha.", tr_performance),
			"get_risk": ("Value at risk, expected shortfall, drawdowns (depth, duration, recovery, ulcer index, Calmar), concentration, 7-day liquidity.", tr_risk),
			"get_maturity_ladder": ("Principal and profit by maturity bucket.", tr_ladder),
			"get_rate_sensitivity": ("Duration, DV01, convexity and parallel profit-rate shocks for sukuk and placements.", tr_rates),
			"get_limit_breaches": ("Breaches of instrument, sector and liquidity limits.", tr_breaches),
		},
	},
	"liquidity_plan": {
		"title": "Liquidity Plan", "readOnly": False,
		"description": "Plan the lowest-cost way to raise cash from the treasury portfolio within a horizon (creates a plan record).",
		"params": {**P_PORT, "target_amount": {"type": "number", "description": "Cash needed."},
			"horizon_days": {"type": "integer", "description": "Trading days available (default 5)."},
			"risk_aversion": {"type": "string", "enum": ["Low", "Medium", "High"]}},
		"indicators": {"plan_cash_raise": ("What to sell or let mature, estimated cost and daily schedule.", liq_plan)},
	},
	"supplier_qr": {
		"title": "Supplier e-Invoice QR", "readOnly": True,
		"description": "ZATCA QR checks on supplier invoices: VAT number, totals and VAT against the purchase invoice.",
		"params": {"purchase_invoice": {"type": "string", "description": "Purchase Invoice name for check_purchase_invoice."}},
		"indicators": {
			"get_qr_summary": ("Count of purchase invoices by QR status.", qr_summary),
			"get_qr_mismatches": ("Invoices whose QR does not match, with the failed checks.", qr_mismatches),
			"check_purchase_invoice": ("Check one purchase invoice's QR now (read-only).", qr_check),
		},
	},
	"signal_registry": {
		"title": "Signal Registry", "readOnly": True,
		"description": "Which Neotec Signal analytics are active or stale, their owners and recent runs.",
		"params": {"signal": {"type": "string"}, "max_runs": {"type": "integer"}},
		"indicators": {
			"get_signal_status": ("Status, last run and owner of every signal.", reg_status),
			"get_run_log": ("Recent runs with status, duration and messages.", reg_runs),
		},
	},
}



def _tool_schema(name, spec):
	inds = list(spec["indicators"])
	props = {
		"indicator": {"description": "Indicator name, or a list of up to five.",
			"anyOf": [{"type": "string", "enum": inds}, {"type": "array", "items": {"type": "string", "enum": inds}, "maxItems": MAX_INDICATORS}]},
		**COMMON, **spec.get("params", {}),
	}
	lines = [spec["description"], "Indicators:"] + [f"- {k}: {v[0]}" for k, v in spec["indicators"].items()]
	return {"name": name, "title": spec["title"], "description": "\n".join(lines),
		"inputSchema": {"type": "object", "properties": props, "required": ["indicator"]},
		"annotations": {"title": spec["title"], "readOnlyHint": spec["readOnly"], "destructiveHint": False,
			"idempotentHint": spec["readOnly"], "openWorldHint": False}}


SEARCH_TOOLS = [
	{"name": "search_metrics", "title": "Search metrics",
		"description": "Find the tool and indicator for what you want to know, from plain words, short forms or misspellings (e.g. 'dso', 'altman', 'var', 'duration', 'cash breach').",
		"inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
		"annotations": {"readOnlyHint": True, "openWorldHint": False}},
	{"name": "search_metric_categories", "title": "List categories",
		"description": "List the tools (categories) with what each covers.",
		"inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True, "openWorldHint": False}},
	{"name": "search_by_category", "title": "List indicators of a category",
		"description": "List every indicator of one tool with its description.",
		"inputSchema": {"type": "object", "properties": {"category": {"type": "string", "enum": list(TOOLS)}}, "required": ["category"]},
		"annotations": {"readOnlyHint": True, "openWorldHint": False}},
]

# extra words that point to an indicator (abbreviations, Arabic, synonyms)
ALIASES = {
	"get_ratios": "ratio ratios dso dio dpo ccc current quick margin roe roa roic leverage gearing coverage turnover growth نسب",
	"get_scores": "altman z piotroski beneish manipulation fraud springate zmijewski grover bankruptcy distress dupont grade score",
	"get_economic_value_added": "eva economic value added wacc cost capital roic spread",
	"get_statements": "income statement balance sheet cash flow pnl p&l ebitda statements قوائم",
	"get_latest_pulse": "pulse anomaly unusual turbulence ledger today alert نبض",
	"get_pulse_trend": "pulse history trend",
	"get_pulse_drivers": "pulse drivers why cause accounts",
	"get_cash_summary": "cash buffer breach liquidity runway opening نقد",
	"get_weekly_forecast": "cash forecast weekly p10 p50 p90 13 week",
	"get_collection_priority": "collections chase overdue receivables dunning تحصيل",
	"get_holdings": "holdings positions investments murabaha deposit sukuk equity استثمارات",
	"get_performance": "return twr mwr irr xirr money weighted time weighted sharpe sortino alpha beta benchmark performance",
	"get_risk": "var value at risk cvar expected shortfall drawdown ulcer calmar concentration hhi liquid",
	"get_maturity_ladder": "maturity ladder deposits placements rollover",
	"get_rate_sensitivity": "duration dv01 pv01 convexity interest rate profit rate saibor shock sensitivity",
	"get_limit_breaches": "limits breach concentration policy",
	"plan_cash_raise": "raise cash sell liquidate liquidity plan need cash",
	"get_qr_summary": "qr zatca e-invoice vat supplier",
	"get_qr_mismatches": "qr mismatch vat invalid supplier invoice",
	"check_purchase_invoice": "check qr purchase invoice",
	"get_signal_status": "registry stale governance owner",
	"get_run_log": "runs log errors history",
}


def _extra_words(ind):
	"""Ratio names and statement lines make their indicators findable by full name."""
	if ind == "get_ratios":
		from neotec_signal.engines.ratios import REGISTRY
		return " ".join(f"{r.label} {r.code.replace('_', ' ')} {r.label_ar}" for r in REGISTRY)
	if ind == "get_statements":
		from neotec_signal.engines.statements import LINE_CODES
		return " ".join(f"{en} {ar}" for en, ar in LINE_CODES.values())
	return ""


_INDEX = None


def _index():
	global _INDEX
	if _INDEX is None:
		out = []
		for tool, spec in TOOLS.items():
			for ind, (desc, _fn) in spec["indicators"].items():
				text = f"{ind.replace('_', ' ')} {desc} {ALIASES.get(ind, '')} {tool.replace('_', ' ')} {_extra_words(ind)}".lower()
				out.append({"tool": tool, "indicator": ind, "description": desc, "words": set(re.findall(r"[\w&']+", text)),
					"text": text})
		_INDEX = out
	return _INDEX


def search_metrics(query: str, max_results: int = 8):
	tokens = [t for t in re.findall(r"[\w&']+", (query or "").lower()) if t not in {"the", "a", "of", "my", "our", "what", "is", "show", "get"}]
	scored = []
	for item in _index():
		score = 0.0
		for tok in tokens:
			if tok in item["words"]:
				score += 3
			elif len(tok) >= 4 and difflib.get_close_matches(tok, item["words"], n=1, cutoff=0.8):
				score += 2
			elif len(tok) >= 4 and any(w.startswith(tok) for w in item["words"]):
				score += 1
		if len(tokens) > 1 and " ".join(tokens) in item["text"]:
			score += 4  # the whole phrase appears (e.g. "days sales outstanding")
		if score:
			scored.append((score, item))
	scored.sort(key=lambda x: -x[0])
	rows = [[i["tool"], i["indicator"], i["description"]] for _s, i in scored[:max_results]]
	notes = [] if rows else ["Nothing matched; call search_metric_categories to browse."]
	return _table(["tool", "indicator", "description"], rows, notes)


# ====================================================================== prompts
PROMPT_RULES = ("Use only Neotec Signal tool results for figures and name the tool behind each. Rates in results are decimals: "
	"show them as percentages. Mention every _notes item that affects a conclusion, such as estimated cash flow or short history. "
	"Answer in the language of the request (Arabic or English). Keep it to what a CFO needs to act on.")

PROMPTS = [
	{"name": "month_end_review", "title": "Month-end finance review",
		"description": "Unusual activity, financial health, cash outlook and supplier VAT risks before closing the month.",
		"arguments": [{"name": "company", "description": "Company; left out, the default company.", "default": "the default company"}],
		"text": "Prepare a month-end review for {company} with Neotec Signal. "
			"1. ledger_pulse with indicator=['get_latest_pulse','get_pulse_drivers'] and say whether anything needs investigating before close. "
			"2. financial_health get_scores, then get_ratios with category='Liquidity' and limit=-10, then category='Cash quality'. "
			"3. cash_forecast with indicator=['get_cash_summary','get_collection_priority'] and limit=5. "
			"4. supplier_qr with indicator=['get_qr_summary','get_qr_mismatches']. "
			"Then write: what is unusual and why, health and distress reading, cash risk in the next 13 weeks and whom to chase, and VAT invoices to fix."},
	{"name": "treasury_review", "title": "Treasury portfolio review",
		"description": "Performance, risk, profit-rate sensitivity, maturities and limits of a treasury portfolio.",
		"arguments": [{"name": "portfolio", "description": "Treasury Portfolio; left out, the company's first one.",
			"default": "(not named: leave the portfolio argument out to use the company's first portfolio)"}],
		"text": "Review a treasury portfolio with Neotec Signal. Portfolio: {portfolio}. "
			"1. treasury with indicator=['get_performance','get_risk','get_limit_breaches'] and refresh=true on the first call only. "
			"2. treasury with indicator=['get_rate_sensitivity','get_maturity_ladder','get_holdings']. "
			"Then write: return against the benchmark (time-weighted) and the money-weighted return, risk (VaR, worst drawdown and whether it recovered), "
			"what a 100bp rise in profit rates would do to sukuk and placements, what matures in the next 90 days, Sharia status of equities, and any limit breaches with a suggested fix."},
	{"name": "liquidity_stress", "title": "Liquidity stress check",
		"description": "Can the company meet a cash need from operations and treasury within a horizon?",
		"arguments": [{"name": "amount", "description": "Cash needed.", "required": True},
			{"name": "days", "description": "Trading days available.", "default": "5"},
			{"name": "company", "description": "Company.", "default": "the default company"}],
		"text": "Check whether {company} can raise {amount} within {days} trading days. "
			"1. cash_forecast with indicator=['get_cash_summary','get_weekly_forecast'] and limit=3. "
			"2. treasury get_maturity_ladder and get_holdings. "
			"3. If record creation is allowed, liquidity_plan plan_cash_raise with target_amount={amount} and horizon_days={days}; otherwise explain what the ladder and holdings could provide. "
			"Then write how much comes from operating cash, what to sell or let mature and at what estimated cost, any shortfall, and whether a facility is needed."},
	{"name": "board_pack", "title": "Board finance pack",
		"description": "Value creation, distress risk, profitability and solvency trends for a board summary.",
		"arguments": [{"name": "company", "description": "Company.", "default": "the default company"}],
		"text": "Prepare a board finance summary for {company}. "
			"1. financial_health with indicator=['get_scores','get_economic_value_added']. "
			"2. financial_health get_ratios with category='Profitability', then category='Solvency', then category='Growth'. "
			"3. treasury get_performance if a portfolio exists. "
			"Then write five short sections: value creation (ROIC vs WACC, EVA), earnings quality and manipulation risk, distress consensus, profitability and solvency trend, treasury result."},
]


def _get_prompt(name, arguments):
	p = next((x for x in PROMPTS if x["name"] == name), None)
	if not p:
		raise ValueError(f"Unknown prompt: {name}")
	given = {k: str(v).strip() for k, v in (arguments or {}).items() if v not in (None, "")}
	values = {}
	for arg in p["arguments"]:
		if arg.get("required") and arg["name"] not in given:
			raise ValueError(f"Missing required argument: {arg['name']}")
		values[arg["name"]] = given.get(arg["name"]) or arg.get("default", "")
	text = " ".join(f"{p['text'].format(**values)} {PROMPT_RULES}".split())
	return {"description": p["description"], "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


# ====================================================================== dispatcher
def _limit(table, limit):
	if limit in (None, "", 0):
		return table
	n = int(limit)
	rows = table["rows"]
	table["rows"] = rows[n:] if n < 0 else rows[:n]
	if len(table["rows"]) < len(rows):
		table["_notes"].append(f"Showing {len(table['rows'])} of {len(rows)} rows.")
	return table


def _cap(payload):
	max_chars = int(_settings().mcp_max_chars or 40000)
	text = json.dumps(payload, default=str, ensure_ascii=False)
	if len(text) <= max_chars:
		return payload
	tables = [payload] if "rows" in payload else [v for v in payload.values() if isinstance(v, dict) and "rows" in v]
	for t in tables:
		total = len(t["rows"])
		while len(json.dumps(payload, default=str, ensure_ascii=False)) > max_chars and len(t["rows"]) > 1:
			t["rows"] = t["rows"][len(t["rows"]) // 4 or 1:]
		if len(t["rows"]) < total:
			t["_notes"].append(f"Answer trimmed to the most recent {len(t['rows'])} of {total} rows; use limit or filters.")
	return payload


def call_tool_payload(name: str, arguments: dict) -> dict:
	arguments = dict(arguments or {})
	if name == "search_metrics":
		return search_metrics(arguments.get("query", ""))
	if name == "search_metric_categories":
		return _table(["category", "title", "description", "indicators"],
			[[k, v["title"], v["description"], len(v["indicators"])] for k, v in TOOLS.items()])
	if name == "search_by_category":
		spec = TOOLS.get(arguments.get("category"))
		if not spec:
			raise ToolError(f"Unknown category. Use one of: {', '.join(TOOLS)}")
		return _table(["indicator", "description"], [[k, v[0]] for k, v in spec["indicators"].items()])
	spec = TOOLS.get(name)
	if not spec:
		raise KeyError(name)
	ind = arguments.get("indicator")
	inds = ind if isinstance(ind, list) else [ind]
	inds = [i for i in inds if i]
	if not inds:
		raise ToolError("indicator is required. " + "Options: " + ", ".join(spec["indicators"]))
	if len(inds) > MAX_INDICATORS:
		raise ToolError(f"At most {MAX_INDICATORS} indicators per call.")
	results = {}
	for i in inds:
		entry = spec["indicators"].get(i)
		if not entry:
			close = difflib.get_close_matches(i, list(spec["indicators"]), n=1, cutoff=0.5)
			raise ToolError(f"Unknown indicator '{i}' for {name}." + (f" Did you mean '{close[0]}'?" if close else "")
				+ " Options: " + ", ".join(spec["indicators"]))
		table = entry[1](arguments)
		results[i] = _limit(table, arguments.get("limit"))
	payload = results[inds[0]] if len(inds) == 1 else results
	return _cap(payload)


def _tool_result(payload, is_error=False):
	text = json.dumps(payload, default=str, ensure_ascii=False) if not isinstance(payload, str) else payload
	res = {"content": [{"type": "text", "text": text}], "isError": is_error}
	if not is_error and isinstance(payload, dict):
		res["structuredContent"] = json.loads(json.dumps(payload, default=str))
	return res


def handle_rpc(msg: dict):
	"""Handle one JSON-RPC message. Returns a response dict, or None for notifications."""
	if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
		return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
			"error": {"code": -32600, "message": "Invalid Request"}}
	mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
	if mid is None:  # notification
		return None

	def ok(result):
		return {"jsonrpc": "2.0", "id": mid, "result": result}

	def err(code, message):
		return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

	if method == "initialize":
		requested = params.get("protocolVersion")
		version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
		return ok({"protocolVersion": version,
			"capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
			"serverInfo": {"name": "neotec-signal", "title": "Neotec Signal", "version": __version__},
			"instructions": INSTRUCTIONS})
	if method == "ping":
		return ok({})
	if method == "tools/list":
		return ok({"tools": [_tool_schema(n, s) for n, s in TOOLS.items()] + SEARCH_TOOLS})
	if method == "prompts/list":
		return ok({"prompts": [{"name": p["name"], "title": p["title"], "description": p["description"],
			"arguments": [{"name": a["name"], "description": a.get("description"), "required": bool(a.get("required"))}
				for a in p["arguments"]]} for p in PROMPTS]})
	if method == "prompts/get":
		try:
			return ok(_get_prompt(params.get("name"), params.get("arguments")))
		except ValueError as exc:
			return err(-32602, str(exc))
	if method == "tools/call":
		name = params.get("name")
		try:
			return ok(_tool_result(call_tool_payload(name, params.get("arguments") or {})))
		except KeyError:
			return err(-32602, f"Unknown tool: {name}")
		except ToolError as exc:
			return ok(_tool_result(str(exc), True))
		except frappe.PermissionError:
			frappe.clear_messages()
			return ok(_tool_result("Not permitted for this user.", True))
		except frappe.ValidationError as exc:
			frappe.clear_messages()
			return ok(_tool_result(f"Validation error: {exc}", True))
		except Exception as exc:  # report, do not leak a stack trace
			frappe.log_error(title=f"Neotec Signal MCP: {name} failed")
			return ok(_tool_result(f"The tool failed: {type(exc).__name__}. The error is logged on the server.", True))
	return err(-32601, f"Method not found: {method}")


# ====================================================================== HTTP endpoint
@frappe.whitelist(methods=["POST", "GET", "DELETE"])
def mcp():
	"""Streamable HTTP MCP endpoint (stateless, JSON responses, no SSE stream)."""
	from werkzeug.wrappers import Response

	req = frappe.request
	if req.method != "POST":
		return Response(status=405, headers={"Allow": "POST"})
	if not _settings().mcp_enabled:
		return Response(json.dumps({"jsonrpc": "2.0", "id": None,
			"error": {"code": -32000, "message": "The Neotec Signal MCP endpoint is disabled in Signal Settings."}}),
			status=403, mimetype="application/json")
	try:
		body = json.loads(req.get_data(as_text=True) or "null")
	except ValueError:
		return Response(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}),
			status=400, mimetype="application/json")
	if isinstance(body, list):
		replies = [r for r in (handle_rpc(m) for m in body) if r is not None]
		out = replies or None
	else:
		out = handle_rpc(body)
	frappe.db.commit()
	if out is None:
		return Response(status=202)
	headers = {}
	if isinstance(body, dict) and body.get("method") == "initialize":
		headers["Mcp-Session-Id"] = frappe.generate_hash(length=24)
	return Response(json.dumps(out, default=str, ensure_ascii=False), status=200, mimetype="application/json", headers=headers)


# ====================================================================== in-process API for other apps
@frappe.whitelist()
def get_manifest() -> dict:
	"""Tools, prompts and instructions, for another Frappe app to register (e.g. an ERP-wide MCP gateway)."""
	from neotec_signal.api import _guard
	_guard()
	return {"server": "neotec-signal", "version": __version__, "instructions": INSTRUCTIONS,
		"tools": [_tool_schema(n, s) for n, s in TOOLS.items()] + SEARCH_TOOLS,
		"prompts": [{k: v for k, v in p.items() if k != "text"} for p in PROMPTS]}


@frappe.whitelist(methods=["POST"])
def call_tool(name: str, arguments: str | dict | None = None) -> dict:
	"""Call a tool in-process; returns the MCP tool result."""
	if not _settings().mcp_enabled:
		frappe.throw("The Neotec Signal MCP endpoint is disabled in Signal Settings.", frappe.PermissionError)
	args = json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
	reply = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
	if "error" in reply:
		frappe.throw(reply["error"]["message"])
	return reply["result"]
