"""Module 4 e2e test: product management + approval workflow.

Verifies: product creation validation, vendor isolation, admin approval
(creates ERPNext Item), reject flow, public catalog (approved only),
permission boundaries.
"""
import frappe

APP = "vyapcart"


def _ensure_user(email, roles, first_name="Test"):
    if not frappe.db.exists("User", email):
        user = frappe.new_doc("User")
        user.email = email
        user.first_name = first_name
        user.send_welcome_email = 0
        user.user_type = "System User"
        user.flags.ignore_permissions = True
        user.save()
    user = frappe.get_doc("User", email)
    existing = {r.role for r in user.roles}
    changed = False
    for role in roles:
        if role not in existing:
            user.append("roles", {"role": role})
            changed = True
    if changed:
        user.flags.ignore_permissions = True
        user.save()
    return email


def _make_vendor(user_email, business_name):
    vendor = frappe.new_doc("Vyapcart Vendor")
    vendor.vendor_name = business_name
    vendor.user = user_email
    vendor.business_name = business_name
    vendor.owner_name = "Test Owner"
    vendor.email = user_email
    vendor.phone = "9999999999"
    vendor.business_type = "Sole Proprietor"
    vendor.business_address = "Test Address"
    vendor.status = "Active"
    vendor.flags.ignore_permissions = True
    vendor.save()
    return vendor.name


def _make_category(cat_name):
    cat = frappe.new_doc("Vyapcart Product Category")
    cat.category_name = cat_name
    cat.is_active = 1
    cat.erpnext_item_group = "Products"
    cat.flags.ignore_permissions = True
    cat.save()
    return cat.name


