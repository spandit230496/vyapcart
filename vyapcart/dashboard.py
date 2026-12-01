"""Vendor dashboard metrics API for the Vendor Portal workspace.

These endpoints power the Custom HTML Block charts and number cards.
They gracefully return zeros/empty when order/payout data does not yet exist
(Modules 4-6 will populate them), so the dashboard renders correctly today.
"""
import frappe
from frappe import _


def _get_vendor_for_user(user=None):
    """Return the Vyapcart Vendor doc for the current user, or None."""
    user = user or frappe.session.user
    if user == "Administrator":
        # Admins see an aggregate view; return None signals "all vendors"
        return None
    vendor_name = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    return vendor_name


@frappe.whitelist()
def get_vendor_dashboard():
    """Return all vendor dashboard metrics in one payload.

    Metrics: total/pending/processing/completed orders, total sales,
    commission, available earnings, pending payouts, recent orders,
    recent product submissions, product approval status, plus chart series.
    """
    user = frappe.session.user
    is_admin = user == "Administrator" or "Marketplace Admin" in frappe.get_roles() or "System Manager" in frappe.get_roles()

    vendor = _get_vendor_for_user(user)
    if not vendor and not is_admin:
        frappe.throw(_("You are not registered as a vendor."), frappe.PermissionError)

    # ---- Order metrics (populated by Module 4+; safe defaults now) ----
    order_filters = {}
    if vendor and not is_admin:
        order_filters["vendor"] = vendor

    def _count(dt, extra=None):
        f = dict(order_filters)
        if extra:
            f.update(extra)
        return frappe.db.count(dt, filters=f) if f else 0

    # Order statuses (future DocType: Vyapcart Vendor Order)
    order_statuses = ["Draft", "Pending", "Accepted", "Processing", "Packed", "Shipped", "Delivered", "Completed", "Cancelled", "Rejected"]
    orders_by_status = {s: _count("Vyapcart Vendor Order", {"status": s}) if frappe.db.exists("DocType", "Vyapcart Vendor Order") else 0 for s in order_statuses}

    total_orders = sum(orders_by_status.values())
    pending_orders = orders_by_status.get("Pending", 0) + orders_by_status.get("Draft", 0)
    processing_orders = orders_by_status.get("Accepted", 0) + orders_by_status.get("Processing", 0) + orders_by_status.get("Packed", 0) + orders_by_status.get("Shipped", 0)
    completed_orders = orders_by_status.get("Completed", 0) + orders_by_status.get("Delivered", 0)

    # ---- Sales / commission / earnings (payout records) ----
    total_sales = _sum_amount("Vyapcart Vendor Order", "subtotal") if frappe.db.exists("DocType", "Vyapcart Vendor Order") else 0.0
    total_commission = _sum_amount("Vyapcart Vendor Order", "commission_amount") if frappe.db.exists("DocType", "Vyapcart Vendor Order") else 0.0
    available_earnings = total_sales - total_commission
    pending_payout = 0.0
    if frappe.db.exists("DocType", "Vyapcart Vendor Earning"):
        earning_filters = {"type": "Sale", "status": "Posted"}
        if vendor and not is_admin:
            earning_filters["vendor"] = vendor
        sales_net = _sum_amount("Vyapcart Vendor Earning", "net_amount", earning_filters)
        refund_filters = {"type": "Refund Deduction", "status": "Posted"}
        if vendor and not is_admin:
            refund_filters["vendor"] = vendor
        refunds = _sum_amount("Vyapcart Vendor Earning", "net_amount", refund_filters)
        paid = 0.0
        if frappe.db.exists("DocType", "Vyapcart Payout"):
            payout_filters = {"status": "Completed"}
            if vendor and not is_admin:
                payout_filters["vendor"] = vendor
            paid = _sum_amount("Vyapcart Payout", "amount", payout_filters)
        pending_payout = round(float(sales_net) - float(refunds) - float(paid), 2)

    # ---- Product metrics (future DocType: Vyapcart Product) ----
    product_filters = {}
    if vendor and not is_admin:
        product_filters["vendor"] = vendor
    products_total = frappe.db.count("Vyapcart Product", filters=product_filters) if frappe.db.exists("DocType", "Vyapcart Product") else 0
    products_pending = frappe.db.count("Vyapcart Product", filters={**product_filters, "status": "Pending Approval"}) if frappe.db.exists("DocType", "Vyapcart Product") else 0
    products_approved = frappe.db.count("Vyapcart Product", filters={**product_filters, "status": "Approved"}) if frappe.db.exists("DocType", "Vyapcart Product") else 0

    # ---- Charts ----
    sales_trend = _sales_trend(vendor, is_admin)
    order_status_chart = [
        {"label": "Pending", "value": pending_orders, "color": "#f59e0b"},
        {"label": "Processing", "value": processing_orders, "color": "#3b82f6"},
        {"label": "Completed", "value": completed_orders, "color": "#10b981"},
        {"label": "Cancelled", "value": orders_by_status.get("Cancelled", 0), "color": "#ef4444"},
    ]

    return {
        "vendor": vendor,
        "is_admin": is_admin,
        "metrics": {
            "total_orders": total_orders,
            "pending_orders": pending_orders,
            "processing_orders": processing_orders,
            "completed_orders": completed_orders,
            "total_sales": round(total_sales, 2),
            "total_commission": round(total_commission, 2),
            "available_earnings": round(available_earnings, 2),
            "pending_payout": round(pending_payout, 2),
            "products_total": products_total,
            "products_pending": products_pending,
            "products_approved": products_approved,
        },
        "charts": {
            "sales_trend": sales_trend,
            "order_status": order_status_chart,
        },
        "recent_orders": _recent_orders(vendor, is_admin),
    }


