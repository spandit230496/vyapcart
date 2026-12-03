import frappe
from frappe import _
from frappe.model.document import Document


class VyapcartVendorApplication(Document):
    def validate(self):
        self.validate_email()
        self.validate_primary_bank_account()

    def validate_email(self):
        if self.email and "@" not in self.email:
            frappe.throw(_("Invalid email address: {0}").format(self.email))

    def validate_primary_bank_account(self):
        primaries = [row for row in self.bank_accounts if row.is_primary]
        if len(primaries) > 1:
            frappe.throw(_("Only one bank account can be marked as primary."))

    def has_permission(self, ptype="read", user=None):
        """Applicants can only see their own application; admins see all."""
        # ALWAYS honor the ignore_permissions flag (Frappe contract)
        if self.flags.ignore_permissions:
            return True
        user = user or frappe.session.user
        if user == "Administrator":
            return True
        roles = frappe.get_roles(user)
        if "Marketplace Admin" in roles or "System Manager" in roles:
            return True
        # A vendor applicant can see only their own application
        if self.email == user:
            return True
        # A logged-in user who owns a linked vendor record can see it
        return False

    def on_submit(self):
        pass

    def approve(self, admin_user=None):
        """Approve the application: create Vyapcart Vendor + ERPNext Company,
        Supplier and Bank Account, assign Vendor role, notify the applicant."""
        if self.status != "Pending Approval" and self.status != "Under Review":
            frappe.throw(_("Only applications in Pending Approval or Under Review can be approved."))

        admin = admin_user or frappe.session.user
        self.status = "Approved"
        self.approved_by = admin
        self.approved_on = frappe.utils.today()
        self.flags.ignore_permissions = True
        self.save()

        # 1. Ensure the website user exists and is enabled
        user = self._ensure_website_user()

        # 2. Create (or fetch) the Vyapcart Vendor record
        vendor = self._create_vendor(user)

        # 3. Create ERPNext Company (per-vendor accounting entity)
        company = self._create_company(user)

        # 4. Create ERPNext Supplier linked to this vendor
        supplier = self._create_supplier(company)

        # Link the supplier to the vendor record
        vendor.erpnext_supplier = supplier.name
        vendor.flags.ignore_permissions = True
        vendor.save()

        # 5. Create ERPNext Bank Account
        bank_account = self._create_bank_account(company, supplier)

        # 6. Link the application to the created records
        self.vendor = vendor.name
        self.company = company.name
        self.flags.ignore_permissions = True
        self.save()

        # 7. Assign the Vendor role (server-side, admin-approved)
        self._assign_vendor_role(user)

        # 8. Notify the vendor
        self._notify_vendor(user)

        return {
            "application": self.name,
            "vendor": vendor.name,
            "company": company.name,
            "supplier": supplier.name,
            "bank_account": bank_account.name if bank_account else None,
            "website_user": user,
        }

    def reject(self, reason=None, admin_user=None):
        """Reject the application."""
        if self.status not in ("Pending Approval", "Under Review"):
            frappe.throw(_("Only applications in Pending Approval or Under Review can be rejected."))
        admin = admin_user or frappe.session.user
        self.status = "Rejected"
        self.rejection_reason = reason
        self.approved_by = admin
        self.flags.ignore_permissions = True
        self.save()
        return {"application": self.name, "status": "Rejected"}

    def _ensure_website_user(self):
        """Ensure a Website User exists for the applicant email."""
        if not self.email:
            frappe.throw(_("Email is required to approve an application."))

        if frappe.db.exists("User", self.email):
            user = frappe.get_doc("User", self.email)
            if not user.enabled:
                user.enabled = 1
                user.flags.ignore_permissions = True
                user.save()
        else:
            user = frappe.get_doc({
                "doctype": "User",
                "email": self.email,
                "first_name": self.owner_name or self.business_name,
                "user_type": "Website User",
                "send_welcome_email": 0,
            })
            user.flags.ignore_permissions = True
            user.insert()
        self.website_user = user.email
        return user.email

    def _create_vendor(self, user):
        """Create or fetch the Vyapcart Vendor record for this application."""
        existing = frappe.db.get_value("Vyapcart Vendor", {"user": user})
        if existing:
            return frappe.get_doc("Vyapcart Vendor", existing)

        vendor = frappe.get_doc({
            "doctype": "Vyapcart Vendor",
            "vendor_name": self.business_name,
            "user": user,
            "business_name": self.business_name,
            "owner_name": self.owner_name,
            "email": self.email,
            "phone": self.phone,
            "gst_number": self.gst_number,
            "business_type": self.business_type,
            "business_address": self.business_address,
            "city": self.city,
            "state": self.state,
            "pincode": self.pincode,
            "business_description": self.business_description,
            "status": "Active",
            "application": self.name,
            "bank_accounts": [
                {
                    "account_holder_name": row.account_holder_name,
                    "bank_name": row.bank_name,
                    "bank_account_no": row.bank_account_no,
                    "ifsc_code": row.ifsc_code,
                    "account_type": row.account_type,
                    "branch": row.branch,
                    "is_primary": row.is_primary,
                }
                for row in self.bank_accounts
            ],
        })
        vendor.flags.ignore_permissions = True
        vendor.insert()
        return vendor

    def _create_company(self, user):
        """Create an ERPNext Company for the vendor (per-vendor accounting entity)."""
        company_name = self.business_name
        # Ensure unique company name
        if frappe.db.exists("Company", company_name):
            company_name = f"{company_name} - {self.email.split('@')[0]}"

        # Default country from site config or India
        default_currency = frappe.get_cached_value("Company", "_Test Company", "default_currency") if frappe.db.exists("Company", "_Test Company") else None

        company = frappe.get_doc({
            "doctype": "Company",
            "company_name": company_name,
            "abbr": frappe.utils.cstr(company_name)[:5].upper(),
            "default_currency": default_currency or frappe.get_cached_value("Global Defaults", "Global Defaults", "default_currency") or "INR",
            "country": "India",
            "is_group": 0,
        })
        company.flags.ignore_permissions = True
        company.insert()
        return company

    def _create_supplier(self, company):
        """Create an ERPNext Supplier linked to the vendor's company."""
        # Find existing supplier by name or create
        supplier_name = self.business_name
        if frappe.db.exists("Supplier", supplier_name):
            return frappe.get_doc("Supplier", supplier_name)

        # supplier_type is a Select: Company / Individual / Partnership
        business_type_map = {
            "Sole Proprietor": "Individual",
            "Partnership": "Partnership",
            "Private Limited": "Company",
            "Limited Liability Partnership": "Partnership",
            "Public Limited": "Company",
            "Other": "Company",
        }
        supplier = frappe.get_doc({
            "doctype": "Supplier",
            "supplier_name": supplier_name,
            "supplier_type": business_type_map.get(self.business_type, "Company"),
            "supplier_group": self._get_supplier_group(),
            "country": "India",
            "supplier_email": self.email,
            "supplier_phone": self.phone,
            "gst_number": self.gst_number,
        })
        supplier.flags.ignore_permissions = True
        supplier.insert()
        return supplier

    def _get_supplier_group(self):
        """Pick a non-group Supplier Group (a Supplier must not belong to a group node)."""
        # Prefer 'Local', then any non-group supplier group
        if frappe.db.exists("Supplier Group", "Local") and not frappe.db.get_value("Supplier Group", "Local", "is_group"):
            return "Local"
        non_group = frappe.get_all(
            "Supplier Group", filters={"is_group": 0}, pluck="name", limit=1
        )
        return non_group[0] if non_group else None

    def _create_bank_account(self, company, supplier):
        """Create an ERPNext Bank Account for the vendor's primary bank details."""
        if not self.bank_accounts:
            return None

        primary = next((row for row in self.bank_accounts if row.is_primary), self.bank_accounts[0])
        if not primary:
            return None

        account_name = f"{primary.bank_name} - {primary.account_holder_name}"
        if frappe.db.exists("Bank Account", account_name):
            return frappe.get_doc("Bank Account", account_name)

        bank = frappe.db.get_value("Bank", {"bank_name": primary.bank_name})
        if not bank:
            bank_doc = frappe.get_doc({"doctype": "Bank", "bank_name": primary.bank_name})
            bank_doc.flags.ignore_permissions = True
            bank_doc.insert()
            bank = bank_doc.name

        bank_account = frappe.get_doc({
            "doctype": "Bank Account",
            "account_name": account_name,
            "bank": bank,
            "party_type": "Supplier",
            "party": supplier.name,
            "company": company.name,
            "account_type": primary.account_type or "General",
            "bank_account_no": primary.bank_account_no,
            "branch_code": primary.ifsc_code,
            "is_default": 1,
            "is_company_account": 0,
        })
        # Validate account_type is a valid Bank Account Type record
        if not frappe.db.exists("Bank Account Type", bank_account.account_type):
            # Fall back to a known type or create one
            type_name = bank_account.account_type or "General"
            if not frappe.db.exists("Bank Account Type", type_name):
                frappe.get_doc({"doctype": "Bank Account Type", "account_type": type_name}).insert(ignore_permissions=True)
            bank_account.account_type = type_name
        bank_account.flags.ignore_permissions = True
        bank_account.insert()
        return bank_account

    def _assign_vendor_role(self, user):
        """Assign the Vendor role to the website user. Server-side only — never callable from a public API."""
        if frappe.db.exists("User", user):
            user_doc = frappe.get_doc("User", user)
            if "Vendor" not in frappe.get_roles(user):
                user_doc.add_roles("Vendor")
                user_doc.flags.ignore_permissions = True
                user_doc.save()

    def _notify_vendor(self, user):
        """Notify the vendor that their application was approved."""
        try:
            frappe.get_doc({
                "doctype": "Notification Log",
                "subject": f"Vendor Application Approved: {self.business_name}",
                "for_user": user,
                "document_type": "Vyapcart Vendor Application",
                "document_name": self.name,
                "type": "Alert",
            }).insert(ignore_permissions=True)
        except Exception:
            frappe.log_error("Failed to create vendor approval notification")


