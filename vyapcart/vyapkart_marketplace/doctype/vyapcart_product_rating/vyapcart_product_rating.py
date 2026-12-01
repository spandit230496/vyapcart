# Copyright (c) 2026, VyapKart
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class VyapcartProductRating(Document):
    def validate(self):
        # A customer can rate a given product only once.
        existing = frappe.db.get_value(
            "Vyapcart Product Rating",
            {"customer": self.customer, "product": self.product, "name": ("!=", self.name)},
            "name",
        )
        if existing:
            frappe.throw(f"You have already rated this product.")

    def on_update(self):
        # Refresh the product's aggregate rating fields.
        _recompute_product_rating(self.product)


def _recompute_product_rating(product):
    """Recompute the aggregate rating + count on the product from all ratings."""
    rows = frappe.db.get_all(
        "Vyapcart Product Rating",
        filters={"product": product},
        fields=["rating"],
    )
    if not rows:
        return
    total = sum(int(r["rating"]) for r in rows)
    count = len(rows)
    avg = round(total / count, 1)
    frappe.db.set_value("Vyapcart Product", product, "avg_rating", avg)
    frappe.db.set_value("Vyapcart Product", product, "rating_count", count)
