"""Scheduled jobs (registered in hooks.scheduler_events)."""

import frappe


def _safe(fn, title):
	try:
		fn()
	except Exception:
		frappe.log_error(title=f"Neotec Signal: {title}")


def daily():
	from neotec_signal.services import portfolio, pulse, registry
	_safe(pulse.run_all, "daily Ledger Pulse")
	_safe(portfolio.snapshot_all, "daily portfolio snapshots")
	_safe(registry.sweep, "registry sweep")


def weekly():
	from neotec_signal.services import cash
	_safe(cash.run_all, "weekly cash forecast")


def monthly():
	for company in frappe.get_all("Statement Line Map", pluck="company"):
		def _run(company=company):
			frappe.get_doc({"doctype": "Financial Health Run", "company": company, "period_type": "Fiscal Year",
				"periods": 3, "to_date": frappe.utils.today()}).insert(ignore_permissions=True)
		_safe(_run, f"monthly health run for {company}")
