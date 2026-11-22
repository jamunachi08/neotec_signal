"""Signal Registry: definitions, run logging and the daily health sweep."""

from __future__ import annotations

import time
from contextlib import contextmanager

import frappe
from frappe.utils import add_days, now_datetime

from neotec_signal import __version__

SIGNALS = [
	{
		"signal_code": "LEDGER_PULSE", "title": "Ledger Pulse", "engine": "engines.turbulence",
		"schedule": "Daily", "stale_after_days": 3,
		"description": "Whole-ledger unusual-activity score (0-100) with the account lines that drive it.",
		"method": "Squared Mahalanobis distance of each period's movement vector per statement line against a trailing window, "
			"with Ledoit-Wolf shrinkage covariance on robustly scaled data; reported as a percentile of its own history.",
		"data_lineage": "GL Entry (submitted, not cancelled, excluding opening and period-closing entries), Statement Line Map.",
		"limitations": "Needs at least the minimum history. Seasonal events can look unusual the first year.",
		"control_refs": "Internal audit continuous monitoring; NCA ECC logging and monitoring evidence.",
	},
	{
		"signal_code": "FIN_HEALTH", "title": "Financial Health Lab", "engine": "engines.ratios, engines.scores",
		"schedule": "Monthly", "stale_after_days": 40,
		"description": "Thirty-plus ratios, Altman Z'', Piotroski F-score, Beneish M-score and DuPont on the company's own statements.",
		"method": "Statements built from mapped GL balances; ratios and published academic score formulas.",
		"data_lineage": "GL Entry, Account tree, Statement Line Map, Fiscal Year.",
		"limitations": "Quality depends on the account mapping. Operating cash flow is estimated with the indirect method.",
		"control_refs": "Going-concern assessment support; fraud-risk indicators for internal audit.",
	},
	{
		"signal_code": "CASH_LAB", "title": "Cash Lab Forecast", "engine": "engines.cash_sim",
		"schedule": "Weekly", "stale_after_days": 8,
		"description": "Thirteen-week probabilistic cash forecast with buffer-breach probability and collection priority.",
		"method": "Monte Carlo placement of open receivables and payables using each party's historical payment delays.",
		"data_lineage": "Sales Invoice, Purchase Invoice, Payment Ledger Entry, bank and cash account balances, Recurring Cash Item.",
		"limitations": "Does not include sales not yet invoiced unless entered as recurring items.",
		"control_refs": "Liquidity risk management.",
	},
	{
		"signal_code": "TREASURY_RISK", "title": "Treasury Portfolio Risk", "engine": "engines.portfolio_metrics, engines.fifo",
		"schedule": "Daily", "stale_after_days": 3,
		"description": "Valuation, time-weighted return, volatility, VaR / CVaR, drawdown, beta, limits and maturity ladder.",
		"method": "FIFO lot replay of submitted treasury transactions; historical simulation for VaR.",
		"data_lineage": "Treasury Transaction, Signal Price, Signal Instrument.",
		"limitations": "VaR relies on the price history loaded; placements are valued at principal plus accrued profit.",
		"control_refs": "Investment policy limits; market risk reporting.",
	},
	{
		"signal_code": "SUPPLIER_QR", "title": "Supplier e-Invoice QR Check", "engine": "engines.zatca_qr",
		"schedule": "On demand", "stale_after_days": 0,
		"description": "Checks the QR text of supplier tax invoices against the purchase invoice and supplier VAT number.",
		"method": "TLV decoding of tags 1-5 and comparison within a tolerance.",
		"data_lineage": "Purchase Invoice, Supplier tax ID.",
		"limitations": "Content check only; the cryptographic signature is not verified.",
		"control_refs": "Input VAT recovery controls.",
	},
]


def ensure_definitions():
	for spec in SIGNALS:
		name = spec["signal_code"]
		if frappe.db.exists("Signal Definition", name):
			doc = frappe.get_doc("Signal Definition", name)
			changed = False
			for key in ("engine", "method", "data_lineage", "limitations"):
				if doc.get(key) != spec[key]:
					doc.set(key, spec[key])
					changed = True
			if doc.version != __version__:
				doc.version = __version__
				changed = True
			if changed:
				doc.flags.ignore_permissions = True
				doc.save()
			continue
		doc = frappe.get_doc({"doctype": "Signal Definition", "version": __version__, "status": "Active",
			"owner_role": "Signal Manager", **spec})
		doc.insert(ignore_permissions=True)


@contextmanager
def run_logged(signal_code: str, company: str | None = None, reference=None):
	"""Log a Signal Run whatever happens. `reference` is a (doctype, name) tuple or
	a callable returning one, evaluated after the block."""
	started, t0 = now_datetime(), time.time()
	status, message = "Success", ""
	try:
		yield
	except Exception as exc:
		status, message = "Failed", str(exc)[:500]
		raise
	finally:
		ref = reference() if callable(reference) else reference
		try:
			run = frappe.get_doc({
				"doctype": "Signal Run", "signal": signal_code, "company": company, "status": status,
				"started": started, "duration": round(time.time() - t0, 2), "message": message,
				"reference_doctype": ref[0] if ref else None, "reference_name": ref[1] if ref else None,
			})
			run.flags.ignore_links = True  # the referenced run may still be in the middle of its first save
			run.insert(ignore_permissions=True)
			if frappe.db.exists("Signal Definition", signal_code):
				frappe.db.set_value("Signal Definition", signal_code,
					{"last_run": started, "last_status": status}, update_modified=False)
		except Exception:
			frappe.log_error(title=f"Neotec Signal: could not log run for {signal_code}")


def sweep():
	"""Mark definitions Stale when they have not run successfully within their window."""
	for d in frappe.get_all("Signal Definition", filters={"status": ["in", ["Active", "Stale"]]},
			fields=["name", "status", "last_run", "last_status", "stale_after_days"]):
		if not d.stale_after_days:
			continue
		limit = add_days(now_datetime(), -int(d.stale_after_days))
		stale = (not d.last_run) or d.last_run < limit or d.last_status == "Failed"
		new = "Stale" if stale else "Active"
		if new != d.status:
			frappe.db.set_value("Signal Definition", d.name, "status", new, update_modified=False)
