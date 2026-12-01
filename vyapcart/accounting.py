# Copyright (c) 2026, VyapKart
# License: MIT. See LICENSE
"""ERPNext accounting wiring for the VyapKart marketplace.

Centralises creation of ERPNext documents for marketplace transactions so the
storefront / Desk flows stay decoupled from ERPNext internals:

- Sales Invoice + Payment Entry  -> customer payment (Marketplace Order)
- Journal Entry                  -> commission (Vendor Earning / Vendor Order)
- Credit Note (Sales Return)     -> return / refund (Return Request)
- Payment Entry                  -> vendor payout (Payout, already wired)

All creation runs as Administrator (Vendor role lacks ERPNext read perms) and
is idempotent (each doc is created at most once, guarded by the snapshot link).
"""

import frappe
from frappe import _


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run_as_admin(fn, *args, **kwargs):
    prev = frappe.session.user
    try:
        frappe.set_user("Administrator")
        return fn(*args, **kwargs)
    finally:
        frappe.set_user(prev)


def _company_for_vendor(vendor):
    """Resolve the per-vendor ERPNext Company (vendor -> application -> first)."""
    if vendor:
        v = frappe.get_doc("Vyapcart Vendor", vendor)
        if getattr(v, "company", None):
            return v.company
        if v.application:
            c = frappe.db.get_value("Vyapcart Vendor Application", v.application, "company")
            if c:
                return c
    companies = frappe.get_all("Company", pluck="name", limit=1)
    return companies[0] if companies else None


def _default_warehouse(company):
    wh = frappe.db.get_value("Company", company, "default_warehouse")
    if wh and frappe.db.exists("Warehouse", wh):
        return wh
    ws = frappe.get_all("Warehouse", filters={"company": company}, pluck="name", limit=1)
    return ws[0] if ws else None


def _default_income_account(company):
    acc = frappe.db.get_value("Company", company, "default_income_account")
    if acc and frappe.db.exists("Account", acc):
        return acc
    accts = frappe.get_all("Account", filters={"company": company, "account_type": "Income"}, pluck="name", limit=1)
    return accts[0] if accts else None


def _default_expense_account(company):
    acc = frappe.db.get_value("Company", company, "default_expense_account")
    if acc and frappe.db.exists("Account", acc):
        return acc
    accts = frappe.get_all("Account", filters={"company": company, "account_type": "Cost of Goods Sold"}, pluck="name", limit=1)
    return accts[0] if accts else None


def _default_cost_center(company):
    ccs = frappe.get_all("Cost Center", filters={"company": company, "is_group": 0}, pluck="name", limit=1)
    return ccs[0] if ccs else None


def _default_cash_account(company):
    acc = frappe.db.get_value("Company", company, "default_cash_account")
    if acc and frappe.db.exists("Account", acc):
        return acc
    accts = frappe.get_all("Account", filters={"company": company, "account_type": "Cash"}, pluck="name", limit=1)
    return accts[0] if accts else None


def _default_payable_account(company):
    acc = frappe.db.get_value("Company", company, "default_payable_account")
    if acc and frappe.db.exists("Account", acc):
        return acc
    accts = frappe.get_all("Account", filters={"company": company, "account_type": "Payable"}, pluck="name", limit=1)
    return accts[0] if accts else None


def _default_receivable_account(company):
    acc = frappe.db.get_value("Company", company, "default_receivable_account")
    if acc and frappe.db.exists("Account", acc):
        return acc
    accts = frappe.get_all("Account", filters={"company": company, "account_type": "Receivable"}, pluck="name", limit=1)
    return accts[0] if accts else None


def _get_currency(company):
    return frappe.db.get_value("Company", company, "default_currency") or "INR"


def _get_uom():
    uoms = frappe.get_all("UOM", pluck="name", limit=1)
    return uoms[0] if uoms else "Nos"


def _get_price_list(company):
    pls = frappe.get_all("Price List", filters={"enabled": 1, "selling": 1}, pluck="name", limit=1)
    if pls:
        return pls[0]
    pls = frappe.get_all("Price List", filters={"enabled": 1}, pluck="name", limit=1)
    return pls[0] if pls else None