def _cleanup():
    products = frappe.get_all("Vyapcart Product", pluck="name")
    for p in products:
        doc = frappe.get_doc("Vyapcart Product", p)
        if doc.erpnext_item and frappe.db.exists("Item", doc.erpnext_item):
            try:
                frappe.delete_doc("Item", doc.erpnext_item, force=1)
            except Exception:
                pass
        try:
            frappe.delete_doc("Vyapcart Product", p, force=1)
        except Exception:
            pass
    for cat in frappe.get_all("Vyapcart Product Category", filters={"category_name": ["like", "Test Cat %"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Product Category", cat, force=1)
        except Exception:
            pass
    for v in frappe.get_all("Vyapcart Vendor", filters={"vendor_name": ["like", "Test Vendor %"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Vendor", v, force=1)
        except Exception:
            pass
    for u in ("vendor1@test.com", "vendor2@test.com"):
        if frappe.db.exists("User", u):
            try:
                frappe.delete_doc("User", u, force=1)
            except Exception:
                pass


def run():
    _cleanup()
    results = {}
    # Setup: two vendors + category
    u1 = _ensure_user("vendor1@test.com", ["Vendor"], "Vendor One")
    u2 = _ensure_user("vendor2@test.com", ["Vendor"], "Vendor Two")
    v1 = _make_vendor(u1, "Test Vendor One")
    v2 = _make_vendor(u2, "Test Vendor Two")
    cat = _make_category("Test Cat Electronics")
    results["setup"] = {"v1": v1, "v2": v2, "category": cat, "u1": u1, "u2": u2}

    # --- Validation tests (as vendor1) ---
    frappe.set_user(u1)
    try:
        doc = frappe.new_doc("Vyapcart Product")
        doc.product_name = "No Category"
        doc.vendor = v1
        doc.mrp = 100
        doc.price = 90
        doc.stock_qty = 5
        doc.append("images", {"image": "/files/p.jpg", "is_primary": 1})
        doc.flags.ignore_permissions = True
        doc.save()
        results["validate_category"] = "FAIL: no error"
    except Exception as e:
        results["validate_category"] = "PASS: " + str(e)[:60]

    try:
        doc = frappe.new_doc("Vyapcart Product")
        doc.product_name = "No Image"
        doc.vendor = v1
        doc.category = cat
        doc.mrp = 100
        doc.price = 90
        doc.stock_qty = 5
        doc.flags.ignore_permissions = True
        doc.save()
        results["validate_image"] = "FAIL: no error"
    except Exception as e:
        results["validate_image"] = "PASS: " + str(e)[:60]

    try:
        doc = frappe.new_doc("Vyapcart Product")
        doc.product_name = "Price GT MRP"
        doc.vendor = v1
        doc.category = cat
        doc.mrp = 100
        doc.price = 150
        doc.stock_qty = 5
        doc.append("images", {"image": "/files/p.jpg", "is_primary": 1})
        doc.flags.ignore_permissions = True
        doc.save()
        results["validate_price_gt_mrp"] = "FAIL: no error"
    except Exception as e:
        results["validate_price_gt_mrp"] = "PASS: " + str(e)[:60]

    # --- Valid product (vendor1) ---
    frappe.set_user(u1)
    doc = frappe.new_doc("Vyapcart Product")
    doc.product_name = "Test Product One"
    doc.vendor = v1
    doc.category = cat
    doc.mrp = 1000
    doc.price = 850
    doc.stock_qty = 20
    doc.sku = "TP-001"
    doc.description = "A test product"
    doc.append("attributes", {"attr_name": "Color", "attr_value": "Black"})
    doc.append("images", {"image": "/files/p1.jpg", "is_primary": 1})
    doc.append("images", {"image": "/files/p2.jpg", "is_primary": 0})
    doc.status = "Pending Approval"
    doc.flags.ignore_permissions = True
    doc.save()
    p1 = doc.name
    results["valid_product_created"] = {"name": p1, "status": doc.status}
    results["primary_image_auto"] = any(i.is_primary for i in doc.images)

    # --- Valid product (vendor2) ---
    frappe.set_user(u2)
    doc = frappe.new_doc("Vyapcart Product")
    doc.product_name = "Test Product Two"
    doc.vendor = v2
    doc.category = cat
    doc.mrp = 500
    doc.price = 400
    doc.stock_qty = 10
    doc.append("images", {"image": "/files/p3.jpg", "is_primary": 1})
    doc.status = "Pending Approval"
    doc.flags.ignore_permissions = True
    doc.save()
    p2 = doc.name
    results["vendor2_product"] = p2

    # --- Vendor isolation: vendor1 cannot read vendor2's product ---
    frappe.set_user(u1)
    allowed = frappe.has_permission("Vyapcart Product", doc=frappe.get_doc("Vyapcart Product", p2))
    results["cross_vendor_read"] = "DENIED (correct)" if not allowed else "ALLOWED (bug!)"

    # --- Admin approves p1 -> ERPNext Item created ---
    frappe.set_user("Administrator")
    try:
        d = frappe.get_doc("Vyapcart Product", p1)
        res = d.approve("Looks good")
        results["approve_p1"] = {"status": res["status"], "erpnext_item": res["erpnext_item"]}
        results["item_created"] = bool(frappe.db.exists("Item", d.erpnext_item))
    except Exception as e:
        results["approve_p1"] = "ERROR: " + str(e)[:120]

    # --- Admin rejects p2 (no comment -> error; with comment -> rejected) ---
    frappe.set_user("Administrator")
    try:
        d = frappe.get_doc("Vyapcart Product", p2)
        d.reject("Insufficient images")
        results["reject_p2"] = d.status
    except Exception as e:
        results["reject_p2"] = "ERROR: " + str(e)[:120]

    # --- Public catalog: only approved visible ---
    frappe.set_user("Guest")
    cat_products = frappe.get_all(
        "Vyapcart Product",
        filters={"status": "Approved"},
        fields=["name", "product_name"],
    )
    results["public_catalog"] = [c.name for c in cat_products]
    results["public_catalog_has_p1"] = any(c.name == p1 for c in cat_products)
    results["public_catalog_has_p2"] = any(c.name == p2 for c in cat_products)

    # --- Vendor cannot read another vendor via get_my_products boundary ---
    frappe.set_user(u1)
    from vyapcart.api import get_my_products

    mine = get_my_products()
    results["vendor1_products"] = [p["name"] for p in mine["products"]]

    frappe.set_user("Administrator")
    return results


def cleanup():
    """Public cleanup alias for test data."""
    return _cleanup()


def api_flow():
    """Test the vendor API flow (submit_product / get_my_products) with user context."""
    from vyapcart.api import get_my_products, submit_product

    # Ensure a vendor user exists
    u1 = "vendor1@test.com"
    if not frappe.db.exists("User", u1):
        _ensure_user(u1, ["Vendor"], "Vendor One")
    v1 = frappe.db.get_value("Vyapcart Vendor", {"user": u1})
    if not v1:
        v1 = _make_vendor(u1, "Test Vendor One")

    frappe.set_user(u1)
    res = submit_product(
        product_name="API Product",
        category="Test Cat Electronics",
        mrp=200,
        price=150,
        stock_qty=5,
        images=[{"image": "/files/api.jpg", "is_primary": 1}],
    )
    mine = get_my_products()
    frappe.set_user("Administrator")
    return {
        "submit": res,
        "my_products": [p["name"] for p in mine["products"]],
        "product_in_mine": res["product"] in [p["name"] for p in mine["products"]],
    }
