import frappe
from frappe.model.document import Document


class VyapcartVendor(Document):
    def validate(self):
        self._validate_email()

    def _validate_email(self):
        if self.email and "@" not in self.email:
            frappe.throw(f"Invalid email: {self.email}")

    def has_permission(self, permtype, user=None):
        """Vendors can only access their own Vendor record. Admins and System Manager pass."""
        if not user:
            user = frappe.session.user
        if user == "Administrator":
            return True
        roles = frappe.get_roles(user)
        if "Marketplace Admin" in roles or "System Manager" in roles:
            return True
        if "Vendor" in roles:
            # A vendor may only read/write their own record (matched by linked user)
            return self.user == user
        return False


def get_permission_query_conditions(user=None):
    """Vendors see only their own Vendor record in lists. Admins see all."""
    if not user:
        user = frappe.session.user
    if user == "Administrator":
        return ""
    roles = frappe.get_roles(user)
    if "Marketplace Admin" in roles or "System Manager" in roles:
        return ""
    if "Vendor" in roles:
        return f"`tabVyapcart Vendor`.`user` = {frappe.db.escape(user)}"
    return "1=0"
