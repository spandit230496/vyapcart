import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartPayoutRequest(Document):
    def validate(self):
        self._validate_vendor_request()

    def _validate_vendor_request(self):
        """Vendors can only create requests for themselves."""
        user = frappe.session.user
        if user == "Administrator" or "Marketplace Admin" in frappe.get_roles() or "System Manager" in frappe.get_roles():
            return
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        if not vendor or vendor != self.vendor:
            frappe.throw(_("You can only request a payout for your own account."), frappe.PermissionError)
        if self.amount and self.amount <= 0:
            frappe.throw(_("Payout amount must be positive."))

    def approve(self):
        """Admin approves the payout request (server-side)."""
        self._require_admin()
        self.status = "Approved"
        self.approved_by = frappe.session.user
        self.save()
        return {"status": self.status}

    def reject(self, reason=None):
        """Admin rejects the payout request."""
        self._require_admin()
        if not reason:
            frappe.throw(_("A rejection reason is required."))
        self.status = "Rejected"
        self.rejection_reason = reason
        self.save()
        return {"status": self.status}

    def _require_admin(self):
        user = frappe.session.user
        if user != "Administrator" and "Marketplace Admin" not in frappe.get_roles() and "System Manager" not in frappe.get_roles():
            frappe.throw(_("Only an administrator can review payout requests."), frappe.PermissionError)


def get_permission_query_conditions(user):
    """Vendors see only their own payout requests; admins see all."""
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return ""
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    if not vendor:
        return "1=0"
    return f"`tabVyapcart Payout Request`.vendor = {frappe.db.escape(vendor)}"


def has_permission(doc, ptype="read", user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return True
    if doc.get("vendor"):
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        return vendor == doc.get("vendor")
    return False
