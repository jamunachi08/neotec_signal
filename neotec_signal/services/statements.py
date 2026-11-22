"""Turn the ERPNext GL into normalised statement lines.

- `auto_map` classifies every leaf account of a company into a statement line
  using root type, account type and the names of its parent groups. Rows a user
  edited (auto_mapped = 0) are never overwritten.
- `period_statement` returns raw lines for a period (balance-sheet lines as at
  the end date, income-statement lines as movements in the period).
- `movement_matrix` returns per-day or per-week movements by line for Ledger Pulse.

Sign convention: every line is positive in its natural direction (assets and
expenses debit-positive; liabilities, equity and income credit-positive).
"""

from __future__ import annotations

from datetime import date, timedelta

import frappe
from frappe.utils import add_days, get_last_day, getdate, now_datetime

from neotec_signal.engines.statements import LINE_CODES

INCOME_LINES = {"revenue", "other_income"}
EXPENSE_LINES = {"cogs", "sga", "depreciation", "interest_expense", "tax_expense"}
ASSET_LINES = {"cash", "receivables", "inventory", "other_current_assets", "ppe_net", "other_non_current_assets"}
CREDIT_LINES = {"payables", "short_term_debt", "other_current_liabilities", "long_term_debt",
	"other_non_current_liabilities", "share_capital", "retained_earnings", "other_equity"} | INCOME_LINES
PNL_LINES = INCOME_LINES | EXPENSE_LINES
EXCLUDED_VOUCHERS = ("Period Closing Voucher",)


# ------------------------------------------------------------------ mapping
def _has(text, *words):
	t = (text or "").lower()
	return any(w in t for w in words)


def classify(acc: dict, ancestors: list[str]) -> str:
	"""Return a line code for a leaf account. `ancestors` are lower-case names of
	parent groups. Rules follow the standard ERPNext chart and common Saudi charts
	(English or Arabic names)."""
	root, atype, name = acc.get("root_type"), acc.get("account_type") or "", acc.get("account_name") or ""
	anc = " | ".join(ancestors)
	if root == "Income":
		if _has(anc, "indirect income", "other income", "إيرادات أخرى", "إيرادات غير مباشرة") or _has(name, "interest income", "other income", "gain"):
			return "other_income"
		return "revenue"
	if root == "Expense":
		indirect = _has(anc, "indirect expense", "مصروفات غير مباشرة", "المصروفات غير المباشرة")
		if atype in ("Cost of Goods Sold", "Stock Adjustment") or (not indirect and _has(anc, "direct expense", "stock expense", "cost of sales", "تكلفة")):
			return "cogs"
		if atype == "Depreciation" or _has(name, "depreciation", "amortization", "amortisation", "إهلاك", "استهلاك"):
			return "depreciation"
		if _has(name, "zakat", "income tax", "زكاة", "ضريبة الدخل"):
			return "tax_expense"
		if _has(name, "interest", "finance cost", "financing cost", "murabaha", "loan", "تمويل", "فوائد"):
			return "interest_expense"
		return "sga"
	if root == "Asset":
		if atype in ("Bank", "Cash"):
			return "cash"
		if atype == "Receivable":
			return "receivables"
		if atype == "Stock":
			return "inventory"
		if atype in ("Fixed Asset", "Accumulated Depreciation", "Capital Work in Progress"):
			return "ppe_net"
		if _has(anc, "current asset", "أصول متداولة", "الأصول المتداولة"):
			return "other_current_assets"
		return "other_non_current_assets"
	if root == "Liability":
		current = _has(anc, "current liabilit", "مطلوبات متداولة", "الخصوم المتداولة", "المطلوبات المتداولة")
		if atype == "Payable":
			return "payables"
		if _has(name, "loan", "borrowing", "facility", "murabaha payable", "قرض", "تمويل"):
			return "short_term_debt" if current else "long_term_debt"
		return "other_current_liabilities" if current else "other_non_current_liabilities"
	if root == "Equity":
		if _has(name, "capital stock", "share capital", "paid up", "رأس المال"):
			return "share_capital"
		if _has(name, "retained", "accumulated profit", "أرباح مبقاة", "الأرباح المبقاة"):
			return "retained_earnings"
		return "other_equity"
	return "ignore"


