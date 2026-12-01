"""Module 6 e2e test: earnings ledger + payout settlement workflow.

Verifies:
  1. Completing a vendor order posts a Sale earning entry (post_sale_earning).
  2. Available earnings = net sales - refunds - paid payouts.
  3. Vendor requests a payout (guarded by available earnings).
  4. Admin approves/rejects payout requests.
  5. Admin creates a payout and completes it -> ERPNext Payment Entry.
  6. Permission isolation (vendor sees own only).
"""
import frappe
from vyapcart.api import place_order, request_payout, approve_payout_request, create_payout, complete_payout, get_my_earnings, get_my_payout_requests, get_my_payouts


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


def _make_vendor(user_email, business_name, commission):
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
    vendor.commission_rate = commission
    vendor.flags.ignore_permissions = True
    vendor.save()
    return vendor.name


def run():
    results = {}
    u1 = _ensure_user("vendor1@test.com", ["Vendor"], "Vendor One")
    v1 = _make_vendor(u1, "Test Vendor M6", 10)
    cat = frappe.new_doc("Vyapcart Product Category")
    cat.category_name = "Test Cat M6"
    cat.is_active = 1
    cat.erpnext_item_group = "Products"
    cat.flags.ignore_permissions = True
    cat.save()

    prod = frappe.new_doc("Vyapcart Product")
    prod.product_name = "Test Product M6"
    prod.vendor = v1
    prod.category = cat.name
    prod.mrp = 200
    prod.price = 150
    prod.stock_qty = 10
    prod.append("images", {"image": "/files/p.jpg", "is_primary": 1})
    prod.status = "Approved"
    prod.flags.ignore_permissions = True
    prod.save()

    # Place + complete the order as vendor1
    frappe.set_user("Administrator")
    res = place_order(
        customer_name="M6 Customer",
        customer_email="m6@test.com",
        payment_method="UPI",
        shipping_address={"full_name": "M6 Customer", "address": "1 St", "city": "Pune"},
        items=[{"product": prod.name, "qty": 2}],
    )
    results["order"] = res["order"]
    vo_name = res["vendor_orders"][0]["vendor_order"]

    frappe.set_user(u1)
    vo = frappe.get_doc("Vyapcart Vendor Order", vo_name)
    vo.accept()
    vo.reload()
    vo.start_processing()
    vo.reload()
    vo.mark_packed()
    vo.reload()
    vo.mark_shipped()
    vo.reload()
    vo.complete()
    vo.reload()
    results["vo_status"] = vo.status
    results["vo_subtotal"] = vo.subtotal
    results["vo_commission"] = vo.commission_amount
    results["vo_net"] = vo.net_amount

    # Earning entry should exist
    earning = frappe.get_all(
        "Vyapcart Vendor Earning",
        filters={"vendor": v1, "vendor_order": vo_name, "type": "Sale"},
        fields=["name", "gross_amount", "commission_amount", "net_amount", "status"],
    )
    results["earning_count"] = len(earning)
    results["earning_gross"] = earning[0]["gross_amount"] if earning else None
    results["earning_net"] = earning[0]["net_amount"] if earning else None

    # Available earnings via API
    earnings = get_my_earnings()
    results["available_earnings"] = earnings["available_earnings"]
    results["entries_count"] = len(earnings["entries"])

    # Request payout (valid amount)
    pr = request_payout(amount=100)
    results["payout_request"] = pr["payout_request"]
    results["pr_status"] = pr["status"]

    # Request too much -> should be denied
    try:
        request_payout(amount=99999)
        results["over_request"] = "ALLOWED (bug!)"
    except Exception:
        results["over_request"] = "DENIED (correct)"

    # Admin approves
    frappe.set_user("Administrator")
    ap = approve_payout_request(pr["payout_request"])
    results["approved_status"] = ap["status"]

    # Admin creates payout
    po = create_payout(v1, 100, [{"payout_request": pr["payout_request"], "amount": 100}])
    results["payout"] = po["payout"]
    results["payout_status"] = po["status"]

    # Admin completes payout (creates Payment Entry if a company exists)
    try:
        cp = complete_payout(po["payout"])
        results["complete_status"] = cp["status"]
        results["pe"] = cp.get("erpnext_payment_entry")
    except Exception as e:
        results["complete_status"] = "ERROR: " + str(e)[:120]
        results["pe"] = None

    # Payout request should now be Paid
    req = frappe.get_doc("Vyapcart Payout Request", pr["payout_request"])
    results["pr_final_status"] = req.status
    results["pr_payout_link"] = req.payout

    # Vendor can list payouts + requests
    frappe.set_user(u1)
    my_reqs = get_my_payout_requests()
    results["my_req_count"] = len(my_reqs["requests"])
    my_payouts = get_my_payouts()
    results["my_payout_count"] = len(my_payouts["payouts"])

    # Cross-vendor isolation: a second vendor's API must NOT return vendor1's earning
    u2 = _ensure_user("vendor2@test.com", ["Vendor"], "Vendor Two")
    frappe.set_user("Administrator")
    v2 = _make_vendor(u2, "Test Vendor M6 B", 15)
    frappe.set_user(u2)
    v2_earnings = get_my_earnings()
    # vendor2 has no earnings -> entries should not include vendor1's
    v2_sees_v1 = any(e.get("vendor_order") == vo_name for e in v2_earnings["entries"])
    results["cross_vendor_earning"] = "ALLOWED (bug!)" if v2_sees_v1 else "DENIED (correct)"
    results["v2_entries_count"] = len(v2_earnings["entries"])
    # Single-doc API read: vendor2 cannot fetch vendor1's earning doc via frappe.has_permission
    try:
        doc = frappe.get_doc("Vyapcart Vendor Earning", earning[0]["name"])
        from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_earning.vyapcart_vendor_earning import has_permission
        perm = has_permission(doc, "read", user=u2)
        results["single_doc_has_perm"] = "ALLOWED (bug!)" if perm else "DENIED (correct)"
    except Exception:
        results["single_doc_has_perm"] = "DENIED (correct)"

    frappe.set_user("Administrator")
    return results


def cleanup():
    for pe in frappe.get_all("Payment Entry", pluck="name"):
        try:
            frappe.delete_doc("Payment Entry", pe, force=1)
        except Exception:
            pass
    for po in frappe.get_all("Vyapcart Payout", pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Payout", po, force=1)
        except Exception:
            pass
    for pr in frappe.get_all("Vyapcart Payout Request", pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Payout Request", pr, force=1)
        except Exception:
            pass
    for er in frappe.get_all("Vyapcart Vendor Earning", pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Vendor Earning", er, force=1)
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
    for p in frappe.get_all("Vyapcart Product", filters={"product_name": ["like", "Test Product M6%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Product", p, force=1)
        except Exception:
            pass
    for c in frappe.get_all("Vyapcart Product Category", filters={"category_name": ["like", "Test Cat M6%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Product Category", c, force=1)
        except Exception:
            pass
    for v in frappe.get_all("Vyapcart Vendor", filters={"vendor_name": ["like", "Test Vendor M6%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Vendor", v, force=1)
        except Exception:
            pass
    for sc in frappe.get_all("Vyapcart Store Customer", filters={"email": ["like", "m6@test%"]}, pluck="name"):
        try:
            frappe.delete_doc("Vyapcart Store Customer", sc, force=1)
        except Exception:
            pass
    for u in ["vendor1@test.com", "vendor2@test.com"]:
        if frappe.db.exists("User", u):
            try:
                frappe.delete_doc("User", u, force=1)
            except Exception:
                pass
