# Copyright (c) 2026, VyapKart
# License: MIT. See LICENSE
"""Vyapcart Payment Transaction — a ledger of every customer payment.

Records BOTH successful and failed attempts with their gateway transaction ID,
so the customer-facing "Payments" section can show real history and a refund /
replace can reverse the money back to the customer's account (refunded flag +
refund amount + link to the Return Request).
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime, nowdate


class VyapcartPaymentTransaction(Document):
    def validate(self):
        # A successful online payment must carry the gateway transaction id.
        # Failed / pending attempts are recorded for history and may not have one yet.
        if (
            not self.transaction_id
            and self.gateway
            and self.gateway != "COD"
            and self.payment_status not in ("Failed", "Pending", "Refunded")
        ):
            frappe.throw(_("Transaction ID is required for online payments."))

    def mark_success(self, payment_id=None):
        """Mark this attempt as paid.

        For Online/Razorpay the order is stamped Paid immediately. For COD the
        ledger records the COD charge as Success but the order stays Unpaid
        until delivery (mark_paid_on_delivery flips it later).
        """
        self.payment_status = "Success"
        if payment_id:
            self.transaction_id = payment_id
            self.razorpay_payment_id = payment_id
        self.paid_at = now_datetime()
        self.payment_date = nowdate()
        self.save(ignore_permissions=True)
        if self.marketplace_order:
            order = frappe.db.get_value(
                "Vyapcart Marketplace Order", self.marketplace_order, ["payment_method", "payment_status"], as_dict=True
            )
            # Online = paid now; COD = stays Unpaid until delivery.
            if order and order.payment_method != "COD":
                frappe.db.set_value(
                    "Vyapcart Marketplace Order",
                    self.marketplace_order,
                    {"payment_status": "Paid", "erpnext_payment_entry": ""},
                )
            # Backfill the payment id on the ORDER itself (it is set on the
            # transaction row but was never mirrored onto the order). Callback-created
            # orders previously had `razorpay_payment_id=None` on the order doc even
            # though the payment was captured — breaks refund/return lookups.
            # Only for real Razorpay payments (not COD pseudo-ids like COD-MO-*).
            if self.marketplace_order and self.razorpay_payment_id and not self.razorpay_payment_id.startswith("COD-"):
                frappe.db.set_value(
                    "Vyapcart Marketplace Order",
                    self.marketplace_order,
                    {"razorpay_payment_id": self.razorpay_payment_id},
                )
            return self

    def mark_failed(self, reason=None):
        """Mark this attempt as failed (kept in the ledger for history)."""
        self.payment_status = "Failed"
        if reason:
            self.notes = (self.notes or "") + "\n" + reason
        self.save(ignore_permissions=True)
        if self.marketplace_order:
            frappe.db.set_value("Vyapcart Marketplace Order", self.marketplace_order, "payment_status", "Failed")
        return self

    def mark_refunded(self, refund_amount, refund_request=None):
        """Mark this payment as refunded (money reversed to the customer)."""
        self.refunded = 1
        self.refund_amount = refund_amount or self.amount
        self.refund_request = refund_request or self.refund_request
        self.refunded_at = now_datetime()
        self.payment_status = "Refunded"
        self.save()
        return self


def record_payment(order, customer, method, amount, status="Success",
                   transaction_id=None, gateway=None, razorpay_order_id=None,
                   razorpay_payment_id=None):
    """Create (or update) the Payment Transaction for an order. Idempotent."""
    existing = frappe.db.get_value(
        "Vyapcart Payment Transaction",
        {"marketplace_order": order, "gateway": gateway or method},
        "name",
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Payment Transaction", existing)
    else:
        doc = frappe.new_doc("Vyapcart Payment Transaction")
        doc.customer = customer
        doc.customer_name = frappe.db.get_value("Vyapcart Store Customer", customer, "customer_name")
        doc.marketplace_order = order
        doc.payment_method = method
        doc.gateway = gateway or method
        doc.currency = "INR"

    doc.amount = amount or 0
    doc.flags.ignore_permissions = True
    if status == "Success":
        doc.mark_success(transaction_id or razorpay_payment_id)
    elif status == "Failed":
        doc.mark_failed()
    else:
        doc.payment_status = status
        doc.save(ignore_permissions=True)

    if razorpay_order_id:
        doc.db_set("razorpay_order_id", razorpay_order_id)
    if razorpay_payment_id:
        doc.db_set("razorpay_payment_id", razorpay_payment_id)
    return doc.name
