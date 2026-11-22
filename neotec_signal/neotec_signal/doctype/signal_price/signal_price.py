# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class SignalPrice(Document):
	def validate(self):
		if (self.close or 0) <= 0:
			frappe.throw(_("Close price must be positive."))
