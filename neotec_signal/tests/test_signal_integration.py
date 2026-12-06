"""End-to-end integration test on a real ERPNext site.

	bench --site <test-site> set-config allow_tests true
	bench --site <test-site> run-tests --app neotec_signal --module neotec_signal.tests.test_signal_integration

Creates its own company (Signal Test Co) with two years of activity, then runs
every Neotec Signal feature against it.
"""

import random

import frappe
try:  # Frappe v16
	from frappe.tests import IntegrationTestCase as FrappeTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

COMPANY = "Signal Test Co"
ABBR = "STC"


def _acc(root_type=None, account_type=None, like=None):
	filters = {"company": COMPANY, "is_group": 0}
	if root_type:
		filters["root_type"] = root_type
	if account_type:
		filters["account_type"] = account_type
	if like:
		filters["account_name"] = ["like", f"%{like}%"]
	return frappe.db.get_value("Account", filters, "name")


def setup_company():
	if not frappe.db.exists("Warehouse Type", "Transit"):
		# fresh site without the setup wizard: install ERPNext master fixtures first
		from erpnext.setup.setup_wizard.operations.install_fixtures import install
		install("Saudi Arabia")
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc({"doctype": "Company", "company_name": COMPANY, "abbr": ABBR, "default_currency": "SAR",
			"country": "Saudi Arabia", "chart_of_accounts": "Standard"}).insert(ignore_permissions=True)
	for year in (2024, 2025, 2026):
		name = str(year)
		if not frappe.db.exists("Fiscal Year", name):
			frappe.get_doc({"doctype": "Fiscal Year", "year": name, "year_start_date": f"{year}-01-01",
				"year_end_date": f"{year}-12-31"}).insert(ignore_permissions=True)
	for pl, flag in (("Signal Selling", "selling"), ("Signal Buying", "buying")):
		if not frappe.db.exists("Price List", pl):
			frappe.get_doc({"doctype": "Price List", "price_list_name": pl, "currency": "SAR", flag: 1, "enabled": 1}
				).insert(ignore_permissions=True)
	frappe.db.set_single_value("Signal Settings", "default_company", COMPANY)
	frappe.db.set_single_value("Signal Settings", "cash_simulations", 400)


def je(date, lines, remark="test"):
	doc = frappe.get_doc({"doctype": "Journal Entry", "company": COMPANY, "posting_date": date, "user_remark": remark,
		"accounts": [{"account": a, "debit_in_account_currency": d, "credit_in_account_currency": c, **(extra or {})}
			for a, d, c, extra in lines]})
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def seed_ledger():
	if frappe.db.count("Journal Entry", {"company": COMPANY, "user_remark": "seed"}) > 0:
		return
	cash = _acc("Asset", "Cash") or _acc("Asset", "Bank")
	sales = _acc("Income", like="Sales")
	admin = _acc("Expense", like="Administrative") or _acc("Expense", like="Expense")
	cogs = _acc("Expense", "Cost of Goods Sold")
	capital = _acc("Equity", like="Capital")
	je("2024-01-02", [(cash, 2_000_000, 0, None), (capital, 0, 2_000_000, None)], "seed")
	rng = random.Random(3)
	d = getdate("2024-01-03")
	end = getdate(add_days(today(), -1))
	n = 0
	while d <= end:
		if d.weekday() < 5 and rng.random() < 0.35:  # sparse business days keep the test fast
			rev = round(rng.gauss(40_000, 4_000), 2)
			exp = round(rng.gauss(12_000, 1_500), 2)
			cost = round(rev * 0.55, 2)
			je(d, [(cash, rev, 0, None), (sales, 0, rev, None)], "seed")
			je(d, [(admin, exp, 0, None), (cogs, cost, 0, None), (cash, 0, exp + cost, None)], "seed")
			n += 1
		d = add_days(d, 1)
	return n


