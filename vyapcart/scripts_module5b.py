"""Module 5b: verify ERPNext Sales Order creation for a vendor order.

Creates a fully-provisioned Company (via the ERPNext setup path), links it to
a test vendor, then verifies accept() creates a Sales Order with items.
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
    existing = frappe.db.get_value("Vyapcart Vendor", {"email": user_email}, "name")
    if existing:
        return existing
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
    vendor.commission_rate = 10
    vendor.flags.ignore_permissions = True
    vendor.save()
    return vendor.name


def _make_category(cat_name):
    if frappe.db.exists("Vyapcart Product Category", cat_name):
        return cat_name
    cat = frappe.new_doc("Vyapcart Product Category")
    cat.category_name = cat_name
    cat.is_active = 1
    cat.erpnext_item_group = "Products"
    cat.flags.ignore_permissions = True
    cat.save()
    return cat.name


def _make_product(name, vendor, cat, price, stock):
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
    if frappe.db.exists("Item Group", "Products"):
        item = frappe.new_doc("Item")
        item.item_code = f"VYK-{doc.name}"
        item.item_name = name
        item.item_group = "Products"
        item.stock_uom = "Nos"
        item.is_sales_item = 1
        item.is_stock_item = 1
        item.standard_rate = price
        item.flags.ignore_permissions = True
        item.save()
        doc.db_set("erpnext_item", item.name)
    return doc.name


def _make_company(name="SO Test Co"):
    """Create a fully-provisioned Company via the ERPNext setup path."""
    import importlib

    fixtures = importlib.import_module("erpnext.setup.setup_wizard.operations.install_fixtures")
    if not frappe.db.exists("Company", name):
        from datetime import date

        today = date.today()
        args = frappe._dict({
            "company_name": name,
            "company_abbr": "SOTC",
            "currency": "INR",
            "country": "India",
            "domain": "Distribution",
            "chart_of_accounts": "Standard",
            "fy_start_date": f"{today.year}-04-01",
            "fy_end_date": f"{today.year + 1}-03-31",
        })
        fixtures.install_company(args)
    return name


def run():
    results = {}
    u1 = _ensure_user("vendor1@test.com", ["Vendor"], "Vendor One")
    v1 = _make_vendor(u1, "Test Vendor SO")
    cat = _make_category("Test Cat SO")
    p1 = _make_product("SO Product", v1, cat, 100, 50)

    # Create a provisioned company and link to vendor
    company = _make_company()
    frappe.db.set_value("Vyapcart Vendor", v1, "company", company)
    results["company"] = company
    results["company_exists"] = bool(frappe.db.exists("Company", company))
    results["accounts_exist"] = bool(frappe.db.exists("Account", {"company": company, "account_type": "Receivable"}))
    results["warehouse_exists"] = bool(frappe.db.exists("Warehouse", {"company": company}))
    results["price_list_exists"] = bool(frappe.db.exists("Price List", "Standard Selling"))

    # Place order
    from vyapcart.api import place_order

    frappe.set_user("Administrator")
    res = place_order(
        customer_name="SO Customer",
        customer_email="cust_so@test.com",
        payment_method="UPI",
        shipping_address={"full_name": "SO Customer", "address": "1 St", "city": "Pune"},
        items=[{"product": p1, "qty": 2}],
    )
    results["order"] = res["order"]
    results["vendor_orders"] = res["vendor_orders"]

    # Accept as vendor -> should create Sales Order
    frappe.set_user(u1)
    vo_name = res["vendor_orders"][0]["vendor_order"]
    try:
        d = frappe.get_doc("Vyapcart Vendor Order", vo_name)
        res2 = d.accept()
        results["accept"] = res2
        results["sales_order_created"] = bool(res2.get("erpnext_sales_order"))
        so_name = res2.get("erpnext_sales_order")
        if so_name and frappe.db.exists("Sales Order", so_name):
            so = frappe.get_doc("Sales Order", so_name)
            results["so_status"] = so.status
            results["so_company"] = so.company
            results["so_customer"] = so.customer
            results["so_items"] = len(so.items)
            results["so_qty"] = so.items[0].qty if so.items else None
            results["so_rate"] = so.items[0].rate if so.items else None
    except Exception as e:
        results["accept"] = "ERROR: " + str(e)[:200]

    frappe.set_user("Administrator")
    return results


def cleanup():
    # Delete sales orders, vendor orders, marketplace orders, products, items, vendor, company
    for so in frappe.get_all("Sales Order", filters={"company": ["like", "SO Test%"]}, pluck="name"):
        try:
            frappe.delete_doc("Sales Order", so, force=1)
        except Exception:
            pass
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
    for cat in frappe.get_all("Vyapcart Product Category", filters={"category_name": ["like", "Test Cat SO%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Product Category", cat, force=1)
        except Exception:
            pass
    for v in frappe.get_all("Vyapcart Vendor", filters={"vendor_name": ["like", "Test Vendor SO%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Vendor", v, force=1)
        except Exception:
            pass
    for c in frappe.get_all("Vyapcart Store Customer", filters={"email": ["like", "cust_so%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Store Customer", c, force=1)
        except Exception:
            pass
    for co in frappe.get_all("Company", filters={"company_name": ["like", "SO Test%"]}, pluck="name"):
        try:
            frappe.delete_doc("Company", co, force=1)
        except Exception:
            pass
    if frappe.db.exists("User", "vendor1@test.com"):
        try:
            frappe.delete_doc("User", "vendor1@test.com", force=1)
        except Exception:
            pass
