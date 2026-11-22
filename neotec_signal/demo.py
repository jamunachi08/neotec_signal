"""Sample treasury data for demos and training.

	bench --site <site> execute neotec_signal.demo.load_sample --kwargs "{'company': 'My Company'}"
	bench --site <site> execute neotec_signal.demo.remove_sample

Everything created is clearly named SAMPLE-*. Prices are synthetic (seeded
random walk) and are not market data. Running it twice does not duplicate.
"""

from __future__ import annotations

import math
import random

import frappe
from frappe.utils import add_days, getdate, today

PREFIX = "SAMPLE-"
INSTRUMENTS = [
	# code, name, type, sector, start price, daily vol, adv, spread
	("SAMPLE-ENERGY", "Sample Energy Co", "Equity", "Energy", 28.0, 0.012, 4_000_000, 0.02),
	("SAMPLE-BANK", "Sample Islamic Bank", "Equity", "Banks", 72.0, 0.015, 1_500_000, 0.05),
	("SAMPLE-CEMENT", "Sample Cement Co", "Equity", "Materials", 41.0, 0.018, 250_000, 0.06),
	("SAMPLE-INDEX", "Sample Market Index", "Fund", "Index", 11_800.0, 0.009, 0, 0),
]
PLACEMENTS = [
	("SAMPLE-MURABAHA-90", "Sample 90-day Murabaha", "Murabaha Deposit", 5.6, 90),
	("SAMPLE-MURABAHA-30", "Sample 30-day Murabaha", "Murabaha Deposit", 5.2, 30),
	("SAMPLE-SUKUK-2029", "Sample Sukuk 2029", "Sukuk", 5.9, 900),
]