def seed_invoices():
	if frappe.db.exists("Customer", "Slow Payer"):
		return
	for c in ("Slow Payer", "Fast Payer"):
		frappe.get_doc({"doctype": "Customer", "customer_name": c, "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
			"territory": frappe.db.get_value("Territory", {"is_group": 0})}).insert(ignore_permissions=True)
	if not frappe.db.exists("Item", "SIG-SERVICE"):
		frappe.get_doc({"doctype": "Item", "item_code": "SIG-SERVICE", "item_name": "Signal Service",
			"item_group": frappe.db.get_value("Item Group", {"is_group": 0}), "is_stock_item": 0, "stock_uom": "Nos"}
			).insert(ignore_permissions=True)
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
	cc = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 0})
	income = _acc("Income", like="Sales")

	def invoice(customer, posting, due, amount):
		si = frappe.get_doc({"doctype": "Sales Invoice", "company": COMPANY, "customer": customer, "posting_date": posting,
			"set_posting_time": 1, "due_date": due, "currency": "SAR", "conversion_rate": 1,
			"selling_price_list": "Signal Selling", "price_list_currency": "SAR", "plc_conversion_rate": 1,
			"items": [{"item_code": "SIG-SERVICE", "qty": 1, "rate": amount, "income_account": income, "cost_center": cc}]})
		si.insert(ignore_permissions=True)
		si.submit()
		return si

	def pay(si, on):
		pe = get_payment_entry("Sales Invoice", si.name)
		pe.posting_date = on
		pe.reference_no = si.name
		pe.reference_date = on
		pe.insert(ignore_permissions=True)
		pe.submit()

	base = getdate(add_days(today(), -200))
	for i in range(4):
		s = invoice("Slow Payer", add_days(base, i * 20), add_days(base, i * 20 + 30), 50_000)
		pay(s, add_days(base, i * 20 + 30 + 45))
		f = invoice("Fast Payer", add_days(base, i * 20), add_days(base, i * 20 + 30), 50_000)
		pay(f, add_days(base, i * 20 + 30 + 1))
	invoice("Slow Payer", today(), add_days(today(), 10), 80_000)
	invoice("Fast Payer", today(), add_days(today(), 10), 80_000)


