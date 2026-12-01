"""Module 6b: verify Payment Entry creation on payout completion (with provisioned Company)."""
import frappe
from frappe.utils import today


def _ensure_user(email, roles, full_name):
    if not frappe.db.exists("User", email):
        u = frappe.new_doc("User")
        u.email = email
        u.first_name = full_name
        u.enabled = 1
        u.send_welcome_email = 0
        u.user_type = "System User"
        for r in roles:
            u.append("roles", {"role": r})
        u.flags.ignore_permissions = True
        u.save(ignore_permissions=True)
    return email


def _make_vendor(user_email, name, commission):
    v = frappe.new_doc("Vyapcart Vendor")
    v.vendor_name = name
    v.user = user_email
    v.business_name = name
    v.owner_name = "Test Owner"
    v.email = user_email
    v.phone = "9999999999"
    v.business_type = "Sole Proprietor"
    v.business_address = "Test Address"
    v.status = "Active"
    v.commission_rate = commission
    v.flags.ignore_permissions = True
    v.save(ignore_permissions=True)
    return v.name


def _make_category(name):
    if frappe.db.exists("Vyapcart Product Category", name):
        return name
    c = frappe.new_doc("Vyapcart Product Category")
    c.category_name = name
    c.is_active = 1
    c.flags.ignore_permissions = True
    c.save(ignore_permissions=True)
    return c.name


def _make_product(vendor, name, price, cat, stock=50):
    p = frappe.new_doc("Vyapcart Product")
    p.product_name = name
    p.vendor = vendor
    p.category = cat
    p.mrp = price * 1.2
    p.price = price
    p.stock_qty = stock
    p.append("images", {"image": "/files/p.jpg", "is_primary": 1})
    p.status = "Approved"
    p.flags.ignore_permissions = True
    p.save(ignore_permissions=True)
    return p.name


def _make_customer(user_email, name):
    if not frappe.db.exists("User", user_email):
        u = frappe.new_doc("User")
        u.email = user_email
        u.first_name = name
        u.enabled = 1
        u.send_welcome_email = 0
        u.user_type = "Website User"
        u.append("roles", {"role": "Store Customer"})
        u.flags.ignore_permissions = True
        u.save(ignore_permissions=True)
    if not frappe.db.exists("Vyapcart Store Customer", {"email": user_email}):
        sc = frappe.new_doc("Vyapcart Store Customer")
        sc.customer_name = name
        sc.email = user_email
        sc.user = user_email
        sc.flags.ignore_permissions = True
        sc.save(ignore_permissions=True)
    return frappe.db.get_value("Vyapcart Store Customer", {"email": user_email})


def _provision_company():
    """Create a fully-provisioned Company (chart, warehouses, price list) for the vendor."""
    import importlib
    from datetime import date

    fixtures = importlib.import_module("erpnext.setup.setup_wizard.operations.install_fixtures")
    company = "SO Test Co"
    if not frappe.db.exists("Company", company):
        today = date.today()
        args = frappe._dict({
            "company_name": company,
            "company_abbr": "SOTC",
            "currency": "INR",
            "country": "India",
            "domain": "Distribution",
            "chart_of_accounts": "Standard",
            "fy_start_date": f"{today.year}-04-01",
            "fy_end_date": f"{today.year + 1}-03-31",
        })
        fixtures.install_company(args)
    # Ensure default price list exists
    if not frappe.db.exists("Price List", "Standard Selling"):
        pl = frappe.new_doc("Price List")
        pl.price_list_name = "Standard Selling"
        pl.selling = 1
        pl.flags.ignore_permissions = True
        pl.save(ignore_permissions=True)
    return company