def load_sample(company: str, days: int = 400, seed: int = 11):
	frappe.only_for(("System Manager", "Signal Manager"))
	currency = frappe.get_cached_value("Company", company, "default_currency") or "SAR"
	rng = random.Random(seed)
	start = add_days(today(), -days)

	for code, name, typ, sector, p0, vol, adv, spread in INSTRUMENTS:
		if not frappe.db.exists("Signal Instrument", code):
			frappe.get_doc({"doctype": "Signal Instrument", "instrument_code": code, "instrument_name": name,
				"instrument_type": typ, "sector": sector, "currency": currency, "exchange": "Sample",
				"is_benchmark": 1 if code == "SAMPLE-INDEX" else 0,
				"benchmark": None if code == "SAMPLE-INDEX" else None,
				"avg_daily_volume": adv, "bid_ask_spread": spread,
				"sharia_business_permissible": 1, "sharia_denominator": 1_000_000, "sharia_interest_debt": 180_000,
				"sharia_interest_cash": 90_000, "sharia_impermissible_income": 1, "sharia_total_income": 100,
				"sharia_notes": "Sample figures for demonstration."}).insert(ignore_permissions=True)
		if not frappe.db.exists("Signal Price", {"instrument": code}):
			price, d = p0, getdate(start)
			for _ in range(days):
				d = add_days(d, 1)
				if getdate(d).weekday() in (4, 5):  # Friday and Saturday closed
					continue
				price *= math.exp(rng.gauss(0.0002, vol))
				frappe.get_doc({"doctype": "Signal Price", "instrument": code, "price_date": d,
					"close": round(price, 4), "source": "Sample (synthetic)"}).insert(ignore_permissions=True)

	for code, name, typ, rate, tenor in PLACEMENTS:
		if not frappe.db.exists("Signal Instrument", code):
			s = add_days(today(), -int(tenor * 0.6)) if tenor < 365 else add_days(today(), -200)
			frappe.get_doc({"doctype": "Signal Instrument", "instrument_code": code, "instrument_name": name,
				"instrument_type": typ, "currency": currency, "exchange": "Sample Bank", "counterparty": "Sample Bank",
				"profit_rate": rate, "start_date": s, "maturity_date": add_days(s, tenor), "day_count": "ACT/360",
				"payment_frequency": "At Maturity", "break_cost_pct": 0.5}).insert(ignore_permissions=True)

	pf_name = "SAMPLE Treasury"
	if not frappe.db.exists("Treasury Portfolio", pf_name):
		frappe.get_doc({"doctype": "Treasury Portfolio", "portfolio_name": pf_name, "company": company,
			"currency": currency, "benchmark": "SAMPLE-INDEX", "max_single_weight": 35, "max_sector_weight": 50,
			"min_liquid_pct": 20, "mandate": "Sample mandate: capital preservation with liquidity for operations."}
			).insert(ignore_permissions=True)

	if not frappe.db.exists("Treasury Transaction", {"portfolio": pf_name}):
		def first_price(code):
			return frappe.db.get_value("Signal Price", {"instrument": code}, "close", order_by="price_date asc")

		def price_near(code, d):
			return frappe.db.get_value("Signal Price", {"instrument": code, "price_date": ["<=", d]}, "close",
				order_by="price_date desc") or first_price(code)

		txns = [
			("Buy", "SAMPLE-ENERGY", add_days(start, 5), 40_000),
			("Buy", "SAMPLE-BANK", add_days(start, 8), 12_000),
			("Buy", "SAMPLE-CEMENT", add_days(start, 20), 15_000),
			("Buy", "SAMPLE-ENERGY", add_days(start, 120), 20_000),
			("Sell", "SAMPLE-CEMENT", add_days(start, 260), 5_000),
		]
		for t, inst, d, qty in txns:
			_txn(pf_name, t, inst, d, qty=qty, price=price_near(inst, d), fees=round(qty * 0.0015 * float(price_near(inst, d)), 2))
		_txn(pf_name, "Dividend", "SAMPLE-ENERGY", add_days(start, 200), amount=36_000)
		for code, _n, _t, _r, _tenor in PLACEMENTS:
			sd = frappe.db.get_value("Signal Instrument", code, "start_date")
			units = 3_000_000 if "90" in code else (1_500_000 if "30" in code else 2_000_000)
			_txn(pf_name, "Buy", code, sd, qty=units, price=1)

	from neotec_signal.services.portfolio import screen_instrument, snapshot
	for code, *_ in INSTRUMENTS[:3]:
		screen_instrument(code)
	snap = snapshot(pf_name)
	frappe.db.commit()
	return {"portfolio": pf_name, "snapshot": snap}


def _txn(pf, t, inst, d, qty=0, price=0, fees=0, amount=0):
	doc = frappe.get_doc({"doctype": "Treasury Transaction", "portfolio": pf, "transaction_type": t, "instrument": inst,
		"transaction_date": d, "qty": qty, "price": price, "fees": fees, "amount": amount,
		"remarks": "Sample transaction"})
	doc.insert(ignore_permissions=True)
	doc.submit()


def remove_sample():
	frappe.only_for(("System Manager", "Signal Manager"))
	for name in frappe.get_all("Treasury Transaction", filters={"portfolio": "SAMPLE Treasury", "docstatus": 1},
			pluck="name", order_by="transaction_date desc, creation desc"):
		doc = frappe.get_doc("Treasury Transaction", name)
		doc.flags.ignore_permissions = True
		doc.cancel()
	for dt, flt in (("Liquidity Plan", {"portfolio": "SAMPLE Treasury"}),
			("Portfolio Snapshot", {"portfolio": "SAMPLE Treasury"}),
			("Treasury Transaction", {"portfolio": "SAMPLE Treasury"}),
			("Treasury Portfolio", {"name": "SAMPLE Treasury"}),
			("Signal Price", {"instrument": ["like", f"{PREFIX}%"]}),
			("Signal Instrument", {"name": ["like", f"{PREFIX}%"]})):
		for name in frappe.get_all(dt, filters=flt, pluck="name"):
			frappe.delete_doc(dt, name, ignore_permissions=True, force=True)
	frappe.db.commit()
