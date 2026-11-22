# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class StatementLineMap(Document):
	def validate(self):
		seen = set()
		for row in self.items:
			if row.account in seen:
				frappe.throw(_("Account {0} is mapped twice.").format(row.account))
			seen.add(row.account)
			company = frappe.db.get_value("Account", row.account, "company")
			if company != self.company:
				frappe.throw(_("Account {0} does not belong to {1}.").format(row.account, self.company))
			if not row.root_type:
				row.root_type = frappe.db.get_value("Account", row.account, "root_type")
		self.unmapped_count = sum(1 for r in self.items if r.line_code == "ignore")

	@frappe.whitelist()
	def refresh_auto_map(self):
		from neotec_signal.services.statements import auto_map
		return auto_map(self.company)