def _ensure_customer(store_customer):
    """Create / link an ERPNext Customer for a Store Customer. Returns name."""
    if not store_customer:
        customers = frappe.get_all("Customer", pluck="name", limit=1)
        return customers[0] if customers else None
    existing = frappe.db.get_value("Vyapcart Store Customer", store_customer, "erpnext_customer")
    if existing and frappe.db.exists("Customer", existing):
        return existing
    sc = frappe.get_doc("Vyapcart Store Customer", store_customer)
    if not frappe.db.exists("Customer Group", "Individual"):
        cg = frappe.new_doc("Customer Group")
        cg.customer_group_name = "Individual"
        cg.flags.ignore_permissions = True
        cg.save()
    cust = frappe.new_doc("Customer")
    cust.customer_name = sc.customer_name or sc.email or "Store Customer"
    cust.customer_type = "Individual"
    cust.customer_group = "Individual"
    cust.flags.ignore_permissions = True
    cust.save()
    frappe.db.set_value("Vyapcart Store Customer", store_customer, "erpnext_customer", cust.name)
    return cust.name


def _supplier_for_vendor(vendor):
    if vendor:
        v = frappe.get_doc("Vyapcart Vendor", vendor)
        if getattr(v, "erpnext_supplier", None):
            return v.erpnext_supplier
        if v.application:
            s = frappe.db.get_value("Vyapcart Vendor Application", v.application, "erpnext_supplier")
            if s:
                return s
    return None


# ---------------------------------------------------------------------------
# 1. Customer payment -> Sales Invoice (+ optional Payment Entry)
# ---------------------------------------------------------------------------

def create_sales_invoice_for_order(order):
    """Create an ERPNext Sales Invoice for a Marketplace Order.

    Idempotent: returns the existing Sales Invoice if already created.
    The order may span multiple vendors; the invoice is created against the
    first vendor's Company (a per-vendor invoice is created for each vendor
    order separately in `create_sales_invoice_for_vendor_order`).
    """
    if order.get("erpnext_sales_invoice") and frappe.db.exists("Sales Invoice", order.erpnext_sales_invoice):
        return order.erpnext_sales_invoice
    order_doc = order if order.doctype == "Vyapcart Marketplace Order" else frappe.get_doc("Vyapcart Marketplace Order", order)
    company = _company_for_vendor(order_doc.customer and None)  # marketplace company — use first
    if not company:
        return None
    customer = _ensure_customer(order_doc.customer)
    try:
        return _run_as_admin(_create_si, order_doc, company, customer)
    except Exception as e:
        frappe.log_error(f"Sales Invoice creation failed for {order_doc.name}: {e}", "Vyapcart Accounting")
        return None


def _create_si(order_doc, company, customer):
    si = frappe.new_doc("Sales Invoice")
    si.company = company
    si.customer = customer
    si.posting_date = frappe.utils.today()
    si.currency = _get_currency(company)
    si.conversion_rate = 1.0
    si.set_posting_time = 1
    si.due_date = frappe.utils.today()
    si.update_stock = 0
    si.price_list_currency = si.currency
    si.plc_conversion_rate = 1.0
    si.set_warehouse = _default_warehouse(company)
    pl = _get_price_list(company)
    if pl:
        si.selling_price_list = pl
    for item in order_doc.items:
        si.append(
            "items",
            {
                "item_code": item.get("erpnext_item") or item.product,
                "item_name": item.item_name or item.product,
                "description": item.item_name or item.product,
                "qty": item.qty,
                "rate": item.rate,
                "uom": _get_uom(),
                "conversion_factor": 1.0,
                "warehouse": _default_warehouse(company),
                "income_account": _default_income_account(company),
                "expense_account": _default_expense_account(company),
                "cost_center": _default_cost_center(company),
            },
        )
    si.flags.ignore_permissions = True
    si.save()
    return si.name


def create_payment_entry_for_order(order):
    """Create an ERPNext Payment Entry for a Marketplace Order payment (COD/UPI/Card/Online).

    Idempotent: returns the existing Payment Entry if already created.
    """
    if order.get("erpnext_payment_entry") and frappe.db.exists("Payment Entry", order.erpnext_payment_entry):
        return order.erpnext_payment_entry
    order_doc = order if order.doctype == "Vyapcart Marketplace Order" else frappe.get_doc("Vyapcart Marketplace Order", order)
    company = _company_for_vendor(order_doc.customer and None)
    if not company:
        return None
    customer = _ensure_customer(order_doc.customer)
    try:
        return _run_as_admin(_create_pe, order_doc, company, customer)
    except Exception as e:
        frappe.log_error(f"Payment Entry creation failed for {order_doc.name}: {e}", "Vyapcart Accounting")
        return None


