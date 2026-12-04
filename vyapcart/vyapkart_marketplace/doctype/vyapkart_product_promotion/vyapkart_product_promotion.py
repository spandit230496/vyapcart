# Copyright (c) 2026, VyapKart
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class VyapkartProductPromotion(Document):
    def validate(self):
        if not self.vendor:
            self.vendor = frappe.db.get_value("Vyapcart Product", self.product, "vendor")

    def on_update(self):
        # Sync the promoted flag + priority onto the product so the storefront
        # search can surface promoted products first without extra joins.
        _sync_product_promotion(self.product)

    def on_trash(self):
        _sync_product_promotion(self.product)


def _sync_product_promotion(product):
    """Recompute the product's promoted flag/priority from its active promotions."""
    if not product:
        return
    active = frappe.get_all(
        "Vyapkart Product Promotion",
        filters={"product": product, "is_active": 1},
        fields=["bid_amount", "creation"],
        order_by="bid_amount desc",
        limit=1,
    )
    if active:
        frappe.db.set_value(
            "Vyapcart Product",
            product,
            {"promoted": 1, "promotion_priority": active[0].get("bid_amount") or 0},
        )
    else:
        frappe.db.set_value(
            "Vyapcart Product",
            product,
            {"promoted": 0, "promotion_priority": 0},
        )