def _route_doc_attachment(attachment):
    """Route a vendor-document attachment through the storage service.

    The storefront uploads documents via /api/method/upload_file (raw, local).
    When a cloud backend (Cloudinary etc.) is active, mirror the bytes there
    under the vendor_document subfolder so documents persist and are served
    from the CDN. Falls back to the original URL on any error (never breaks
    the application submission).
    """
    if not attachment:
        return attachment
    try:
        from vyapcart.storage_service import get_file_bytes_from_upload, upload_image

        file_bytes, filename, content_type = get_file_bytes_from_upload(None, attachment)
        return upload_image(
            file_bytes, filename, content_type, subfolder="vendor_document",
        )
    except Exception:
        frappe.log_error(frappe.get_traceback(), "vyapcart.route_vendor_document")
        return attachment


def submit_application(payload):
    """Create a vendor application from the public storefront.

    IMPORTANT SECURITY RULE: this public API must NEVER assign the Vendor role.
    Role assignment happens ONLY in approve() (admin-gated, server-side).
    """
    from frappe.utils import now_datetime

    if not isinstance(payload, dict):
        frappe.throw(_("Invalid payload"))

    required = ["business_name", "owner_name", "email", "phone", "business_type", "business_address", "city", "state", "pincode"]
    for field in required:
        if not payload.get(field):
            frappe.throw(_("{0} is required").format(field))

    email = payload.get("email", "").strip()
    if "@" not in email:
        frappe.throw(_("A valid email is required"))

    # Check for existing pending application for this email
    existing = frappe.get_all(
        "Vyapcart Vendor Application",
        filters={"email": email, "status": ["in", ["Draft", "Pending Approval", "Under Review"]]},
        limit=1,
    )
    if existing:
        frappe.throw(_("An application already exists for this email. Please wait for it to be reviewed."))

    # Create application record
    app = frappe.get_doc({
        "doctype": "Vyapcart Vendor Application",
        "business_name": payload.get("business_name"),
        "owner_name": payload.get("owner_name"),
        "email": email,
        "phone": payload.get("phone"),
        "business_type": payload.get("business_type"),
        "gst_number": payload.get("gst_number"),
        "business_address": payload.get("business_address"),
        "city": payload.get("city"),
        "state": payload.get("state"),
        "pincode": payload.get("pincode"),
        "business_description": payload.get("business_description"),
        "bank_accounts": [
            {
                "account_holder_name": row.get("account_holder_name"),
                "bank_name": row.get("bank_name"),
                "bank_account_no": row.get("bank_account_no"),
                "ifsc_code": row.get("ifsc_code"),
                "account_type": row.get("account_type"),
                "branch": row.get("branch"),
                "is_primary": row.get("is_primary", 0),
            }
            for row in (payload.get("bank_accounts") or [])
        ],
        "supporting_documents": [
            {
                "document_type": row.get("document_type"),
                "document_name": row.get("document_name"),
                "attachment": _route_doc_attachment(row.get("attachment")),
            }
            for row in (payload.get("supporting_documents") or [])
        ],
        "status": "Pending Approval",
    })
    app.flags.ignore_permissions = True
    app.insert()

    # Notify marketplace administrators
    _notify_admins(app)

    frappe.db.commit()
    return {"application": app.name, "status": app.status}


