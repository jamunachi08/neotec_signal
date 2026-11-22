# Copyright (c) 2026, Neotec AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

TRADE_TYPES = ("Buy", "Sell")
INCOME_TYPES = ("Dividend", "Profit", "Coupon", "Fee")


class TreasuryTransaction(Document):
	def validate(self):
		if self.transaction_type in TRADE_TYPES:
			if flt(self.qty) <= 0 or flt(self.price) <= 0:
				frappe.throw(_("{0} needs a positive quantity and price.").format(_(self.transaction_type)))
		if self.transaction_type in INCOME_TYPES and flt(self.amount) <= 0 and flt(self.fees) <= 0:
			frappe.throw(_("Enter the amount received or paid."))
		if flt(self.fees) < 0:
			frappe.throw(_("Fees cannot be negative."))
		pf_company = frappe.db.get_value("Treasury Portfolio", self.portfolio, "company")
		self.company = pf_company
		if self.transaction_type in ("Buy", "Sell", "Maturity"):
			self.gross_value = flt(self.qty) * (flt(self.price) or (1.0 if self.transaction_type == "Maturity" else 0))
		else:
			self.gross_value = flt(self.amount)

	def before_submit(self):
		from neotec_signal.services import portfolio
		portfolio.validate_submit(self)

	def on_submit(self):
		from neotec_signal.services import portfolio
		je = portfolio.draft_journal_entry(self)
		if je:
			self.db_set("journal_entry", je)

	def before_cancel(self):
		from neotec_signal.services import portfolio
		portfolio.validate_cancel(self)
		if self.journal_entry and frappe.db.get_value("Journal Entry", self.journal_entry, "docstatus") == 1:
			frappe.throw(_("Cancel the linked Journal Entry {0} first.").format(self.journal_entry))

	def on_cancel(self):
		if self.journal_entry and frappe.db.get_value("Journal Entry", self.journal_entry, "docstatus") == 0:
			frappe.delete_doc("Journal Entry", self.journal_entry, ignore_permissions=True)
			self.db_set("journal_entry", None)
