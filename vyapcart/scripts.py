import frappe


def _ensure_user(email, first_name, roles=None):
    """Create a Website User with given roles, or return existing."""
    if frappe.db.exists("User", email):
        user = frappe.get_doc("User", email)
    else:
        user = frappe.get_doc({
            "doctype": "User",
            "email": email,
            "first_name": first_name,
            "user_type": "Website User",
            "send_welcome_email": 0,
        })
        user.flags.ignore_permissions = True
        user.insert()
    if roles:
        for r in roles:
            if r not in frappe.get_roles(email):
                user.add_roles(r)
    return user


def create_test_vendor():
    """Create a test user + vendor to validate the Vyapcart Vendor DocType."""
    frappe.db.rollback()
    email = "v1@test.com"
    # Cleanup if exists
    if frappe.db.exists("User", email):
        frappe.get_doc("User", email).delete(ignore_permissions=True)
    if frappe.db.exists("Vyapcart Vendor", {"user": email}):
        frappe.get_doc("Vyapcart Vendor", {"user": email}).delete(ignore_permissions=True)

    u = _ensure_user(email, "Vendor One", roles=["Vendor"])

    v = frappe.get_doc({
        "doctype": "Vyapcart Vendor",
        "vendor_name": "Test Vendor One",
        "user": email,
        "business_name": "Test Biz",
        "owner_name": "Vendor One",
        "email": email,
        "phone": "9999999999",
        "gst_number": "27ABCDE1234F1Z5",
        "business_type": "Sole Proprietor",
        "status": "Active",
        "bank_accounts": [
            {
                "account_holder_name": "Vendor One",
                "bank_name": "HDFC",
                "bank_account_no": "1234567890",
                "ifsc_code": "HDFC0001234",
                "is_primary": 1,
            }
        ],
    })
    v.insert(ignore_permissions=True)
    frappe.db.commit()
    return {"vendor": v.name, "user": email}


def test_vendor_permission_isolation():
    """Verify a Vendor can read their own record but not another vendor's."""
    frappe.db.rollback()
    email = "v1@test.com"
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": email})
    if not vendor:
        return {"error": "No vendor for v1@test.com — run create_test_vendor first"}

    # Create a second vendor belonging to a different user (also a Vendor)
    email2 = "v2@test.com"
    # Cleanup in dependency order: Vendor first, then User
    if frappe.db.exists("Vyapcart Vendor", {"user": email2}):
        frappe.get_doc("Vyapcart Vendor", {"user": email2}).delete(ignore_permissions=True)
    if frappe.db.exists("User", email2):
        frappe.get_doc("User", email2).delete(ignore_permissions=True)

    u2 = _ensure_user(email2, "Vendor Two", roles=["Vendor"])

    v2 = frappe.get_doc({
        "doctype": "Vyapcart Vendor",
        "vendor_name": "Test Vendor Two",
        "user": email2,
        "business_name": "Test Biz 2",
        "owner_name": "Vendor Two",
        "email": email2,
        "phone": "8888888888",
        "gst_number": "27ABCDE1234F1Z6",
        "business_type": "Partnership",
        "status": "Active",
    })
    v2.insert(ignore_permissions=True)
    frappe.db.commit()

    # As vendor 1, try to read their own record (should pass)
    frappe.set_user(email)
    try:
        own = frappe.get_doc("Vyapcart Vendor", vendor)
        own_ok = own.user == email
    except Exception as e:
        own_ok = f"ERROR: {e}"
    frappe.set_user("Administrator")

    # As vendor 1, try to read vendor 2's record (should FAIL via has_permission)
    frappe.set_user(email)
    other_ok = None
    try:
        # This is what the API/Desk layer does — enforce the permission check
        allowed = frappe.has_permission("Vyapcart Vendor", "read", doc=v2.name)
        other_ok = "ALLOWED (bug!)" if allowed else "DENIED (correct)"
    except frappe.PermissionError:
        other_ok = "DENIED (correct)"
    except Exception as e:
        other_ok = f"ERROR: {type(e).__name__}: {e}"
    frappe.set_user("Administrator")

    frappe.db.rollback()
    return {"own_record_read": own_ok, "other_vendor_read": other_ok}