def auto_map(company: str) -> str:
	"""Create or refresh the Statement Line Map of a company. Returns its name."""
	leaves = frappe.get_all("Account", filters={"company": company, "is_group": 0},
		fields=["name", "account_name", "root_type", "account_type", "lft", "rgt"], order_by="lft")
	groups = frappe.get_all("Account", filters={"company": company, "is_group": 1},
		fields=["account_name", "lft", "rgt"])
	if frappe.db.exists("Statement Line Map", company):
		doc = frappe.get_doc("Statement Line Map", company)
	else:
		doc = frappe.new_doc("Statement Line Map")
		doc.company = company
	manual = {row.account: row for row in doc.items if not row.auto_mapped}
	rows = []
	for acc in leaves:
		if acc.name in manual:
			row = manual[acc.name]
			rows.append({"account": row.account, "line_code": row.line_code, "root_type": acc.root_type, "auto_mapped": 0})
			continue
		anc = [g.account_name.lower() for g in groups if g.lft < acc.lft and g.rgt > acc.rgt]
		rows.append({"account": acc.name, "line_code": classify(acc, anc), "root_type": acc.root_type, "auto_mapped": 1})
	doc.set("items", rows)
	doc.last_auto_map = now_datetime()
	doc.unmapped_count = sum(1 for r in rows if r["line_code"] == "ignore")
	doc.flags.ignore_permissions = True
	doc.save()
	return doc.name


def account_line_map(company: str) -> dict:
	"""{leaf account: line_code} with group rows expanded to their descendants."""
	if not frappe.db.exists("Statement Line Map", company):
		auto_map(company)
	items = frappe.get_all("Statement Line Map Item", filters={"parent": company, "parenttype": "Statement Line Map"},
		fields=["account", "line_code"])
	out, group_rows = {}, []
	for it in items:
		is_group, lft, rgt = frappe.db.get_value("Account", it.account, ["is_group", "lft", "rgt"]) or (0, 0, 0)
		if is_group:
			group_rows.append((lft, rgt, it.line_code))
		else:
			out[it.account] = it.line_code
	for lft, rgt, code in group_rows:
		for leaf in frappe.get_all("Account", filters={"company": company, "is_group": 0, "lft": [">", lft], "rgt": ["<", rgt]}, pluck="name"):
			out.setdefault(leaf, code)
	return {k: v for k, v in out.items() if v and v != "ignore"}


def natural(line: str, debit_minus_credit: float) -> float:
	return -debit_minus_credit if line in CREDIT_LINES else debit_minus_credit


# ------------------------------------------------------------------ statements
def period_statement(company: str, from_date, to_date) -> dict:
	mapping = account_line_map(company)
	rows = frappe.db.sql(
		"""
		select account,
			sum(debit - credit) as closing,
			sum(case when posting_date >= %(f)s and voucher_type not in %(ex)s then debit - credit else 0 end) as movement,
			sum(case when posting_date >= %(f)s and voucher_type not in %(ex)s then debit else 0 end) as period_debit,
			sum(case when posting_date >= %(f)s and voucher_type not in %(ex)s then credit else 0 end) as period_credit
		from `tabGL Entry`
		where company = %(c)s and is_cancelled = 0 and posting_date <= %(t)s
		group by account
		""", {"c": company, "f": from_date, "t": to_date, "ex": EXCLUDED_VOUCHERS}, as_dict=True)
	lines = {code: 0.0 for code in LINE_CODES}
	unclosed_profit = 0.0
	capex = 0.0
	acct_types = {a.name: a for a in frappe.get_all("Account", filters={"company": company},
		fields=["name", "root_type", "account_type"])}
	for r in rows:
		acc = acct_types.get(r.account)
		if acc and acc.root_type in ("Income", "Expense"):
			unclosed_profit -= float(r.closing or 0)
		if acc and acc.account_type in ("Fixed Asset", "Capital Work in Progress"):
			capex += float(r.period_debit or 0)
			if acc.account_type == "Capital Work in Progress":
				capex -= float(r.period_credit or 0)
		line = mapping.get(r.account)
		if not line:
			continue
		amount = float(r.movement or 0) if line in PNL_LINES else float(r.closing or 0)
		lines[line] = lines.get(line, 0.0) + natural(line, amount)
	lines["retained_earnings"] += unclosed_profit
	lines["capex"] = max(capex, 0.0)
	lines["days"] = (getdate(to_date) - getdate(from_date)).days + 1
	lines.pop("cfo", None)
	return lines


