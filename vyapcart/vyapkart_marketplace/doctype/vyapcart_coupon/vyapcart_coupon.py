# Copyright (c) 2026, VyapKart
# License: MIT. See LICENSE
"""Vyapcart Coupon — a promotion code valid within a time window.

Discount logic lives in the controller so both the API (validate/apply) and the
Desk share one source of truth. `compute_discount` returns the discount amount
for a given order total, honouring the minimum order value and the maximum
discount cap.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class VyapcartCoupon(Document):
    def validate(self):
        self.coupon_code = (self.coupon_code or "").strip().upper()
        if not self.coupon_code:
            frappe.throw(_("Coupon code is required."))
        if self.valid_from and self.valid_upto and self.valid_from > self.valid_upto:
            frappe.throw(_("Valid From must be before Valid Upto."))
        if self.discount_value is None or self.discount_value <= 0:
            frappe.throw(_("Discount value must be greater than zero."))

    def is_active(self):
        """True when the coupon is Active and within its validity window."""
        if self.status != "Active":
            return False
        now = now_datetime()
        if self.valid_from and self.valid_from > now:
            return False
        if self.valid_upto and self.valid_upto < now:
            return False
        return True

    def compute_discount(self, order_total):
        """Return the discount amount for an order total (0 if not applicable)."""
        order_total = float(order_total or 0)
        if not self.is_active():
            return 0.0
        if self.min_order_value and order_total < float(self.min_order_value):
            return 0.0
        if self.used_count is not None and self.usage_limit and self.used_count >= self.usage_limit:
            return 0.0
        if self.discount_type == "Percentage":
            amount = round(order_total * float(self.discount_value) / 100.0, 2)
        else:
            amount = float(self.discount_value)
        if self.max_discount_amount and amount > float(self.max_discount_amount):
            amount = float(self.max_discount_amount)
        return round(min(amount, order_total), 2)


def get_coupon(code):
    """Fetch a coupon by code (case-insensitive), or None."""
    if not code:
        return None
    name = frappe.db.get_value("Vyapcart Coupon", {"coupon_code": code.strip().upper()}, "name")
    if not name:
        return None
    return frappe.get_doc("Vyapcart Coupon", name)