def cleanup_test_data():
    """Remove test users and vendors created during Module 1 verification."""
    frappe.db.rollback()
    for email in ("v1@test.com", "v2@test.com"):
        if frappe.db.exists("Vyapcart Vendor", {"user": email}):
            frappe.get_doc("Vyapcart Vendor", {"user": email}).delete(ignore_permissions=True)
        if frappe.db.exists("User", email):
            frappe.get_doc("User", email).delete(ignore_permissions=True)
    frappe.db.commit()
    return {"cleaned": True}


def test_module2_flow():
    """End-to-end test: submit application -> admin approve -> ERPNext records + role + notify."""
    frappe.db.rollback()
    import json
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_application.vyapcart_vendor_application import (
        submit_application,
    )

    email = "vendorapp@test.com"
    # Cleanup in dependency order: unlink BOTH sides, delete vendor, then app
    if frappe.db.exists("Vyapcart Vendor", {"user": email}):
        v = frappe.get_doc("Vyapcart Vendor", {"user": email})
        # Unlink vendor.application AND app.vendor
        app_ref = v.get("application")
        if app_ref and frappe.db.exists("Vyapcart Vendor Application", app_ref):
            frappe.db.set_value("Vyapcart Vendor Application", app_ref, "vendor", None)
        frappe.db.set_value("Vyapcart Vendor", v.name, "application", None)
        frappe.db.commit()
        v = frappe.get_doc("Vyapcart Vendor", {"user": email})
        v.delete(ignore_permissions=True)
    for dt in ("Vyapcart Vendor Application",):
        if frappe.db.exists(dt, {"email": email}):
            frappe.get_doc(dt, {"email": email}).delete(ignore_permissions=True)
    if frappe.db.exists("User", email):
        frappe.get_doc("User", email).delete(ignore_permissions=True)

    # 1. Submit application (public flow)
    payload = {
        "business_name": "Test Vendor Application",
        "owner_name": "App Owner",
        "email": email,
        "phone": "7777777777",
        "business_type": "Private Limited",
        "gst_number": "27ABCDE1234F1Z7",
        "business_address": "100 Test Street",
        "city": "Mumbai",
        "state": "Maharashtra",
        "pincode": "400001",
        "business_description": "Test business",
        "bank_accounts": [
            {
                "account_holder_name": "App Owner",
                "bank_name": "HDFC Bank",
                "bank_account_no": "9988776655",
                "ifsc_code": "HDFC0001234",
                "account_type": "Current",
                "branch": "Mumbai",
                "is_primary": 1,
            }
        ],
        "supporting_documents": [
            {"document_type": "GST Certificate", "document_name": "GST Cert", "attachment": "/files/test.pdf"}
        ],
    }
    result = submit_application(payload)
    app_name = result["application"]
    status_after_submit = result["status"]

    # 2. Verify NO role was assigned by submit (security requirement)
    roles_after_submit = frappe.get_roles(email) if frappe.db.exists("User", email) else []

    # 3. Admin approves
    app_doc = frappe.get_doc("Vyapcart Vendor Application", app_name)
    admin = "Administrator"
    approval = app_doc.approve(admin_user=admin)
    frappe.db.commit()

    # 4. Verify all records
    vendor_exists = frappe.db.exists("Vyapcart Vendor", approval["vendor"])
    company_exists = frappe.db.exists("Company", approval["company"])
    supplier_exists = frappe.db.exists("Supplier", approval["supplier"])
    bank_exists = approval.get("bank_account") and frappe.db.exists("Bank Account", approval["bank_account"])

    # 5. Verify Vendor role assigned after approval
    roles_after_approval = frappe.get_roles(email)
    vendor_role = "Vendor" in roles_after_approval

    # 6. Verify notifications created
    notif_count = frappe.db.count("Notification Log", filters={"for_user": email})

    frappe.db.rollback()
    return {
        "application": app_name,
        "status_after_submit": status_after_submit,
        "roles_after_submit": roles_after_submit,
        "no_role_on_submit": "Vendor" not in roles_after_submit,
        "vendor_created": bool(vendor_exists),
        "company_created": bool(company_exists),
        "supplier_created": bool(supplier_exists),
        "bank_account_created": bool(bank_exists),
        "vendor_role_assigned": vendor_role,
        "notifications": notif_count,
        "approval": {
            "vendor": approval["vendor"],
            "company": approval["company"],
            "supplier": approval["supplier"],
            "bank_account": approval.get("bank_account"),
        },
    }