def periods(company: str, period_type: str, count: int, to_date) -> list[dict]:
	"""Most recent `count` periods ending on or before to_date, oldest first."""
	to_d = getdate(to_date)
	out = []
	if period_type == "Quarter":
		q_end = get_last_day(date(to_d.year, ((to_d.month - 1) // 3) * 3 + 3, 1))
		end = min(q_end, to_d)
		for _ in range(count):
			start = date(end.year, ((end.month - 1) // 3) * 3 + 1, 1)
			out.append({"label": f"Q{(start.month - 1) // 3 + 1} {start.year}", "from": start, "to": end})
			end = start - timedelta(days=1)
	else:
		years = frappe.db.sql(
			"""
			select fy.name, fy.year_start_date, fy.year_end_date from `tabFiscal Year` fy
			where fy.disabled = 0 and fy.year_start_date <= %(t)s
				and (not exists (select 1 from `tabFiscal Year Company` c where c.parent = fy.name)
					or exists (select 1 from `tabFiscal Year Company` c where c.parent = fy.name and c.company = %(c)s))
			order by fy.year_start_date desc limit %(n)s
			""", {"t": to_d, "c": company, "n": count}, as_dict=True)
		for y in years:
			out.append({"label": f"FY {y.name}", "from": y.year_start_date, "to": min(y.year_end_date, to_d)})
	return list(reversed(out))


# ------------------------------------------------------------------ pulse matrix
def movement_matrix(company: str, to_date, periods_back: int, granularity: str = "Daily"):
	"""Return (period_keys, line_labels, matrix) of natural-sign movements by line.
	Daily mode keeps only days with at least one posting (weekends drop out)."""
	mapping = account_line_map(company)
	to_d = getdate(to_date)
	span = periods_back * (7 if granularity == "Weekly" else 2) + 14
	from_d = add_days(to_d, -span)
	rows = frappe.db.sql(
		"""
		select posting_date, account, sum(debit - credit) as amt
		from `tabGL Entry`
		where company = %(c)s and is_cancelled = 0 and posting_date between %(f)s and %(t)s
			and voucher_type not in %(ex)s and ifnull(is_opening, 'No') = 'No'
		group by posting_date, account
		""", {"c": company, "f": from_d, "t": to_d, "ex": EXCLUDED_VOUCHERS}, as_dict=True)
	buckets: dict = {}
	used_lines = set()
	for r in rows:
		line = mapping.get(r.account)
		if not line:
			continue
		d = getdate(r.posting_date)
		key = (d - timedelta(days=d.weekday())).isoformat() if granularity == "Weekly" else d.isoformat()
		buckets.setdefault(key, {})
		buckets[key][line] = buckets[key].get(line, 0.0) + natural(line, float(r.amt or 0))
		used_lines.add(line)
	keys = sorted(buckets)[-(periods_back + 1):]
	labels = [c for c in LINE_CODES if c in used_lines]
	matrix = [[buckets[k].get(c, 0.0) for c in labels] for k in keys]
	return keys, labels, matrix
