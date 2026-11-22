from . import __version__ as app_version  # noqa: F401

app_name = "neotec_signal"
app_title = "Neotec Signal"
app_publisher = "Neotec AI"
app_description = "Quant intelligence for your own books: Ledger Pulse, Financial Health Lab, Cash Lab and Treasury Portfolio"
app_email = "support@neotec.ai"
app_license = "Proprietary"
required_apps = ["frappe/erpnext"]

app_include_css = ["/assets/neotec_signal/css/signal.css"]

doctype_js = {
	"Purchase Invoice": "public/js/purchase_invoice.js",
	"Treasury Portfolio": "public/js/treasury_portfolio.js",
	"Signal Instrument": "public/js/signal_instrument.js",
	"Statement Line Map": "public/js/statement_line_map.js",
	"Financial Health Run": "public/js/run_forms.js",
	"Cash Forecast Run": "public/js/run_forms.js",
	"Liquidity Plan": "public/js/run_forms.js",
}

after_install = "neotec_signal.install.after_install"
after_migrate = "neotec_signal.install.after_migrate"

doc_events = {
	"Purchase Invoice": {
		"validate": "neotec_signal.services.qr_verify.on_validate",
		"before_submit": "neotec_signal.services.qr_verify.before_submit",
	},
	"Signal Price": {
		"after_insert": "neotec_signal.services.portfolio.on_price_change",
		"on_update": "neotec_signal.services.portfolio.on_price_change",
	},
}

scheduler_events = {
	"daily_long": [
		"neotec_signal.tasks.daily",
	],
	"weekly_long": [
		"neotec_signal.tasks.weekly",
	],
	"monthly_long": [
		"neotec_signal.tasks.monthly",
	],
}

# Roles used by the app, created idempotently in install.py
signal_roles = ["Signal Manager", "Signal User"]
