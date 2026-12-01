# Copyright (c) 2026, VyapKart
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class VyapcartCustomerBankDetail(Document):
    def validate(self):
        # Only one default bank detail per customer.
        if self.is_default:
            frappe.db.sql(
                "UPDATE `tabVyapcart Customer Bank Detail` SET is_default=0 "
                "WHERE customer=%s AND name!=%s",
                (self.customer, self.name or ""),
            )
