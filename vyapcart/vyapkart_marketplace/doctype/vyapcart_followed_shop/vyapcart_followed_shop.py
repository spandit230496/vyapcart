# Copyright (c) 2026, VyapKart
# License: MIT. See LICENSE

import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartFollowedShop(Document):
    def validate(self):
        if self.get("__islocal"):
            # Snapshot the vendor's display name.
            if not self.vendor_name and self.vendor:
                self.vendor_name = frappe.db.get_value(
                    "Vyapcart Vendor", self.vendor, "vendor_name"
                ) or self.vendor
            # Prevent duplicate follows (customer + vendor).
            dup = frappe.db.exists(
                "Vyapcart Followed Shop",
                {"customer": self.customer, "vendor": self.vendor, "name": ("!=", self.name)},
            )
            if dup:
                frappe.throw(_("You already follow this shop."))
