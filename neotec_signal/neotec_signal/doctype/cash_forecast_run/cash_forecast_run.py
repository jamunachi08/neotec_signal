# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class CashForecastRun(Document):
	def validate(self):
		if self.status == "Completed" and not self.flags.rerun:
			return
		from neotec_signal.services import cash
		try:
			cash.run(self)
		except Exception as exc:
			self.status = "Failed"
			self.error = str(exc)[:1000]
			frappe.log_error(title="Neotec Signal: Cash Forecast Run failed")

	@frappe.whitelist()
	def rerun(self):
		self.flags.rerun = True
		self.save()
		return self.status
