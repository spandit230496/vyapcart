import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class VyapcartProduct(Document):
    def validate(self):
        self._validate_product_data()

    def _validate_product_data(self):
        """Architecture 5: category required, images >= 1, mrp >= price,
        price > 0, stock >= 0."""
        if not self.category:
            frappe.throw(_("Category is required."))

        if not self.images or not any(img.image for img in self.images):
            frappe.throw(_("At least one product image is required."))

        if self.mrp is None or self.mrp <= 0:
            frappe.throw(_("MRP must be greater than zero."))

        if self.price is None or self.price <= 0:
            frappe.throw(_("Selling price must be greater than zero."))

        if self.price > self.mrp:
            frappe.throw(_("Selling price cannot be greater than MRP."))

        if self.stock_qty is None or self.stock_qty < 0:
            frappe.throw(_("Stock quantity cannot be negative."))

        # Ensure at least one primary image (or mark first as primary)
        primary = [img for img in self.images if img.is_primary]
        if not primary and self.images:
            self.images[0].is_primary = 1

    def on_update(self):
        # When a vendor submits for approval (status -> Pending Approval), notify admins.
        old_status = (self._doc_before_save or {}).get("status") if self._doc_before_save else None
        if self.status == "Pending Approval" and old_status != "Pending Approval":
            self._notify_admins()

    def approve(self, comment=None):
        """Admin action: Approve the product. Creates/links ERPNext Item."""
        self._check_admin()
        self.status = "Approved"
        self.approval_comment = comment
        self.approved_by = frappe.session.user
        self.approved_on = now_datetime()
        # Create/link ERPNext Item (listing and Item remain separate records)
        self._ensure_erpnext_item()
        self.save()
        self._notify_vendor("approved")
        return {"status": self.status, "erpnext_item": self.erpnext_item}

    def reject(self, comment=None):
        """Admin action: Reject the product."""
        self._check_admin()
        if not comment:
            frappe.throw(_("A rejection reason is required."))
        self.status = "Rejected"
        self.approval_comment = comment
        self.approved_by = frappe.session.user
        self.approved_on = now_datetime()
        self.save()
        self._notify_vendor("rejected")
        return {"status": self.status}

    def _check_admin(self):
        if not (
            frappe.session.user == "Administrator"
            or "Marketplace Admin" in frappe.get_roles()
            or "System Manager" in frappe.get_roles()
        ):
            frappe.throw(_("Only Marketplace Admins can approve or reject products."), frappe.PermissionError)

    def _ensure_erpnext_item(self):
        """Create an ERPNext Item linked to this listing (kept separate)."""
        if self.erpnext_item and frappe.db.exists("Item", self.erpnext_item):
            return

        item_group = self._resolve_item_group()
        uom = self._resolve_uom()
        primary_img = next((img.image for img in self.images if img.is_primary), None)
        if not primary_img and self.images:
            primary_img = self.images[0].image

        item = frappe.new_doc("Item")
        item.item_code = f"VYK-{self.name}"
        item.item_name = self.product_name
        item.item_group = item_group
        item.stock_uom = uom
        item.is_sales_item = 1
        item.is_stock_item = 1
        item.standard_rate = self.price
        item.description = self.description or self.product_name
        if primary_img:
            item.image = primary_img
        item.flags.ignore_permissions = True
        item.save()

        self.erpnext_item = item.name
        self.db_set("erpnext_item", item.name)
        return item.name

    def _resolve_item_group(self):
        """Resolve the ERPNext Item Group from the product category."""
        if self.category:
            ig = frappe.db.get_value("Vyapcart Product Category", self.category, "erpnext_item_group")
            if ig and frappe.db.exists("Item Group", ig):
                return ig
        # Default to a non-group item group
        if frappe.db.exists("Item Group", "Products"):
            return "Products"
        # Fallback: first non-group item group
        non_group = frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", limit=1)
        return non_group[0] if non_group else "All Item Groups"

    def _resolve_uom(self):
        for uom in ("Nos", "Unit", "Piece"):
            if frappe.db.exists("UOM", uom):
                return uom
        uoms = frappe.get_all("UOM", pluck="name", limit=1)
        return uoms[0] if uoms else "Nos"

    def _notify_admins(self):
        """Notify Marketplace Admin role of a product awaiting approval."""
        self._notify_role("Marketplace Admin", f"Product {self.name} ({self.product_name}) is awaiting approval.")

    def _notify_vendor(self, outcome):
        vendor_user = frappe.db.get_value("Vyapcart Vendor", self.vendor, "user") if self.vendor else None
        if not vendor_user:
            return
        title = "Product Approved" if outcome == "approved" else "Product Rejected"
        self._notify_user(vendor_user, f"Product {self.name} ({self.product_name}) was {outcome}.")

    def _notify_role(self, role, message):
        users = frappe.get_all(
            "Has Role",
            filters={"role": role, "parenttype": "User"},
            pluck="parent",
            distinct=True,
        )
        for user in users:
            if user and user != "Administrator":
                self._notify_user(user, message)

    def _notify_user(self, user, message):
        try:
            from frappe.desk.doctype.notification_log.notification_log import make_notification_log

            make_notification_log(
                type="Alert",
                subject=message,
                for_user=user,
                document_type="Vyapcart Product",
                document_name=self.name,
            )
        except Exception:
            pass


def get_permission_query_conditions(user):
    """Vendors see only their own products; admins see all."""
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return ""
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    if not vendor:
        return "1=0"
    return f"`tabVyapcart Product`.vendor = {frappe.db.escape(vendor)}"


def has_permission(doc, ptype="read", user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return True
    if doc.get("vendor"):
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        return vendor == doc.get("vendor")
    return False