def test_ignore_permissions_flag():
    """Debug: does ignore_permissions bypass create check as Guest?"""
    frappe.db.rollback()
    frappe.set_user("Guest")
    doc = frappe.get_doc({
        "doctype": "Vyapcart Vendor Application",
        "business_name": "Flag Test",
        "owner_name": "T",
        "email": "flagtest@test.com",
        "phone": "1",
        "business_type": "Private Limited",
        "business_address": "A",
        "city": "M",
        "state": "M",
        "pincode": "1",
    })
    doc.flags.ignore_permissions = True
    result = {}
    try:
        result["has_perm"] = doc.has_permission("create")
    except Exception as e:
        result["has_perm_error"] = str(e)
    frappe.set_user("Administrator")
    frappe.db.rollback()
    return result


def test_guest_submit_security():
    """Verify a Guest submitting an application does NOT get the Vendor role."""
    frappe.db.rollback()
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_application.vyapcart_vendor_application import (
        submit_application,
    )

    email = "simguest@test.com"
    # Cleanup
    if frappe.db.exists("Vyapcart Vendor Application", {"email": email}):
        frappe.get_doc("Vyapcart Vendor Application", {"email": email}).delete(ignore_permissions=True)
    if frappe.db.exists("User", email):
        frappe.get_doc("User", email).delete(ignore_permissions=True)

    payload = {
        "business_name": "Sim Guest Vendor",
        "owner_name": "S",
        "email": email,
        "phone": "123",
        "business_type": "Private Limited",
        "business_address": "Addr",
        "city": "Mumbai",
        "state": "MH",
        "pincode": "400001",
    }
    # Simulate a Guest session (the public API path)
    frappe.set_user("Guest")
    result = submit_application(payload)
    frappe.set_user("Administrator")
    frappe.db.commit()
    roles = frappe.get_roles(email) if frappe.db.exists("User", email) else []
    return {
        "application": result["application"],
        "status": result["status"],
        "vendor_role_assigned_on_submit": "Vendor" in roles,
        "roles": roles,
    }


def cleanup_guest_test():
    """Remove Guest submit test records."""
    frappe.db.rollback()
    email = "simguest@test.com"
    if frappe.db.exists("Vyapcart Vendor Application", {"email": email}):
        frappe.get_doc("Vyapcart Vendor Application", {"email": email}).delete(ignore_permissions=True)
    if frappe.db.exists("User", email):
        frappe.get_doc("User", email).delete(ignore_permissions=True)
    frappe.db.commit()
    return {"cleaned": True}


def cleanup_module2_test():
    """Remove Module 2 test records (vendor first, then application)."""
    frappe.db.rollback()
    email = "vendorapp@test.com"
    app = frappe.db.get_value("Vyapcart Vendor Application", {"email": email})
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": email})

    # Delete vendor first (it links back to the application)
    if vendor:
        vendor_doc = frappe.get_doc("Vyapcart Vendor", vendor)
        supplier_name = vendor_doc.get("erpnext_supplier")
        if supplier_name and frappe.db.exists("Supplier", supplier_name):
            for ba in frappe.get_all("Bank Account", filters={"party_type": "Supplier", "party": supplier_name}):
                try:
                    frappe.get_doc("Bank Account", ba.name).delete(ignore_permissions=True)
                except Exception:
                    pass
            try:
                frappe.get_doc("Supplier", supplier_name).delete(ignore_permissions=True)
            except Exception:
                pass
        try:
            vendor_doc.delete(ignore_permissions=True)
        except Exception:
            pass

    # Then delete the application and its Company
    if app:
        app_doc = frappe.get_doc("Vyapcart Vendor Application", app)
        company_name = app_doc.get("company")
        if company_name and frappe.db.exists("Company", company_name):
            try:
                frappe.get_doc("Company", company_name).delete(ignore_permissions=True)
            except Exception:
                pass
        try:
            app_doc.delete(ignore_permissions=True)
        except Exception:
            pass

    if frappe.db.exists("User", email):
        frappe.get_doc("User", email).delete(ignore_permissions=True)
    frappe.db.commit()
    return {"cleaned": True}
