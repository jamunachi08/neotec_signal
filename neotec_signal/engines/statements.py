"""Normalised financial statement lines and derived totals.

A statement is a plain dict keyed by line code. Inputs come from the GL (see
services/statements.py); this module only fills in derived lines so every ratio
works from the same definitions.

All income-statement amounts are positive numbers for their natural direction
(revenue positive, expenses positive). Balance sheet amounts are positive
balances. `days` is the number of days in the period (for turnover ratios).
"""

from __future__ import annotations

LINE_CODES = {
	# income statement
	"revenue": ("Revenue", "الإيرادات"),
	"cogs": ("Cost of goods sold", "تكلفة المبيعات"),
	"sga": ("Operating expenses (excl. depreciation)", "المصروفات التشغيلية (بدون الإهلاك)"),
	"depreciation": ("Depreciation and amortisation", "الإهلاك والاستنفاد"),
	"interest_expense": ("Finance cost", "تكاليف التمويل"),
	"other_income": ("Other income", "إيرادات أخرى"),
	"tax_expense": ("Zakat and income tax", "الزكاة وضريبة الدخل"),
	# balance sheet
	"cash": ("Cash and bank", "النقد وما في حكمه"),
	"receivables": ("Trade receivables", "الذمم المدينة"),
	"inventory": ("Inventory", "المخزون"),
	"other_current_assets": ("Other current assets", "أصول متداولة أخرى"),
	"ppe_net": ("Property, plant and equipment (net)", "الممتلكات والمعدات (صافي)"),
	"other_non_current_assets": ("Other non-current assets", "أصول غير متداولة أخرى"),
	"payables": ("Trade payables", "الذمم الدائنة"),
	"short_term_debt": ("Short-term borrowings", "قروض قصيرة الأجل"),
	"other_current_liabilities": ("Other current liabilities", "مطلوبات متداولة أخرى"),
	"long_term_debt": ("Long-term borrowings", "قروض طويلة الأجل"),
	"other_non_current_liabilities": ("Other non-current liabilities", "مطلوبات غير متداولة أخرى"),
	"share_capital": ("Share capital", "رأس المال"),
	"retained_earnings": ("Retained earnings", "الأرباح المبقاة"),
	"other_equity": ("Other equity", "حقوق ملكية أخرى"),
	# cash flow
	"capex": ("Capital expenditure", "النفقات الرأسمالية"),
	"cfo": ("Operating cash flow", "التدفق النقدي التشغيلي"),
}


def _g(s, k):
	v = s.get(k)
	return float(v) if v not in (None, "") else 0.0


def derive(lines: dict, prev: dict | None = None) -> dict:
	"""Return a new dict with derived totals added. `prev` (prior period,
	already derived) is used for the indirect operating cash flow if `cfo` is
	not supplied."""
	s = dict(lines)
	g = lambda k: _g(s, k)
	s["gross_profit"] = g("revenue") - g("cogs")
	s["ebitda"] = s["gross_profit"] - g("sga")
	s["ebit"] = s["ebitda"] - g("depreciation")
	s["ebt"] = s["ebit"] - g("interest_expense") + g("other_income")
	s["net_income"] = s["ebt"] - g("tax_expense")
	s["current_assets"] = g("cash") + g("receivables") + g("inventory") + g("other_current_assets")
	s["total_assets"] = s["current_assets"] + g("ppe_net") + g("other_non_current_assets")
	s["current_liabilities"] = g("payables") + g("short_term_debt") + g("other_current_liabilities")
	s["total_liabilities"] = s["current_liabilities"] + g("long_term_debt") + g("other_non_current_liabilities")
	s["equity"] = g("share_capital") + g("retained_earnings") + g("other_equity")
	s["total_debt"] = g("short_term_debt") + g("long_term_debt")
	s["working_capital"] = s["current_assets"] - s["current_liabilities"]
	if not s.get("cfo") and prev:
		d = lambda k: _g(s, k) - _g(prev, k)
		s["cfo"] = s["net_income"] + g("depreciation") - d("receivables") - d("inventory") \
			- d("other_current_assets") + d("payables") + d("other_current_liabilities")
		s["cfo_estimated"] = 1
	s["fcf"] = _g(s, "cfo") - g("capex")
	s.setdefault("days", 365)
	return s
