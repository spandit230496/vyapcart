import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartVendorOrder(Document):
    def validate(self):
        self._compute_totals()
        self._validate_status_transition()

    def on_update(self):
        if self.flags.get("force_terminal_status"):
            return
        self._update_parent_status()

    def _update_parent_status(self):
        """Propagate status to the parent Marketplace Order."""
        if not self.parent_order:
            return
        try:
            parent = frappe.get_doc("Vyapcart Marketplace Order", self.parent_order)
            old_status = parent.status
            parent._update_parent_status()
            if parent.status != old_status:
                parent.db_set("status", parent.status)
        except Exception:
            pass

    def _compute_totals(self):
        """Compute subtotal, commission and net amount from items."""
        subtotal = 0.0
        for item in self.items:
            # HTTP params / child-table values can be strings (Frappe), so
            # coerce before arithmetic — `str * float` raises TypeError.
            try:
                rate = float(item.rate or 0)
                qty = float(item.qty or 0)
            except (TypeError, ValueError):
                rate, qty = 0.0, 0.0
            item.amount = rate * qty
            subtotal += item.amount
        self.subtotal = subtotal
        self._compute_commission(subtotal)

    def _compute_commission(self, subtotal):
        try:
            rate = float(self._get_commission_rate() or 0)
        except (TypeError, ValueError):
            rate = 0.0
        self.commission_amount = round((subtotal or 0) * rate / 100.0, 2)
        self.net_amount = round((subtotal or 0) - (self.commission_amount or 0), 2)

    def _get_commission_rate(self):
        """Commission rate: vendor override > commission rule > global default."""
        # Per-vendor commission rule
        if self.vendor:
            rule = frappe.db.get_value(
                "Vyapcart Commission Rule",
                {"vendor": self.vendor, "is_active": 1},
                "commission_rate",
            )
            if rule is not None:
                return float(rule)
        # Vendor's own commission_rate
        if self.vendor:
            vrate = frappe.db.get_value("Vyapcart Vendor", self.vendor, "commission_rate")
            if vrate is not None:
                return float(vrate)
        # Global default from the Single
        default = frappe.db.get_value(
            "Vyapcart Commission Configuration",
            "Vyapcart Commission Configuration",
            "default_commission_rate",
        )
        return float(default or 10.0)

    def _validate_status_transition(self):
        # The logistics webhook force-sets terminal states (Delivered/Cancelled)
        # regardless of the vendor order's current stage.
        if self.flags.get("force_terminal_status"):
            return
        allowed = {
            "Pending": ["Accepted", "Rejected", "Cancelled"],
            "Accepted": ["Processing", "Rejected"],
            "Processing": ["Packed", "Rejected"],
            "Packed": ["Shipped"],
            "Shipped": ["Delivered", "Completed"],
            "Delivered": ["Completed"],
            "Completed": [],
            "Rejected": [],
            "Cancelled": [],
        }
        if self.get("_doc_before_save") and self._doc_before_save.get("status") != self.status:
            old = self._doc_before_save.get("status")
            if self.status not in allowed.get(old, []):
                frappe.throw(_("Invalid status transition from {0} to {1}.").format(old, self.status))

    def accept(self):
        """Vendor accepts the order; creates ERPNext Sales Order."""
        self._check_vendor()
        self.status = "Accepted"
        self.save()
        self._create_sales_order()
        return {"status": self.status, "erpnext_sales_order": self.erpnext_sales_order}

    def reject(self, reason=None):
        """Vendor rejects the order."""
        self._check_vendor()
        if not reason:
            frappe.throw(_("A rejection reason is required."))
        self.status = "Rejected"
        self.reject_reason = reason
        self.save()
        return {"status": self.status}

    def start_processing(self):
        self._check_vendor()
        self.status = "Processing"
        self.save()
        return {"status": self.status}

    def mark_packed(self):
        self._check_vendor()
        self.status = "Packed"
        self.save()
        return {"status": self.status}

    def mark_shipped(self, shipment=None):
        """Vendor ships the order; optional shipment tracking details."""
        self._check_vendor()
        if shipment:
            self.append("fulfillment", shipment)
        self.status = "Shipped"
        self.save()
        return {"status": self.status}

    def mark_delivered(self):
        """Logistics delivered the order — mark vendor order Delivered and post earnings."""
        self._check_vendor()
        self.status = "Delivered"
        self.save()
        self._post_earnings()
        # Post the commission to ERPNext as a Journal Entry.
        if not self.get("erpnext_journal_entry"):
            try:
                from vyapcart.accounting import post_commission_accounting
                post_commission_accounting(self)
            except Exception:
                pass
        return {"status": self.status}

    def complete(self):
        """Vendor completes the order; posts commission to earnings ledger (Module 6 wiring)."""
        self._check_vendor()
        self.status = "Completed"
        self.save()
        self._post_earnings()
        # Post the commission to ERPNext as a Journal Entry.
        if not self.get("erpnext_journal_entry"):
            try:
                from vyapcart.accounting import post_commission_accounting
                post_commission_accounting(self)
            except Exception:
                pass
        return {"status": self.status}

    def _check_vendor(self):
        """Ensure the current user is this order's vendor (or an admin)."""
        user = frappe.session.user
        if user == "Administrator" or "Marketplace Admin" in frappe.get_roles() or "System Manager" in frappe.get_roles():
            return
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        if not vendor or vendor != self.vendor:
            frappe.throw(_("You are not allowed to modify this order."), frappe.PermissionError)

    def _create_sales_order(self):
        """Create an ERPNext Sales Order for this vendor order (per vendor Company)."""
        if self.erpnext_sales_order and frappe.db.exists("Sales Order", self.erpnext_sales_order):
            return self.erpnext_sales_order

        company = self._get_company()
        customer = self._get_customer()
        if not company:
            # No per-vendor company yet — record but don't fail the order.
            frappe.log_error(
                f"No Company for vendor {self.vendor} to create Sales Order for {self.name}",
                "Vyapcart Sales Order",
            )
            return None

        try:
            so = frappe.new_doc("Sales Order")
            so.company = company
            so.customer = customer
            so.order_type = "Sales"
            so.transaction_date = frappe.utils.today()
            so.currency = self._get_currency(company)
            so.conversion_rate = 1.0
            so.selling_price_list = self._get_price_list(company)
            so.price_list_currency = so.currency
            so.plc_conversion_rate = 1.0
            delivery_date = frappe.utils.add_days(frappe.utils.today(), 3)
            for item in self.items:
                so.append(
                    "items",
                    {
                        "item_code": item.erpnext_item or item.product,
                        "item_name": item.item_name or item.product,
                        "qty": item.qty,
                        "rate": item.rate,
                        "uom": self._get_uom(),
                        "conversion_factor": 1.0,
                        "warehouse": self._get_default_warehouse(company),
                        "income_account": self._get_default_income_account(company),
                        "cost_center": self._get_default_cost_center(company),
                        "expense_account": self._get_default_expense_account(company),
                        "delivery_date": delivery_date,
                    },
                )
            so.flags.ignore_permissions = True
            # ERPNext Item read permission is not granted to the Vendor role; the
            # Sales Order is a system-generated transaction, so run the save as
            # Administrator to resolve item details without exposing Item master.
            prev_user = frappe.session.user
            try:
                frappe.set_user("Administrator")
                so.save()
            finally:
                frappe.set_user(prev_user)
            self.erpnext_sales_order = so.name
            self.db_set("erpnext_sales_order", so.name)
            return so.name
        except Exception as e:
            frappe.log_error(f"Sales Order creation failed for {self.name}: {e}", "Vyapcart Sales Order")
            return None

    def _get_company(self):
        # Chain: Vyapcart Vendor -> application -> company
        if self.vendor:
            vendor = frappe.get_doc("Vyapcart Vendor", self.vendor)
            if getattr(vendor, "company", None):
                return vendor.company
            if vendor.application:
                app_company = frappe.db.get_value("Vyapcart Vendor Application", vendor.application, "company")
                if app_company:
                    return app_company
        # Fallback: first company
        companies = frappe.get_all("Company", pluck="name", limit=1)
        return companies[0] if companies else None

    def _get_customer(self):
        # The customer linked to the parent marketplace order
        if self.parent_order:
            cust = frappe.db.get_value("Vyapcart Marketplace Order", self.parent_order, "customer")
            if cust:
                return self._ensure_erpnext_customer(cust)
        # Fallback: first customer
        customers = frappe.get_all("Customer", pluck="name", limit=1)
        if customers:
            return customers[0]
        # Create a generic walk-in customer if none exists
        if not frappe.db.exists("Customer Group", "Individual"):
            cg = frappe.new_doc("Customer Group")
            cg.customer_group_name = "Individual"
            cg.flags.ignore_permissions = True
            cg.save()
        cust = frappe.new_doc("Customer")
        cust.customer_name = "Default Customer"
        cust.customer_type = "Individual"
        cust.customer_group = "Individual"
        cust.flags.ignore_permissions = True
        cust.save()
        return cust.name

    def _ensure_erpnext_customer(self, store_customer):
        """Create/link an ERPNext Customer for the store customer."""
        existing = frappe.db.get_value("Vyapcart Store Customer", store_customer, "erpnext_customer")
        if existing and frappe.db.exists("Customer", existing):
            return existing
        sc = frappe.get_doc("Vyapcart Store Customer", store_customer)
        cust = frappe.new_doc("Customer")
        cust.customer_name = sc.customer_name or sc.email or "Store Customer"
        cust.customer_type = "Individual"
        cust.customer_group = "Individual"
        cust.flags.ignore_permissions = True
        cust.save()
        frappe.db.set_value("Vyapcart Store Customer", store_customer, "erpnext_customer", cust.name)
        return cust.name

    def _get_currency(self, company):
        cur = frappe.db.get_value("Company", company, "default_currency")
        return cur or "INR"

    def _get_price_list(self, company):
        # default_selling_price_list does not exist on Company in ERPNext 16 — check field first
        field_exists = frappe.db.exists("DocField", {"parent": "Company", "fieldname": "default_selling_price_list"})
        if field_exists:
            pl = frappe.db.get_value("Company", company, "default_selling_price_list")
            if pl and frappe.db.exists("Price List", pl):
                return pl
        pls = frappe.get_all("Price List", filters={"enabled": 1}, pluck="name", limit=1)
        if pls:
            return pls[0]
        # Create the standard selling price list if it does not exist (ERPNext default)
        currency = frappe.db.get_value("Company", company, "default_currency") or "INR"
        pl_doc = frappe.new_doc("Price List")
        pl_doc.price_list_name = "Standard Selling"
        pl_doc.currency = currency
        pl_doc.selling = 1
        pl_doc.flags.ignore_permissions = True
        pl_doc.save()
        return pl_doc.name

    def _get_uom(self):
        uoms = frappe.get_all("UOM", pluck="name", limit=1)
        return uoms[0] if uoms else "Nos"

    def _get_default_warehouse(self, company):
        wh = frappe.db.get_value("Company", company, "default_warehouse")
        if wh and frappe.db.exists("Warehouse", wh):
            return wh
        warehouses = frappe.get_all("Warehouse", filters={"company": company}, pluck="name", limit=1)
        return warehouses[0] if warehouses else None

    def _get_default_income_account(self, company):
        acc = frappe.db.get_value("Company", company, "default_income_account")
        if acc and frappe.db.exists("Account", acc):
            return acc
        accounts = frappe.get_all("Account", filters={"company": company, "account_type": "Income"}, pluck="name", limit=1)
        return accounts[0] if accounts else None

    def _get_default_expense_account(self, company):
        acc = frappe.db.get_value("Company", company, "default_expense_account")
        if acc and frappe.db.exists("Account", acc):
            return acc
        accounts = frappe.get_all("Account", filters={"company": company, "account_type": "Cost of Goods Sold"}, pluck="name", limit=1)
        return accounts[0] if accounts else None

    def _get_default_cost_center(self, company):
        cost_centers = frappe.get_all("Cost Center", filters={"company": company, "is_group": 0}, pluck="name", limit=1)
        return cost_centers[0] if cost_centers else None

    def _post_earnings(self):
        """Post commission/earnings to the Vendor Earnings Ledger (wired in Module 6)."""
        if not frappe.db.exists("DocType", "Vyapcart Vendor Earning"):
            return
        try:
            from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_earning.vyapcart_vendor_earning import (
                post_sale_earning,
            )

            post_sale_earning(self)
        except Exception:
            pass


def get_permission_query_conditions(user):
    """Vendors see only their own vendor orders; admins see all."""
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return ""
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    if not vendor:
        return "1=0"
    return f"`tabVyapcart Vendor Order`.vendor = {frappe.db.escape(vendor)}"


def has_permission(doc, ptype="read", user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "Marketplace Admin" in frappe.get_roles(user) or "System Manager" in frappe.get_roles(user):
        return True
    if doc.get("vendor"):
        vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        return vendor == doc.get("vendor")
    return False
