import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartVendorEarning(Document):
    def validate(self):
        self._prevent_unauthorized_edit()

    def _prevent_unauthorized_edit(self):
        """Vendors can only read their own ledger; edits are server-side only."""
        user = frappe.session.user
        if user == "Administrator" or "Marketplace Admin" in frappe.get_roles() or "System Manager" in frappe.get_roles():
            return
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        if not vendor or vendor != self.vendor:
            frappe.throw(_("You are not allowed to modify this earning entry."), frappe.PermissionError)
        if self.get("_doc_before_save"):
            frappe.throw(_("Earning entries are immutable."), frappe.PermissionError)

    def on_submit(self):
        pass


def post_sale_earning(vendor_order):
    """Create a Sale earning entry for a completed vendor order.

    Called from Vyapcart Vendor Order._post_earnings on completion.
    Idempotent: skips if an entry for this vendor order already exists.
    """
    if not vendor_order or not vendor_order.get("vendor"):
        return
    existing = frappe.db.get_value(
        "Vyapcart Vendor Earning",
        {"vendor_order": vendor_order.name, "type": "Sale"},
        "name",
    )
    if existing:
        return
    entry = frappe.new_doc("Vyapcart Vendor Earning")
    entry.vendor = vendor_order.vendor
    entry.vendor_order = vendor_order.name
    entry.type = "Sale"
    entry.posting_date = frappe.utils.today()
    entry.gross_amount = vendor_order.subtotal or 0
    entry.commission_amount = vendor_order.commission_amount or 0
    entry.net_amount = vendor_order.net_amount or 0
    entry.status = "Posted"
    entry.remarks = f"Sale from {vendor_order.name}"
    entry.flags.ignore_permissions = True
    entry.save()
    return entry.name


def get_permission_query_conditions(user):
    """Vendors see only their own earnings; admins see all."""
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return ""
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    if not vendor:
        return "1=0"
    return f"`tabVyapcart Vendor Earning`.vendor = {frappe.db.escape(vendor)}"


def has_permission(doc, ptype="read", user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return True
    if doc.get("vendor"):
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        return vendor == doc.get("vendor")
    return False
