# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

FIXED = ("Sukuk", "Murabaha Deposit", "Time Deposit")


class SignalInstrument(Document):
	def validate(self):
		self.instrument_code = (self.instrument_code or "").strip()
		if self.instrument_type in FIXED and self.start_date and self.maturity_date:
			if getdate(self.maturity_date) <= getdate(self.start_date):
				frappe.throw(_("Maturity date must be after the start date."))
		if self.benchmark and self.benchmark == self.name:
			frappe.throw(_("An instrument cannot be its own benchmark."))

	@frappe.whitelist()
	def run_sharia_screen(self):
		from neotec_signal.services.portfolio import screen_instrument
		return screen_instrument(self.name)
