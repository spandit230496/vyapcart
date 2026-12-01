import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartWishlistItem(Document):
    def validate(self):
        # One wishlist entry per customer+product (idempotent toggling).
        existing = frappe.db.get_value(
            "Vyapcart Wishlist Item",
            {"customer": self.customer, "product": self.product, "name": ["!=", self.name]},
            "name",
        )
        if existing:
            frappe.throw(
                _("Product is already in the wishlist."),
                frappe.ValidationError,
            )

    def before_save(self):
        # Snapshot display fields from the product so the list renders fast.
        if self.product:
            p = frappe.db.get_value(
                "Vyapcart Product",
                self.product,
                ["product_name", "price", "mrp"],
                as_dict=True,
            )
            if p:
                self.product_name = p.product_name
                self.price = p.price
                self.mrp = p.mrp
            # Primary image lives in the child table (not a column on the product).
            img = frappe.db.get_value(
                "Vyapcart Product Image",
                {"parent": self.product, "is_primary": 1},
                "image",
            )
            if not img:
                img = frappe.db.get_value("Vyapcart Product Image", {"parent": self.product}, "image")
            self.image = img


def get_permission_query_conditions(user):
    """Store Customers see only their own wishlist items."""
    if not user:
        return "1=1"
    if user in ("Administrator", "System Manager"):
        return ""
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    if not cust:
        return "1=0"
    return f"`tabVyapcart Wishlist Item`.`customer` = {frappe.db.escape(cust)}"


def has_permission(doc, ptype="read", user=None):
    if not user:
        user = frappe.session.user
    if user in ("Administrator", "System Manager"):
        return True
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    return bool(cust) and doc.customer == cust
