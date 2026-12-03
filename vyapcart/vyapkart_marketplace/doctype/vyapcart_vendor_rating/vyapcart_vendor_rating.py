# Copyright (c) 2026, VyapKart and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class VyapcartVendorRating(Document):
    def after_insert(self):
        self._refresh_vendor_rating()

    def on_update(self):
        self._refresh_vendor_rating()

    def on_trash(self):
        self._refresh_vendor_rating()

    def _refresh_vendor_rating(self):
        """Recompute the vendor's average rating + count."""
        if not self.vendor:
            return
        rows = frappe.db.get_all(
            "Vyapcart Vendor Rating",
            filters={"vendor": self.vendor},
            fields=["rating"],
        )
        total = sum(int(r["rating"]) for r in rows)
        count = len(rows)
        avg = round(total / count, 1) if count else 0.0
        frappe.db.set_value(
            "Vyapcart Vendor",
            self.vendor,
            {"rating_avg": avg, "rating_count": count},
        )
