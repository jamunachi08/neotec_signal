"""Idempotent setup: roles, custom fields, settings defaults, signal registry and
an automatic statement map for the default company."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

ROLES = ["Signal Manager", "Signal User"]

CUSTOM_FIELDS = {
	"Purchase Invoice": [
		{"fieldname": "signal_qr_section", "fieldtype": "Section Break", "label": "Supplier e-Invoice QR",
			"insert_after": "bill_date", "collapsible": 1},
		{"fieldname": "signal_supplier_qr", "fieldtype": "Small Text", "label": "Supplier QR Text",
			"insert_after": "signal_qr_section", "no_copy": 1,
			"description": "Paste or scan the text encoded in the supplier invoice QR code."},
		{"fieldname": "signal_qr_status", "fieldtype": "Select", "label": "QR Check",
			"options": "\nNot checked\nVerified\nMismatch\nInvalid", "insert_after": "signal_supplier_qr",
			"read_only": 1, "no_copy": 1, "in_standard_filter": 1},
		{"fieldname": "signal_qr_detail", "fieldtype": "Small Text", "label": "QR Check Detail",
			"insert_after": "signal_qr_status", "read_only": 1, "no_copy": 1},
	],
}


def after_install():
	_setup()


def after_migrate():
	_setup()


def _setup():
	_roles()
	create_custom_fields(CUSTOM_FIELDS, update=True)
	_settings_defaults()
	from neotec_signal.services import registry
	registry.ensure_definitions()
	_auto_map_default_company()
	frappe.db.commit()


def _roles():
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)


def _settings_defaults():
	settings = frappe.get_single("Signal Settings")
	defaults = {"pulse_granularity": "Daily", "pulse_window": 120, "pulse_min_obs": 30, "pulse_warn": 85,
		"pulse_alert": 95, "cash_weeks": 13, "cash_simulations": 2000, "delay_lookback_days": 365,
		"risk_free_rate": 5, "var_confidence": 95, "var_horizon_days": 1, "ai_timeout": 30,
		"narrative_language": "both", "qr_check_on_save": 1, "currency_label": "SAR",
		"wacc_rate": 10, "mcp_max_chars": 40000}
	changed = False
	for key, value in defaults.items():
		if not settings.get(key):
			settings.set(key, value)
			changed = True
	if not settings.default_company:
		company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
		if company:
			settings.default_company = company
			changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()


def _auto_map_default_company():
	company = frappe.db.get_single_value("Signal Settings", "default_company")
	if company and not frappe.db.exists("Statement Line Map", company):
		from neotec_signal.services.statements import auto_map
		try:
			auto_map(company)
		except Exception:
			frappe.log_error(title="Neotec Signal: automatic statement mapping failed")