def _notify_admins(app):
    """Notify all Marketplace Admin users about the new application."""
    admin_users = frappe.get_all(
        "Has Role",
        filters={"role": "Marketplace Admin", "parenttype": "User"},
        pluck="parent",
        distinct=True,
    )
    for user in admin_users:
        if user == "Administrator":
            continue
        try:
            frappe.get_doc({
                "doctype": "Notification Log",
                "subject": f"New Vendor Application: {app.business_name}",
                "for_user": user,
                "document_type": "Vyapcart Vendor Application",
                "document_name": app.name,
                "type": "Alert",
            }).insert(ignore_permissions=True)
        except Exception:
            frappe.log_error("Failed to create admin notification for vendor application")


@frappe.whitelist(allow_guest=True)
def submit_vendor_application():
    """Whitelisted entry point for the public storefront. Delegates to submit_application."""
    payload = frappe.local.form_dict
    return submit_application(payload)


@frappe.whitelist()
def approve_application(application, reason=None):
    """Admin action: approve a vendor application. Creates Vyapcart Vendor + ERPNext Company,
    Supplier and Bank Account, and assigns the Vendor role (server-side only)."""
    if not frappe.db.exists("Vyapcart Vendor Application", application):
        frappe.throw(_("Application not found"))
    if "Marketplace Admin" not in frappe.get_roles() and "System Manager" not in frappe.get_roles():
        frappe.throw(_("Permission denied"), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Vendor Application", application)
    result = doc.approve()
    frappe.db.commit()
    return result


@frappe.whitelist()
def reject_application(application, reason=None):
    """Admin action: reject a vendor application."""
    if not frappe.db.exists("Vyapcart Vendor Application", application):
        frappe.throw(_("Application not found"))
    if "Marketplace Admin" not in frappe.get_roles() and "System Manager" not in frappe.get_roles():
        frappe.throw(_("Permission denied"), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Vendor Application", application)
    result = doc.reject(reason=reason)
    frappe.db.commit()
    return result


@frappe.whitelist()
def get_my_application():
    """Get the current user's vendor application (if any)."""
    if frappe.session.user == "Guest":
        return {"application": None}
    email = frappe.session.user
    app = frappe.get_all(
        "Vyapcart Vendor Application",
        filters={"email": email},
        order_by="modified desc",
        limit=1,
    )
    if not app:
        return {"application": None}
    doc = frappe.get_doc("Vyapcart Vendor Application", app[0].name)
    return {"application": {
        "name": doc.name,
        "business_name": doc.business_name,
        "status": doc.status,
        "rejection_reason": doc.rejection_reason,
        "vendor": doc.vendor,
        "company": doc.company,
    }}