def _sum_amount(doctype, field, filters=None):
    """Safely sum a numeric field, returning 0 if no data."""
    if not frappe.db.exists("DocType", doctype):
        return 0.0
    try:
        # Frappe 16 blocks SQL functions in get_value field strings; use raw SQL.
        table = f"`tab{doctype}`"
        where = ""
        if filters:
            conds = []
            for k, v in filters.items():
                if isinstance(v, (list, tuple)):
                    # between
                    conds.append(f"`{k}` BETWEEN {frappe.db.escape(v[0])} AND {frappe.db.escape(v[1])}")
                elif isinstance(v, dict):
                    # {"in": [...]} etc
                    op = list(v.keys())[0]
                    val = v[op]
                    if op.lower() == "in":
                        placeholders = ",".join(frappe.db.escape(x) for x in val)
                        conds.append(f"`{k}` IN ({placeholders})")
                    else:
                        conds.append(f"`{k}` {op} {frappe.db.escape(val)}")
                else:
                    conds.append(f"`{k}` = {frappe.db.escape(v)}")
            where = " WHERE " + " AND ".join(conds)
        rows = frappe.db.sql(f"SELECT COALESCE(SUM(`{field}`),0) FROM {table}{where}", as_list=True)
        return float(rows[0][0]) if rows else 0.0
    except Exception:
        return 0.0


def _sales_trend(vendor, is_admin):
    """Return last 6 months of sales for a bar/line chart."""
    months = []
    from datetime import date
    import calendar

    today = date.today()
    year = today.year
    month = today.month
    for i in range(5, -1, -1):
        m = month - i
        y = year
        while m <= 0:
            m += 12
            y -= 1
        months.append({"year": y, "month": m, "label": calendar.month_abbr[m]})

    if not frappe.db.exists("DocType", "Vyapcart Vendor Order"):
        return [{"label": m["label"], "value": 0} for m in months]

    result = []
    for m in months:
        start = f"{m['year']}-{m['month']:02d}-01"
        end = f"{m['year']}-{m['month']:02d}-{calendar.monthrange(m['year'], m['month'])[1]}"
        where = f"`creation` BETWEEN {frappe.db.escape(start)} AND {frappe.db.escape(end)}"
        if vendor and not is_admin:
            where += f" AND `vendor` = {frappe.db.escape(vendor)}"
        rows = frappe.db.sql(
            f"SELECT COALESCE(SUM(`subtotal`),0) FROM `tabVyapcart Vendor Order` WHERE {where}", as_list=True
        )
        total = float(rows[0][0]) if rows else 0.0
        result.append({"label": m["label"], "value": round(total, 2)})
    return result


def _recent_orders(vendor, is_admin):
    """Return the most recent 5 orders for the vendor (or all if admin)."""
    if not frappe.db.exists("DocType", "Vyapcart Vendor Order"):
        return []
    filters = {}
    if vendor and not is_admin:
        filters["vendor"] = vendor
    try:
        return frappe.get_all(
            "Vyapcart Vendor Order",
            filters=filters,
            fields=["name", "status", "subtotal", "creation"],
            order_by="modified desc",
            limit=5,
        )
    except Exception:
        return []


@frappe.whitelist()
def get_pending_payout():
    """Return the total pending payout for the current vendor (available earnings)."""
    vendor = _get_vendor_for_user()
    if not vendor:
        return {"pending_payout": 0.0}
    if not frappe.db.exists("DocType", "Vyapcart Vendor Earning"):
        return {"pending_payout": 0.0}
    sales = _sum_amount("Vyapcart Vendor Earning", "net_amount", {"vendor": vendor, "type": "Sale", "status": "Posted"})
    refunds = _sum_amount("Vyapcart Vendor Earning", "net_amount", {"vendor": vendor, "type": "Refund Deduction", "status": "Posted"})
    paid = 0.0
    if frappe.db.exists("DocType", "Vyapcart Payout"):
        rows = frappe.db.sql(
            "SELECT COALESCE(SUM(`amount`),0) FROM `tabVyapcart Payout` WHERE `vendor`=%s AND `status`='Completed'",
            (vendor,),
            as_list=True,
        )
        paid = float(rows[0][0]) if rows else 0.0
    return {"pending_payout": round(float(sales) - float(refunds) - float(paid), 2)}
