"""Financial ratio library applied to the company's own statements.

Each ratio is registered with: code, English and Arabic label, category, unit
(ratio | pct | days | times | amount), whether higher is better, and a function
of (current, previous) derived statements. Functions return None when the
inputs make the ratio meaningless (for example division by zero).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


def _div(a, b):
	try:
		a, b = float(a), float(b)
	except (TypeError, ValueError):
		return None
	if b == 0:
		return None
	return a / b


def _avg(cur, prev, key):
	if prev and prev.get(key) is not None:
		return (float(cur.get(key) or 0) + float(prev.get(key) or 0)) / 2
	return float(cur.get(key) or 0)


@dataclass(frozen=True)
class Ratio:
	code: str
	label: str
	label_ar: str
	category: str
	unit: str
	higher_is_better: bool
	fn: Callable


REGISTRY: list[Ratio] = []


def ratio(code, label, label_ar, category, unit, higher_is_better=True):
	def wrap(fn):
		REGISTRY.append(Ratio(code, label, label_ar, category, unit, higher_is_better, fn))
		return fn
	return wrap


# ---------------- Liquidity ----------------
@ratio("current_ratio", "Current ratio", "نسبة التداول", "Liquidity", "times")
def _(c, p): return _div(c["current_assets"], c["current_liabilities"])

@ratio("quick_ratio", "Quick ratio", "النسبة السريعة", "Liquidity", "times")
def _(c, p): return _div(c["cash"] + c["receivables"], c["current_liabilities"]) if "cash" in c else None

@ratio("cash_ratio", "Cash ratio", "نسبة النقدية", "Liquidity", "times")
def _(c, p): return _div(c.get("cash", 0), c["current_liabilities"])

@ratio("ocf_ratio", "Operating cash flow ratio", "نسبة التدفق النقدي التشغيلي", "Liquidity", "times")
def _(c, p): return _div(c.get("cfo"), c["current_liabilities"]) if c.get("cfo") is not None else None

@ratio("defensive_interval", "Defensive interval", "فترة الدفاع", "Liquidity", "days")
def _(c, p):
	daily = _div(float(c.get("cogs", 0)) + float(c.get("sga", 0)), c["days"])
	return _div(c.get("cash", 0) + c.get("receivables", 0), daily) if daily else None

# ---------------- Efficiency ----------------
@ratio("dso", "Days sales outstanding", "متوسط فترة التحصيل", "Efficiency", "days", False)
def _(c, p):
	r = _div(_avg(c, p, "receivables"), c.get("revenue"))
	return r * c["days"] if r is not None else None

@ratio("dio", "Days inventory outstanding", "متوسط فترة المخزون", "Efficiency", "days", False)
def _(c, p):
	r = _div(_avg(c, p, "inventory"), c.get("cogs"))
	return r * c["days"] if r is not None else None

@ratio("dpo", "Days payables outstanding", "متوسط فترة السداد", "Efficiency", "days")
def _(c, p):
	r = _div(_avg(c, p, "payables"), c.get("cogs"))
	return r * c["days"] if r is not None else None

@ratio("ccc", "Cash conversion cycle", "دورة تحويل النقد", "Efficiency", "days", False)
def _(c, p):
	parts = [REG["dso"].fn(c, p), REG["dio"].fn(c, p), REG["dpo"].fn(c, p)]
	if parts[0] is None:
		return None
	return parts[0] + (parts[1] or 0) - (parts[2] or 0)

@ratio("asset_turnover", "Asset turnover", "معدل دوران الأصول", "Efficiency", "times")
def _(c, p): return _div(c.get("revenue"), _avg(c, p, "total_assets"))

@ratio("fixed_asset_turnover", "Fixed asset turnover", "معدل دوران الأصول الثابتة", "Efficiency", "times")
def _(c, p): return _div(c.get("revenue"), _avg(c, p, "ppe_net"))

@ratio("wc_turnover", "Working capital turnover", "معدل دوران رأس المال العامل", "Efficiency", "times")
def _(c, p): return _div(c.get("revenue"), c["working_capital"]) if c["working_capital"] > 0 else None

@ratio("opex_to_revenue", "Operating expenses to revenue", "المصروفات التشغيلية إلى الإيرادات", "Efficiency", "pct", False)
def _(c, p): return _div(c.get("sga"), c.get("revenue"))

@ratio("capex_intensity", "Capex intensity", "كثافة النفقات الرأسمالية", "Efficiency", "pct", False)
def _(c, p): return _div(c.get("capex"), c.get("revenue")) if c.get("capex") else None

# ---------------- Profitability ----------------
@ratio("gross_margin", "Gross margin", "هامش الربح الإجمالي", "Profitability", "pct")
def _(c, p): return _div(c["gross_profit"], c.get("revenue"))

@ratio("ebitda_margin", "EBITDA margin", "هامش الأرباح قبل الفوائد والضرائب والإهلاك", "Profitability", "pct")
def _(c, p): return _div(c["ebitda"], c.get("revenue"))

@ratio("operating_margin", "Operating margin", "هامش الربح التشغيلي", "Profitability", "pct")
def _(c, p): return _div(c["ebit"], c.get("revenue"))

@ratio("net_margin", "Net margin", "هامش صافي الربح", "Profitability", "pct")
def _(c, p): return _div(c["net_income"], c.get("revenue"))

@ratio("roa", "Return on assets", "العائد على الأصول", "Profitability", "pct")
def _(c, p): return _div(c["net_income"], _avg(c, p, "total_assets"))

@ratio("roe", "Return on equity", "العائد على حقوق الملكية", "Profitability", "pct")
def _(c, p):
	eq = _avg(c, p, "equity")
	return _div(c["net_income"], eq) if eq > 0 else None

@ratio("roce", "Return on capital employed", "العائد على رأس المال المستخدم", "Profitability", "pct")
def _(c, p): return _div(c["ebit"], c["total_assets"] - c["current_liabilities"])

@ratio("roic", "Return on invested capital", "العائد على رأس المال المستثمر", "Profitability", "pct")
def _(c, p):
	ebt = c["ebt"]
	tax_rate = _div(c.get("tax_expense", 0), ebt) if ebt > 0 else 0
	invested = c["total_debt"] + c["equity"] - c.get("cash", 0)
	return _div(c["ebit"] * (1 - (tax_rate or 0)), invested) if invested > 0 else None

@ratio("cash_roa", "Cash return on assets", "العائد النقدي على الأصول", "Profitability", "pct")
def _(c, p): return _div(c.get("cfo"), _avg(c, p, "total_assets")) if c.get("cfo") is not None else None

@ratio("effective_tax_rate", "Effective Zakat / tax rate", "معدل الزكاة/الضريبة الفعلي", "Profitability", "pct", False)
def _(c, p): return _div(c.get("tax_expense"), c["ebt"]) if c["ebt"] > 0 else None

# ---------------- Solvency ----------------
@ratio("debt_to_equity", "Debt to equity", "الدين إلى حقوق الملكية", "Solvency", "times", False)
def _(c, p): return _div(c["total_debt"], c["equity"]) if c["equity"] > 0 else None

@ratio("debt_to_assets", "Debt to assets", "الدين إلى الأصول", "Solvency", "pct", False)
def _(c, p): return _div(c["total_debt"], c["total_assets"])

@ratio("liabilities_to_assets", "Liabilities to assets", "المطلوبات إلى الأصول", "Solvency", "pct", False)
def _(c, p): return _div(c["total_liabilities"], c["total_assets"])

@ratio("equity_multiplier", "Equity multiplier", "مضاعف حقوق الملكية", "Solvency", "times", False)
def _(c, p): return _div(c["total_assets"], c["equity"]) if c["equity"] > 0 else None

@ratio("interest_coverage", "Interest coverage", "تغطية تكاليف التمويل", "Solvency", "times")
def _(c, p): return _div(c["ebit"], c.get("interest_expense")) if c.get("interest_expense") else None

@ratio("net_debt_to_ebitda", "Net debt to EBITDA", "صافي الدين إلى EBITDA", "Solvency", "times", False)
def _(c, p): return _div(c["total_debt"] - c.get("cash", 0), c["ebitda"]) if c["ebitda"] > 0 else None

@ratio("dscr", "Debt service coverage", "تغطية خدمة الدين", "Solvency", "times")
def _(c, p):
	service = float(c.get("interest_expense", 0)) + float(c.get("short_term_debt", 0))
	return _div(c["ebitda"], service) if service else None

@ratio("cash_flow_to_debt", "Operating cash flow to debt", "التدفق التشغيلي إلى الدين", "Solvency", "pct")
def _(c, p): return _div(c.get("cfo"), c["total_debt"]) if c["total_debt"] and c.get("cfo") is not None else None

# ---------------- Cash quality ----------------
@ratio("fcf_margin", "Free cash flow margin", "هامش التدفق النقدي الحر", "Cash quality", "pct")
def _(c, p): return _div(c.get("fcf"), c.get("revenue")) if c.get("cfo") is not None else None

@ratio("cash_conversion", "Cash conversion (CFO / net income)", "جودة الأرباح (التدفق/صافي الربح)", "Cash quality", "times")
def _(c, p): return _div(c.get("cfo"), c["net_income"]) if c["net_income"] > 0 and c.get("cfo") is not None else None

@ratio("accruals_ratio", "Accruals to assets", "المستحقات إلى الأصول", "Cash quality", "pct", False)
def _(c, p): return _div(c["net_income"] - float(c.get("cfo") or 0), c["total_assets"]) if c.get("cfo") is not None else None

# ---------------- Growth ----------------
def _growth(key):
	def fn(c, p):
		if not p or not p.get(key):
			return None
		return _div(float(c.get(key) or 0) - float(p.get(key)), abs(float(p.get(key))))
	return fn

for _code, _key, _label, _ar in [
	("revenue_growth", "revenue", "Revenue growth", "نمو الإيرادات"),
	("gross_profit_growth", "gross_profit", "Gross profit growth", "نمو الربح الإجمالي"),
	("net_income_growth", "net_income", "Net income growth", "نمو صافي الربح"),
	("asset_growth", "total_assets", "Asset growth", "نمو الأصول"),
	("receivables_growth", "receivables", "Receivables growth", "نمو الذمم المدينة"),
]:
	REGISTRY.append(Ratio(_code, _label, _ar, "Growth", "pct", _code != "receivables_growth", _growth(_key)))


REG = {r.code: r for r in REGISTRY}


def compute_all(cur: dict, prev: dict | None = None) -> list[dict]:
	out = []
	for r in REGISTRY:
		try:
			value = r.fn(cur, prev)
		except (KeyError, TypeError, ZeroDivisionError):
			value = None
		out.append({"code": r.code, "label": r.label, "label_ar": r.label_ar, "category": r.category,
			"unit": r.unit, "higher_is_better": r.higher_is_better, "value": value})
	return out
