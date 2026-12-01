# Copyright (c) 2026, VyapKart
# License: MIT. See LICENSE

import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartReturnRequest(Document):
    def validate(self):
        if self.get("__islocal"):
            self.status = self.status or "Pending"
            # Compute refund amount from items.
            total = 0.0
            for item in self.get("items", []):
                total += (item.rate or 0) * (item.qty or 0)
            self.refund_amount = total
        # Customer name snapshot.
        if not self.customer_name and self.customer:
            self.customer_name = frappe.db.get_value(
                "Vyapcart Store Customer", self.customer, "customer_name"
            )