def _create_pe(order_doc, company, customer):
    pe = frappe.new_doc("Payment Entry")
    pe.payment_type = "Receive"
    pe.company = company
    pe.posting_date = frappe.utils.today()
    # For "Receive", ERPNext treats paid_from as the party account (receivable
    # for a Customer) and paid_to as the cash/bank account.
    pe.paid_from = _default_receivable_account(company) or _default_cash_account(company)
    pe.paid_to = _default_cash_account(company)
    pe.paid_amount = order_doc.grand_total or 0
    pe.received_amount = order_doc.grand_total or 0
    pe.party_type = "Customer"
    pe.party = customer
    pe.reference_doctype = "Sales Invoice"
    si = order_doc.get("erpnext_sales_invoice") or create_sales_invoice_for_order(order_doc)
    if si:
        # Populate the references child table with the allocated amount so the
        # payment fully settles the Sales Invoice.
        try:
            si_doc = frappe.get_doc("Sales Invoice", si)
            outstanding = float(si_doc.outstanding_amount or si_doc.grand_total or 0)
            alloc = float(order_doc.grand_total or 0)
            pe.append(
                "references",
                {
                    "reference_doctype": "Sales Invoice",
                    "reference_name": si,
                    "total_amount": float(si_doc.grand_total or 0),
                    "outstanding_amount": outstanding,
                    "allocated_amount": min(alloc, outstanding) if outstanding else alloc,
                    "account": _default_receivable_account(company) or _default_cash_account(company),
                },
            )
        except Exception as e:
            frappe.log_error(f"reference append failed for {si}: {e}", "Vyapcart Accounting")
    pe.flags.ignore_permissions = True
    pe.save()
    return pe.name


# ---------------------------------------------------------------------------
# 2. Commission -> Journal Entry
# ---------------------------------------------------------------------------

def create_commission_journal_entry(vendor_order, earning=None):
    """Post a vendor order's commission to ERPNext via a Journal Entry.

    Debits the commission expense (marketplace's cost of sale) and credits a
    commission payable account. Idempotent.
    """
    if vendor_order.get("erpnext_journal_entry") and frappe.db.exists("Journal Entry", vendor_order.erpnext_journal_entry):
        return vendor_order.erpnext_journal_entry
    vo = vendor_order if vendor_order.doctype == "Vyapcart Vendor Order" else frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    commission = vo.commission_amount or 0
    if commission <= 0:
        return None
    company = _company_for_vendor(vo.vendor)
    if not company:
        return None
    try:
        return _run_as_admin(_create_je, vo, company, commission)
    except Exception as e:
        frappe.log_error(f"Commission Journal Entry failed for {vo.name}: {e}", "Vyapcart Accounting")
        return None


def _create_je(vo, company, commission):
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.company = company
    je.posting_date = frappe.utils.today()
    je.remark = f"Commission for {vo.name}"

    expense_account = _default_expense_account(company) or _default_income_account(company)
    # Credit the vendor's payable account (Creditors) so the commission is owed
    # to the vendor; Party Type/Party are required for Payable/Receivable accounts.
    payable = _default_payable_account(company) or _commission_payable_account(company)
    supplier = _supplier_for_vendor(vo.vendor)

    je.append(
        "accounts",
        {
            "account": expense_account,
            "debit_in_account_currency": commission,
            "credit_in_account_currency": 0,
            "cost_center": _default_cost_center(company),
        },
    )
    row = {
        "account": payable,
        "debit_in_account_currency": 0,
        "credit_in_account_currency": commission,
    }
    if supplier:
        row["party_type"] = "Supplier"
        row["party"] = supplier
    je.append("accounts", row)
    je.flags.ignore_permissions = True
    je.save()
    return je.name


def _commission_payable_account(company):
    """Find or create a 'Commission Payable' liability account."""
    name = f"Commission Payable - {company}"
    if frappe.db.exists("Account", name):
        return name
    parent = frappe.db.get_value("Account", {"company": company, "account_type": "Payable", "is_group": 0}, "name")
    if not parent:
        parent = frappe.db.get_value("Account", {"company": company, "is_group": 0, "account_type": "Liability"}, "name")
    try:
        acc = frappe.new_doc("Account")
        acc.account_name = "Commission Payable"
        acc.company = company
        acc.parent_account = parent
        acc.account_type = "Liability"
        acc.flags.ignore_permissions = True
        acc.save()
        return acc.name
    except Exception:
        return parent


