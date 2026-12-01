import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartCustomerAddress(Document):
    def validate(self):
        # A customer can have only one default address.
        if self.is_default:
            frappe.db.set_value(
                "Vyapcart Customer Address",
                {"customer": self.customer, "is_default": 1, "name": ["!=", self.name]},
                "is_default",
                0,
            )


def get_permission_query_conditions(user):
    """Store Customers see only their own addresses."""
    if not user:
        return "1=1"
    if user in ("Administrator", "System Manager"):
        return ""
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    if not cust:
        return "1=0"
    return f"`tabVyapcart Customer Address`.`customer` = {frappe.db.escape(cust)}"


def has_permission(doc, ptype="read", user=None):
    if not user:
        user = frappe.session.user
    if user in ("Administrator", "System Manager"):
        return True
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    return bool(cust) and doc.customer == cust
