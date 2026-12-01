import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartPayout(Document):
    def validate(self):
        self._require_admin()
        if self.amount and self.amount <= 0:
            frappe.throw(_("Payout amount must be positive."))

    def _require_admin(self):
        user = frappe.session.user
        if user != "Administrator" and "Marketplace Admin" not in frappe.get_roles() and "System Manager" not in frappe.get_roles():
            frappe.throw(_("Only an administrator can manage payouts."), frappe.PermissionError)

    def complete(self):
        """Mark the payout completed; create the ERPNext Payment Entry."""
        self._require_admin()
        payment_entry = self._create_payment_entry()
        self.erpnext_payment_entry = payment_entry
        self.status = "Completed"
        self.settlement_date = frappe.utils.today()
        self.save()
        # Mark linked payout requests as Paid
        for ref in self.payout_requests:
            if ref.payout_request:
                req = frappe.get_doc("Vyapcart Payout Request", ref.payout_request)
                req.status = "Paid"
                req.payout = self.name
                req.save()
        return {"status": self.status, "erpnext_payment_entry": self.erpnext_payment_entry}

    def _create_payment_entry(self):
        """Create an ERPNext Payment Entry paying the vendor's company."""
        company = self._get_company()
        if not company:
            frappe.throw(_("No company found to create a payment entry for this payout."))
        prev_user = frappe.session.user
        try:
            frappe.set_user("Administrator")
            pe = frappe.new_doc("Payment Entry")
            pe.payment_type = "Pay"
            pe.company = company
            pe.posting_date = frappe.utils.today()
            pe.paid_from = self._get_paid_from(company)
            pe.paid_to = self._get_paid_to(company)
            pe.paid_amount = self.amount
            pe.received_amount = self.amount
            pe.party_type = "Supplier"
            supplier = self._get_supplier()
            if supplier:
                pe.party = supplier
            pe.reference_doctype = "Vyapcart Payout"
            pe.reference_name = self.name
            pe.flags.ignore_permissions = True
            pe.save()
            return pe.name
        finally:
            frappe.set_user(prev_user)

    def _get_supplier(self):
        if self.vendor:
            vendor = frappe.get_doc("Vyapcart Vendor", self.vendor)
            if getattr(vendor, "erpnext_supplier", None):
                return vendor.erpnext_supplier
            if vendor.application:
                app_supplier = frappe.db.get_value("Vyapcart Vendor Application", vendor.application, "erpnext_supplier")
                if app_supplier:
                    return app_supplier
        return None

    def _get_company(self):
        if self.vendor:
            vendor = frappe.get_doc("Vyapcart Vendor", self.vendor)
            if getattr(vendor, "company", None):
                return vendor.company
            if vendor.application:
                app_company = frappe.db.get_value("Vyapcart Vendor Application", vendor.application, "company")
                if app_company:
                    return app_company
        companies = frappe.get_all("Company", pluck="name", limit=1)
        return companies[0] if companies else None

    def _get_paid_from(self, company):
        acc = frappe.db.get_value("Company", company, "default_cash_account")
        if acc and frappe.db.exists("Account", acc):
            return acc
        accounts = frappe.get_all("Account", filters={"company": company, "account_type": "Cash"}, pluck="name", limit=1)
        return accounts[0] if accounts else None

    def _get_paid_to(self, company):
        acc = frappe.db.get_value("Company", company, "default_payable_account")
        if acc and frappe.db.exists("Account", acc):
            return acc
        accounts = frappe.get_all("Account", filters={"company": company, "account_type": "Payable"}, pluck="name", limit=1)
        return accounts[0] if accounts else None


def get_permission_query_conditions(user):
    """Vendors see only their own payouts; admins see all."""
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return ""
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    if not vendor:
        return "1=0"
    return f"`tabVyapcart Payout`.vendor = {frappe.db.escape(vendor)}"


def has_permission(doc, ptype="read", user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return True
    if doc.get("vendor"):
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        return vendor == doc.get("vendor")
    return False