class TestSignalIntegration(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		setup_company()
		seed_ledger()
		seed_invoices()
		frappe.db.commit()

	def test_01_auto_map(self):
		from neotec_signal.services.statements import account_line_map, auto_map
		auto_map(COMPANY)
		m = account_line_map(COMPANY)
		codes = set(m.values())
		for needed in ("cash", "receivables", "revenue", "cogs", "sga", "share_capital", "payables"):
			self.assertIn(needed, codes, f"auto-map produced no {needed} line")
		self.assertEqual(m.get(_acc("Asset", "Receivable")), "receivables")

	def test_02_statement_balances(self):
		from neotec_signal.engines.statements import derive
		from neotec_signal.services.statements import period_statement
		s = derive(period_statement(COMPANY, "2024-01-01", "2024-12-31"))
		self.assertGreater(s["revenue"], 0)
		# the balance sheet must balance: assets = liabilities + equity (incl. unclosed profit)
		self.assertAlmostEqual(s["total_assets"], s["total_liabilities"] + s["equity"], delta=1.0)

	def test_03_pulse(self):
		from neotec_signal.services import pulse
		res = pulse.compute(COMPANY)
		self.assertIsNotNone(res["latest"], res.get("message"))
		self.assertTrue(0 <= res["latest"]["score"] <= 100)
		self.assertTrue(frappe.db.exists("Pulse Score", {"company": COMPANY}))
		# a large unusual posting today should push the score up
		cash = _acc("Asset", "Cash") or _acc("Asset", "Bank")
		capital = _acc("Equity", like="Capital")
		je(today(), [(cash, 9_000_000, 0, None), (capital, 0, 9_000_000, None)], "spike")
		spiked = pulse.compute(COMPANY)
		self.assertGreaterEqual(spiked["latest"]["score"], 90)
		self.assertIn(spiked["latest"]["drivers"][0]["code"], ("share_capital", "cash"))

	def test_04_health(self):
		doc = frappe.get_doc({"doctype": "Financial Health Run", "company": COMPANY, "period_type": "Fiscal Year",
			"periods": 3, "to_date": today()}).insert()
		self.assertEqual(doc.status, "Completed", doc.error)
		self.assertTrue(doc.grade)
		self.assertIsNotNone(doc.altman_z)
		self.assertGreater(len(doc.ratios), 30)
		self.assertTrue(doc.narrative and doc.narrative_ar)
		self.assertTrue(frappe.db.exists("Signal Run", {"signal": "FIN_HEALTH", "status": "Success"}))
		# 0.2.0: extra distress models and economic value added
		self.assertIsNotNone(doc.springate_score)
		self.assertTrue(0 <= doc.zmijewski_probability <= 100)
		self.assertRegex(doc.distress_signals, r"^\d of 4$")
		self.assertTrue(doc.wacc_used and doc.eva_amount)
		self.assertIn("economic value", doc.narrative)
		q = frappe.get_doc({"doctype": "Financial Health Run", "company": COMPANY, "period_type": "Quarter",
			"periods": 4, "to_date": today()}).insert()
		self.assertEqual(q.status, "Completed", q.error)

	def test_05_cash(self):
		frappe.get_doc({"doctype": "Recurring Cash Item", "company": COMPANY, "description": "Payroll",
			"direction": "Outflow", "amount": 150_000, "frequency": "Monthly", "next_date": add_days(today(), 20)}
			).insert()
		doc = frappe.get_doc({"doctype": "Cash Forecast Run", "company": COMPANY, "start_date": today(), "weeks": 13,
			"simulations": 300, "buffer": 100_000, "suppliers_on_time": 1}).insert()
		self.assertEqual(doc.status, "Completed", doc.error)
		self.assertEqual(len(doc.forecast_weeks), 13)
		self.assertGreater(doc.opening_balance, 0)
		self.assertEqual(doc.open_receivables, 160_000)
		self.assertEqual(doc.collections[0].customer, "Slow Payer")
		self.assertAlmostEqual(doc.collections[0].expected_delay, 45, delta=0.5)

	def test_06_treasury(self):
		from neotec_signal import demo
		res = demo.load_sample(COMPANY)
		snap = frappe.get_doc("Portfolio Snapshot", res["snapshot"])
		self.assertGreater(snap.market_value, 0)
		self.assertGreater(len(snap.holdings), 3)
		self.assertIsNotNone(snap.volatility)
		self.assertIsNotNone(snap.var_amount)
		self.assertIsNotNone(snap.beta)
		self.assertTrue(snap.ladder)
		# regression guard: unpriced instruments must not create artificial losses in the return series
		import json
		series = json.loads(snap.series_json)
		from neotec_signal.engines import portfolio_metrics as pm
		daily = pm.simple_returns([v for v in series["values"] if v])
		self.assertGreater(min(daily), -0.25, "a single-day drop over 25% means a valuation gap")
		sukuk = next(h for h in snap.holdings if h.instrument == "SAMPLE-SUKUK-2029")
		self.assertGreater(sukuk.market_value, 2_000_000)
		# 0.2.0: money-weighted return, drawdown statistics, profit-rate sensitivity
		self.assertTrue(-50 < snap.money_weighted_return < 100)
		self.assertGreater(snap.fi_value, 2_000_000)
		for code in ("SAMPLE-MURABAHA-30", "SAMPLE-MURABAHA-90"):
			mat = frappe.db.get_value("Signal Instrument", code, "maturity_date")
			if getdate(mat) < getdate(today()):
				self.assertIn(f"{code} matured", snap.breaches or "")
		self.assertGreater(snap.fi_modified_duration, 0)
		self.assertGreater(snap.fi_dv01, 0)
		shocks = {r.shift_bp: r.value_change for r in snap.rate_shocks}
		self.assertLess(shocks[100], 0)
		self.assertGreater(shocks[-100], 0)
		self.assertIsNotNone(snap.ulcer_index)
		# oversell is refused
		bad = frappe.get_doc({"doctype": "Treasury Transaction", "portfolio": "SAMPLE Treasury", "transaction_type": "Sell",
			"instrument": "SAMPLE-CEMENT", "transaction_date": today(), "qty": 999_999, "price": 40}).insert()
		self.assertRaises(frappe.ValidationError, bad.submit)
		# a valid sale records realised gain
		ok = frappe.get_doc({"doctype": "Treasury Transaction", "portfolio": "SAMPLE Treasury", "transaction_type": "Sell",
			"instrument": "SAMPLE-ENERGY", "transaction_date": today(), "qty": 1000, "price": 30}).insert()
		ok.submit()
		self.assertNotEqual(ok.realised_gain, 0)
		# cancelling the first energy purchase would uncover later sales
		first_buy = frappe.get_all("Treasury Transaction", filters={"portfolio": "SAMPLE Treasury", "instrument": "SAMPLE-CEMENT",
			"transaction_type": "Buy", "docstatus": 1}, pluck="name")[0]
		self.assertRaises(frappe.ValidationError, frappe.get_doc("Treasury Transaction", first_buy).cancel)
		# liquidity plan
		plan = frappe.get_doc({"doctype": "Liquidity Plan", "portfolio": "SAMPLE Treasury", "target_amount": 2_500_000,
			"horizon_days": 5, "risk_aversion": "Medium"}).insert()
		self.assertEqual(plan.status, "Completed", plan.error)
		self.assertAlmostEqual(plan.raised + plan.shortfall, 2_500_000, delta=1)
		self.assertEqual(frappe.db.get_value("Signal Instrument", "SAMPLE-BANK", "sharia_status"), "Compliant")

	def test_07_qr(self):
		if not frappe.db.exists("Supplier", "QR Supplier"):
			frappe.get_doc({"doctype": "Supplier", "supplier_name": "QR Supplier", "tax_id": "300000000000003",
				"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0})}).insert()
		from neotec_signal.engines import zatca_qr
		cc = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 0})

		def pi(total):
			return frappe.get_doc({"doctype": "Purchase Invoice", "company": COMPANY, "supplier": "QR Supplier",
				"posting_date": today(), "bill_date": today(), "currency": "SAR", "conversion_rate": 1,
				"buying_price_list": "Signal Buying", "price_list_currency": "SAR", "plc_conversion_rate": 1,
				"signal_supplier_qr": zatca_qr.encode("QR Supplier", "300000000000003", f"{today()}T09:00:00Z", total, "0.00"),
				"items": [{"item_code": "SIG-SERVICE", "qty": 1, "rate": 1000, "expense_account": _acc("Expense", like="Administrative"),
					"cost_center": cc}]}).insert()
		self.assertEqual(pi("1000.00").signal_qr_status, "Verified")
		self.assertEqual(pi("1100.00").signal_qr_status, "Mismatch")
		frappe.db.set_single_value("Signal Settings", "qr_block_submit", 1)
		frappe.clear_document_cache("Signal Settings", "Signal Settings")
		bad = pi("1100.00")
		self.assertRaises(frappe.ValidationError, bad.submit)
		frappe.db.set_single_value("Signal Settings", "qr_block_submit", 0)

	def test_08_cockpit_and_registry(self):
		from neotec_signal import api
		from neotec_signal.services import registry
		# never-run signals turn stale; a run through the API makes them active again
		registry.sweep()
		self.assertEqual(frappe.db.get_value("Signal Definition", "CASH_LAB", "status"), "Active")
		api.run_pulse(COMPANY)
		data = api.get_cockpit(COMPANY)
		for key in ("pulse", "health", "cash", "portfolios", "registry", "qr"):
			self.assertIn(key, data)
		self.assertTrue(data["portfolios"])
		registry.sweep()
		self.assertEqual(frappe.db.get_value("Signal Definition", "LEDGER_PULSE", "status"), "Active")

	def test_09_mcp(self):
		from neotec_signal import mcp_server as m
		frappe.db.set_single_value("Signal Settings", {"mcp_enabled": 1, "mcp_allow_actions": 0})
		frappe.clear_document_cache("Signal Settings", "Signal Settings")
		init = m.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
			"params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
		self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
		self.assertIsNone(m.handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}))
		tools = m.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
		self.assertEqual(len(tools), 10)
		# every indicator of every tool answers (action ones refuse cleanly while disabled)
		for name, spec in m.TOOLS.items():
			for ind in spec["indicators"]:
				args = {"indicator": ind, "company": COMPANY, "target_amount": 1_000_000, "purchase_invoice":
					frappe.db.get_value("Purchase Invoice", {"company": COMPANY}, "name")}
				res = m.handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": name, "arguments": args}})
				self.assertIn("result", res, f"{name}.{ind}")
				result = res["result"]
				if (name, ind) == ("liquidity_plan", "plan_cash_raise"):
					self.assertTrue(result["isError"])
					self.assertIn("disabled", result["content"][0]["text"])
				else:
					self.assertFalse(result["isError"], f"{name}.{ind}: {result['content'][0]['text']}")
					self.assertIn("columns", result["structuredContent"])
		# several indicators in one call
		multi = m.call_tool_payload("treasury", {"indicator": ["get_performance", "get_rate_sensitivity"], "company": COMPANY})
		self.assertEqual(set(multi), {"get_performance", "get_rate_sensitivity"})
		perf = dict(multi["get_performance"]["rows"])
		self.assertIsNotNone(perf["money_weighted_return_annual"])
		# fuzzy search finds the right indicator from abbreviations and typos
		for query, expected in (("dso", "get_ratios"), ("altmann z score", "get_scores"), ("duraton dv01", "get_rate_sensitivity"),
				("value at risk", "get_risk"), ("days sales outstanding", "get_ratios"), ("interest coverage", "get_ratios"), ("who to chase", "get_collection_priority"), ("xirr", "get_performance")):
			rows = m.search_metrics(query)["rows"]
			self.assertTrue(rows and rows[0][1] == expected, f"{query} -> {rows[:2]}")
		# limit keeps the tail
		self.assertEqual(len(m.call_tool_payload("financial_health", {"indicator": "get_ratios", "company": COMPANY, "limit": -3})["rows"]), 3)
		# unknown indicator suggests the closest one
		bad = m.handle_rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "treasury", "arguments": {"indicator": "get_risks"}}})
		self.assertTrue(bad["result"]["isError"])
		self.assertIn("get_risk", bad["result"]["content"][0]["text"])
		self.assertEqual(m.handle_rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope"}})["error"]["code"], -32602)
		self.assertEqual(m.handle_rpc({"jsonrpc": "2.0", "id": 6, "method": "nope"})["error"]["code"], -32601)
		# prompts
		plist = m.handle_rpc({"jsonrpc": "2.0", "id": 7, "method": "prompts/list"})["result"]["prompts"]
		self.assertEqual({p["name"] for p in plist}, {"month_end_review", "treasury_review", "liquidity_stress", "board_pack"})
		pg = m.handle_rpc({"jsonrpc": "2.0", "id": 8, "method": "prompts/get", "params": {"name": "liquidity_stress", "arguments": {"amount": "2000000"}}})
		self.assertIn("2000000", pg["result"]["messages"][0]["content"]["text"])
		self.assertIn("error", m.handle_rpc({"jsonrpc": "2.0", "id": 9, "method": "prompts/get", "params": {"name": "liquidity_stress"}}))
		# actions allowed -> a plan is created
		frappe.db.set_single_value("Signal Settings", "mcp_allow_actions", 1)
		frappe.clear_document_cache("Signal Settings", "Signal Settings")
		plan = m.call_tool_payload("liquidity_plan", {"indicator": "plan_cash_raise", "company": COMPANY, "target_amount": 1_500_000, "horizon_days": 5})
		self.assertTrue(plan["rows"])
		# a user without Signal roles is refused
		if not frappe.db.exists("User", "nosignal@example.com"):
			frappe.get_doc({"doctype": "User", "email": "nosignal@example.com", "first_name": "No", "send_welcome_email": 0}).insert()
		frappe.set_user("nosignal@example.com")
		try:
			denied = m.handle_rpc({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
				"params": {"name": "treasury", "arguments": {"indicator": "get_holdings", "company": COMPANY}}})
			self.assertTrue(denied["result"]["isError"])
		finally:
			frappe.set_user("Administrator")
		frappe.db.set_single_value("Signal Settings", {"mcp_allow_actions": 0})