# ---------------------------------------------------------------------------
# 3. Return / Refund -> Credit Note (Sales Return)
# ---------------------------------------------------------------------------

def create_credit_note_for_return(request):
    """Create an ERPNext Credit Note (Sales Return) for an approved Return Request.

    Idempotent: returns the existing Credit Note if already created.
    """
    if request.get("erpnext_credit_note") and frappe.db.exists("Sales Invoice", request.erpnext_credit_note):
        return request.erpnext_credit_note
    req = request if request.doctype == "Vyapcart Return Request" else frappe.get_doc("Vyapcart Return Request", request)
    company = _company_for_vendor(req.customer and None)
    if not company:
        return None
    customer = _ensure_customer(req.customer)
    order = frappe.get_doc("Vyapcart Marketplace Order", req.order) if req.order else None
    try:
        return _run_as_admin(_create_cn, req, company, customer, order)
    except Exception as e:
        frappe.log_error(f"Credit Note creation failed for {req.name}: {e}", "Vyapcart Accounting")
        return None


def _create_cn(req, company, customer, order):
    cn = frappe.new_doc("Sales Invoice")
    cn.is_return = 1
    cn.return_against = order.get("erpnext_sales_invoice") if order and order.get("erpnext_sales_invoice") else None
    cn.company = company
    cn.customer = customer
    cn.posting_date = frappe.utils.today()
    cn.currency = _get_currency(company)
    cn.conversion_rate = 1.0
    cn.set_posting_time = 1
    cn.due_date = frappe.utils.today()
    cn.update_stock = 0
    cn.price_list_currency = cn.currency
    cn.plc_conversion_rate = 1.0
    cn.set_warehouse = _default_warehouse(company)
    pl = _get_price_list(company)
    if pl:
        cn.selling_price_list = pl
    for item in req.items:
        cn.append(
            "items",
            {
                "item_code": item.get("erpnext_item") or item.product,
                "item_name": item.item_name or item.product,
                "description": item.item_name or item.product,
                "qty": -abs(item.qty or 1),
                "rate": item.rate or 0,
                "uom": _get_uom(),
                "conversion_factor": 1.0,
                "warehouse": _default_warehouse(company),
                "income_account": _default_income_account(company),
                "expense_account": _default_expense_account(company),
                "cost_center": _default_cost_center(company),
            },
        )
    cn.flags.ignore_permissions = True
    cn.save()
    return cn.name


# ---------------------------------------------------------------------------
# Public orchestration (called from DocType controllers / api.py)
# ---------------------------------------------------------------------------

def post_order_accounting(order):
    """Create Sales Invoice for a Marketplace Order (called on order creation)."""
    if not order:
        return
    si = create_sales_invoice_for_order(order)
    if si and not order.get("accounting_posted"):
        frappe.db.set_value("Vyapcart Marketplace Order", order.name, "erpnext_sales_invoice", si)
        frappe.db.set_value("Vyapcart Marketplace Order", order.name, "accounting_posted", 1)


def post_payment_accounting(order):
    """Create Payment Entry once an order is marked Paid."""
    if not order:
        return
    if order.get("payment_status") != "Paid":
        return
    pe = create_payment_entry_for_order(order)
    if pe:
        frappe.db.set_value("Vyapcart Marketplace Order", order.name, "erpnext_payment_entry", pe)


def post_commission_accounting(vendor_order):
    """Create a Journal Entry for a completed vendor order's commission."""
    if not vendor_order:
        return
    je = create_commission_journal_entry(vendor_order)
    if je:
        frappe.db.set_value("Vyapcart Vendor Order", vendor_order.name, "erpnext_journal_entry", je)


def post_refund_accounting(request):
    """Create a Credit Note for an approved / completed Return Request."""
    if not request:
        return
    cn = create_credit_note_for_return(request)
    if cn:
        frappe.db.set_value("Vyapcart Return Request", request.name, "erpnext_credit_note", cn)
        frappe.db.set_value("Vyapcart Return Request", request.name, "accounting_posted", 1)
