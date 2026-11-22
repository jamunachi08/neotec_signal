# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class LiquidityPlan(Document):
	def validate(self):
		if (self.target_amount or 0) <= 0:
			frappe.throw(_("Cash needed must be greater than zero."))
		if (self.horizon_days or 0) <= 0:
			frappe.throw(_("Horizon must be at least one trading day."))
		if self.status == "Completed" and not self.flags.rerun:
			return
		from neotec_signal.services import portfolio
		try:
			portfolio.plan(self)
		except Exception as exc:
			self.status = "Failed"
			self.error = str(exc)[:1000]
			frappe.log_error(title="Neotec Signal: Liquidity Plan failed")

	@frappe.whitelist()
	def rerun(self):
		self.flags.rerun = True
		self.save()
		return self.status
