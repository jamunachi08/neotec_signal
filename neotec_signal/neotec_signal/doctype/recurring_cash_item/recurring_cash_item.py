# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class RecurringCashItem(Document):
	def validate(self):
		if (self.amount or 0) <= 0:
			frappe.throw(_("Amount must be positive; use Direction for inflow or outflow."))
		if self.end_date and getdate(self.end_date) < getdate(self.next_date):
			frappe.throw(_("End date cannot be before the next date."))
