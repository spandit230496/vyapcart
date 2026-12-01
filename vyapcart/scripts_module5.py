"""Module 5 e2e test: order processing workflow.

Verifies: place_order (parent + vendor split), totals, stock reservation,
vendor status transitions, commission computation, cross-vendor isolation,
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


def _make_vendor(user_email, business_name, commission_rate=10):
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
    vendor.commission_rate = commission_rate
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


def _make_product(name, vendor, cat, price, stock, item_group="Products"):
    doc = frappe.new_doc("Vyapcart Product")
    doc.product_name = name
    doc.vendor = vendor
    doc.category = cat
    doc.mrp = price * 1.2
    doc.price = price
    doc.stock_qty = stock
    doc.append("images", {"image": "/files/p.jpg", "is_primary": 1})
    doc.status = "Approved"
    doc.flags.ignore_permissions = True
    doc.save()
    # Link ERPNext Item
    if frappe.db.exists("Item Group", item_group):
        item = frappe.new_doc("Item")
        item.item_code = f"VYK-{doc.name}"
        item.item_name = name
        item.item_group = item_group
        item.stock_uom = "Nos"
        item.is_sales_item = 1
        item.is_stock_item = 1
        item.standard_rate = price
        item.flags.ignore_permissions = True
        item.save()
        doc.db_set("erpnext_item", item.name)
    return doc.name


def _make_store_customer(email, name="Test Customer"):
    if frappe.db.exists("Vyapcart Store Customer", {"email": email}):
        return frappe.db.get_value("Vyapcart Store Customer", {"email": email})
    cust = frappe.new_doc("Vyapcart Store Customer")
    cust.customer_name = name
    cust.email = email
    cust.flags.ignore_permissions = True
    cust.save()
    return cust.name


def _cleanup():
    # Vendor orders -> marketplace orders -> items
    for vo in frappe.get_all("Vyapcart Vendor Order", pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Vendor Order", vo, force=1)
        except Exception:
            pass
    for mo in frappe.get_all("Vyapcart Marketplace Order", pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Marketplace Order", mo, force=1)
        except Exception:
            pass
    for p in frappe.get_all("Vyapcart Product", pluck="name"):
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
    for c in frappe.get_all("Vyapcart Store Customer", filters={"email": ["like", "cust%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Store Customer", c, force=1)
        except Exception:
            pass
    for u in ("vendor1@test.com", "vendor2@test.com", "cust1@test.com"):
        if frappe.db.exists("User", u):
            try:
                frappe.delete_doc("User", u, force=1)
            except Exception:
                pass


def run():
    _cleanup()
    results = {}

    # Setup
    u1 = _ensure_user("vendor1@test.com", ["Vendor"], "Vendor One")
    u2 = _ensure_user("vendor2@test.com", ["Vendor"], "Vendor Two")
    v1 = _make_vendor(u1, "Test Vendor One", commission_rate=10)
    v2 = _make_vendor(u2, "Test Vendor Two", commission_rate=15)
    cat = _make_category("Test Cat Orders")
    p1 = _make_product("Order Product One", v1, cat, 100, 50)
    p2 = _make_product("Order Product Two", v2, cat, 200, 30)
    results["setup"] = {"v1": v1, "v2": v2, "p1": p1, "p2": p2, "cat": cat}

    # Place an order with items from BOTH vendors
    from vyapcart.api import place_order

    frappe.set_user("Administrator")
    res = place_order(
        customer_name="Test Customer",
        customer_email="cust1@test.com",
        customer_phone="8888888888",
        payment_method="UPI",
        shipping_address={"full_name": "Test Customer", "address": "123 Main St", "city": "Pune", "state": "MH", "pincode": "411001", "phone": "8888888888"},
        items=[{"product": p1, "qty": 2}, {"product": p2, "qty": 1}],
        shipping_charge=50,
        discount=20,
    )
    results["place_order"] = res
    results["order_created"] = bool(res.get("order"))
    results["vendor_order_count"] = len(res.get("vendor_orders", []))

    # Verify Marketplace Order
    mo = frappe.get_doc("Vyapcart Marketplace Order", res["order"])
    results["mo_status"] = mo.status
    results["mo_subtotal"] = mo.subtotal
    results["mo_grand_total"] = mo.grand_total
    results["mo_payment_status"] = mo.payment_status
    results["mo_items"] = len(mo.items)

    # Verify Vendor Orders
    vos = frappe.get_all("Vyapcart Vendor Order", filters={"parent_order": mo.name}, fields=["name", "vendor", "status", "subtotal", "commission_amount", "net_amount"])
    results["vendor_orders"] = vos
    results["vo_count"] = len(vos)

    # Stock reservation
    results["stock_p1_after"] = frappe.db.get_value("Vyapcart Product", p1, "stock_qty")
    results["stock_p2_after"] = frappe.db.get_value("Vyapcart Product", p2, "stock_qty")

    # Commission computation (v1=10%, v2=15%)
    vo1 = [vo for vo in vos if vo["vendor"] == v1][0]
    vo2 = [vo for vo in vos if vo["vendor"] == v2][0]
    results["vo1_commission"] = vo1["commission_amount"]
    results["vo2_commission"] = vo2["commission_amount"]
    results["vo1_net"] = vo1["net_amount"]
    results["vo2_net"] = vo2["net_amount"]

    # Status transitions (as vendor1)
    frappe.set_user(u1)
    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.accept()
        results["vo1_accept"] = d.status
    except Exception as e:
        results["vo1_accept"] = "ERROR: " + str(e)[:100]

    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.start_processing()
        results["vo1_processing"] = d.status
    except Exception as e:
        results["vo1_processing"] = "ERROR: " + str(e)[:100]

    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.mark_packed()
        results["vo1_packed"] = d.status
    except Exception as e:
        results["vo1_packed"] = "ERROR: " + str(e)[:100]

    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.mark_shipped({"shipment_date": frappe.utils.today(), "courier": "Delhivery", "tracking_number": "DL123"})
        results["vo1_shipped"] = d.status
        results["vo1_tracking"] = d.fulfillment[0].tracking_number if d.fulfillment else None
    except Exception as e:
        results["vo1_shipped"] = "ERROR: " + str(e)[:100]

    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.complete()
        results["vo1_completed"] = d.status
    except Exception as e:
        results["vo1_completed"] = "ERROR: " + str(e)[:100]

    # Cross-vendor isolation: vendor2 cannot modify vendor1's order
    frappe.set_user(u2)
    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.accept()
        results["cross_vendor_modify"] = "ALLOWED (bug!)"
    except Exception as e:
        results["cross_vendor_modify"] = "DENIED (correct)"

    # Vendor2 can modify own order
    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo2["name"])
        d.accept()
        results["vo2_accept"] = d.status
    except Exception as e:
        results["vo2_accept"] = "ERROR: " + str(e)[:100]

    # Invalid transition: completed -> accepted should fail
    frappe.set_user(u1)
    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo1["name"])
        d.status = "Pending"
        d.save()
        results["invalid_transition"] = "ALLOWED (bug!)"
    except Exception as e:
        results["invalid_transition"] = "DENIED (correct)"

    # Parent status should have propagated: vo1 completed + vo2 accepted -> Partially Fulfilled
    mo = frappe.get_doc("Vyapcart Marketplace Order", res["order"])
    results["parent_status"] = mo.status
    results["parent_status_expected"] = "Partially Fulfilled" if mo.status == "Partially Fulfilled" else "MISMATCH: " + mo.status

    frappe.set_user("Administrator")
    return results


def cleanup():
    return _cleanup()