def run():
    results = {}
    prev_user = frappe.session.user
    try:
        frappe.set_user("Administrator")
        company = _provision_company()
        results["company"] = company
        results["company_exists"] = frappe.db.exists("Company", company)

        # Create vendor linked to company
        u1 = _ensure_user("vendor6b@test.com", ["Vendor"], "Vendor Six B")
        v1 = _make_vendor(u1, "Test Vendor M6 B", 10)
        frappe.db.set_value("Vyapcart Vendor", v1, "company", company)
        # Create + link an ERPNext Supplier (real vendors from Module 2 have one)
        if not frappe.db.exists("Supplier", "Test Vendor M6 B"):
            sup = frappe.new_doc("Supplier")
            sup.supplier_name = "Test Vendor M6 B"
            sup.supplier_group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name") or "All Supplier Groups"
            sup.country = "India"
            sup.flags.ignore_permissions = True
            sup.save(ignore_permissions=True)
            frappe.db.set_value("Vyapcart Vendor", v1, "erpnext_supplier", sup.name)
        results["vendor"] = v1
        results["vendor_company"] = frappe.db.get_value("Vyapcart Vendor", v1, "company")
        results["vendor_supplier"] = frappe.db.get_value("Vyapcart Vendor", v1, "erpnext_supplier")

        # Create product + customer + order
        cat = _make_category("Test Cat M6B")
        prod = _make_product(v1, "Test Product M6B", 100, cat, stock=20)
        cust_user = _ensure_user("cust6b@test.com", ["Store Customer"], "Cust Six B")
        sc = _make_customer(cust_user, "Cust Six B")

        # Place order via API (Module 5 proven pattern: as Administrator with customer info)
        from vyapcart.api import place_order
        frappe.set_user("Administrator")
        order = place_order(
            customer_name="Cust Six B",
            customer_email="cust6b@test.com",
            customer_phone="9999999999",
            items=[{"product": prod, "qty": 2}],
            shipping_address={
                "full_name": "Cust Six B", "phone": "9999999999",
                "address": "Test St", "city": "Surat", "state": "Gujarat",
                "pincode": "395001",
            },
            payment_method="UPI",
        )
        results["order"] = order["order"]
        results["order_grand_total"] = order["grand_total"]

        # Vendor walks the full fulfillment chain (Module 5 proven pattern)
        frappe.set_user(u1)
        from vyapcart.api import accept_vendor_order, start_processing_vendor_order, mark_packed_vendor_order, complete_vendor_order
        vo = frappe.db.get_value("Vyapcart Vendor Order", {"parent_order": results["order"]})
        results["vo"] = vo
        accept_vendor_order(vo)
        results["so_after_accept"] = frappe.db.get_value("Vyapcart Vendor Order", vo, "erpnext_sales_order")
        start_processing_vendor_order(vo)
        mark_packed_vendor_order(vo)
        vodoc = frappe.get_doc("Vyapcart Vendor Order", vo)
        vodoc.mark_shipped({"shipment_date": frappe.utils.today(), "courier": "Delhivery", "tracking_number": "DL123"})
        complete_vendor_order(vo)
        results["vo_status"] = frappe.db.get_value("Vyapcart Vendor Order", vo, "status")
        results["vo_net"] = frappe.db.get_value("Vyapcart Vendor Order", vo, "net_amount")

        # Earning should be posted
        earn = frappe.get_all("Vyapcart Vendor Earning", filters={"vendor_order": vo}, fields=["name", "net_amount", "status"])
        results["earning_count"] = len(earn)
        results["earning_net"] = earn[0]["net_amount"] if earn else None

        # Request payout + approve + create payout + complete (Payment Entry!)
        from vyapcart.api import request_payout
        pr = request_payout(amount=results["vo_net"])
        results["payout_request"] = pr["payout_request"]
        results["pr_status"] = pr["status"]

        frappe.set_user("Administrator")
        from vyapcart.api import approve_payout_request, create_payout
        approve_payout_request(results["payout_request"])
        results["pr_approved"] = frappe.db.get_value("Vyapcart Payout Request", results["payout_request"], "status")
        payout = create_payout(vendor=v1, amount=results["vo_net"], payout_requests=[{"payout_request": results["payout_request"], "amount": results["vo_net"]}])
        results["payout"] = payout["payout"]
        results["payout_status"] = payout["status"]

        # Complete payout -> Payment Entry
        from vyapcart.vyapkart_marketplace.doctype.vyapcart_payout.vyapcart_payout import VyapcartPayout
        pdoc = frappe.get_doc("Vyapcart Payout", results["payout"])
        res = pdoc.complete()
        results["complete_status"] = res["status"]
        results["payment_entry"] = res["erpnext_payment_entry"]
        results["pe_exists"] = frappe.db.exists("Payment Entry", results["payment_entry"]) if results["payment_entry"] else False
        results["pr_final"] = frappe.db.get_value("Vyapcart Payout Request", results["payout_request"], "status")
        results["payout_final"] = frappe.db.get_value("Vyapcart Payout", results["payout"], "status")
    finally:
        frappe.set_user(prev_user)
    return results


def cleanup():
    frappe.set_user("Administrator")
    for dt in ["Vyapcart Payout", "Vyapcart Payout Request", "Vyapcart Vendor Earning", "Vyapcart Vendor Order", "Vyapcart Marketplace Order", "Vyapcart Product", "Vyapcart Store Customer"]:
        names = frappe.get_all(dt, pluck="name")
        for n in names:
            try:
                frappe.delete_doc(dt, n, force=True, ignore_permissions=True)
            except Exception:
                pass
    for dt in ["Vyapcart Vendor"]:
        names = frappe.get_all(dt, filters={"vendor_name": ["like", "Test Vendor M6 B%"]}, pluck="name")
        for n in names:
            try:
                frappe.delete_doc(dt, n, force=True, ignore_permissions=True)
            except Exception:
                pass
    # delete test users
    for email in ["vendor6b@test.com", "cust6b@test.com"]:
        if frappe.db.exists("User", email):
            frappe.delete_doc("User", email, force=True, ignore_permissions=True)
    if frappe.db.exists("Vyapcart Product Category", "Test Cat M6B"):
        frappe.delete_doc("Vyapcart Product Category", "Test Cat M6B", force=True, ignore_permissions=True)
    if frappe.db.exists("Supplier", "Test Vendor M6 B"):
        frappe.delete_doc("Supplier", "Test Vendor M6 B", force=True, ignore_permissions=True)
    return {"cleaned": True}
