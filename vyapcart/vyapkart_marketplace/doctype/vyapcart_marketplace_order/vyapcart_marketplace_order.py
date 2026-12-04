import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartMarketplaceOrder(Document):
    def autoname(self):
        """Pure numeric order number (Amazon-style, no 'MO-' prefix).

        Generates an incrementing integer in the form `406-9990167-<n>`.
        Uses a persistent counter in the Series table so it never repeats and
        is safe across concurrent requests.
        """
        # If a name was already set (e.g. via set_value on create), keep it.
        if self.get("__newname"):
            self.name = self.get("__newname")
            return
        prefix = "ORDN-"
        row = frappe.db.sql(
            "SELECT `current` FROM `tabSeries` WHERE name=%s FOR UPDATE", prefix, as_dict=True
        )
        counter = (int(row[0]["current"]) if row else 0) + 1
        if row:
            frappe.db.sql("UPDATE `tabSeries` SET `current`=%s WHERE name=%s", (counter, prefix))
        else:
            frappe.db.sql("INSERT INTO `tabSeries` (name, `current`) VALUES (%s, %s)", (prefix, counter))
        self.name = f"406-9990167-{counter + 9990000}"
        self.flags.name_set = True

    def validate(self):
        self._calculate_totals()

    def on_update(self):
        # Post ERPNext Sales Invoice on first save (order placed).
        if not self.get("accounting_posted"):
            try:
                from vyapcart.accounting import post_order_accounting
                post_order_accounting(self)
            except Exception:
                pass
        # Post ERPNext Payment Entry when the order is marked Paid.
        if self.get("payment_status") == "Paid" and not self.get("erpnext_payment_entry"):
            try:
                from vyapcart.accounting import post_payment_accounting
                post_payment_accounting(self)
            except Exception:
                pass

    def _calculate_totals(self):
        """Compute subtotal and grand_total from items."""
        subtotal = 0.0
        for item in self.items:
            item.amount = (item.rate or 0) * (item.qty or 0)
            subtotal += item.amount
        self.subtotal = subtotal
        # HTTP query params arrive as strings (Frappe), so coerce numerics
        # before arithmetic — `float + str` raises TypeError → HTTP 500.
        def _num(v):
            try:
                return float(v or 0)
            except (TypeError, ValueError):
                return 0.0
        self.grand_total = (
            _num(self.subtotal)
            + _num(self.shipping_charge)
            - _num(self.discount)
            - _num(self.coupon_discount)
            - _num(self.referral_redeemed)
        )

    def on_update_after_submit(self):
        self._update_parent_status()

    def _update_parent_status(self):
        """Derive parent status from vendor orders."""
        vendor_orders = frappe.get_all(
            "Vyapcart Vendor Order",
            filters={"parent_order": self.name},
            pluck="status",
        )
        if not vendor_orders:
            return
        if all(s in ("Completed", "Rejected", "Cancelled") for s in vendor_orders):
            self.status = "Completed"
        elif any(s in ("Pending", "Accepted", "Processing", "Packed", "Shipped", "Delivered") for s in vendor_orders):
            self.status = "Partially Fulfilled"
        elif all(s == "Completed" for s in vendor_orders):
            self.status = "Completed"


def get_permission_query_conditions(user):
    """Store customers see only their own orders; admins see all."""
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return ""
    customer = frappe.db.get_value("Vyapcart Store Customer", {"user": user})
    if not customer:
        return "1=0"
    return f"`tabVyapcart Marketplace Order`.customer = {frappe.db.escape(customer)}"


def has_permission(doc, ptype="read", user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return True
    if doc.get("customer"):
        customer = frappe.db.get_value("Vyapcart Store Customer", {"user": user})
        return customer == doc.get("customer")
    return False
