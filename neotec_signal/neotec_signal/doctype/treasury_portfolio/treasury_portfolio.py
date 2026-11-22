# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class TreasuryPortfolio(Document):
	def validate(self):
		for f in ("investment_account", "bank_account", "income_account", "gain_loss_account", "fees_account"):
			acc = self.get(f)
			if acc and frappe.db.get_value("Account", acc, "company") != self.company:
				frappe.throw(_("{0} does not belong to company {1}.").format(acc, self.company))

	@frappe.whitelist()
	def take_snapshot(self, as_of=None):
		from neotec_signal.services.portfolio import snapshot
		return snapshot(self.name, as_of)
