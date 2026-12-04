# Copyright (c) 2026, VyapKart
# License: MIT. See LICENSE
"""Razorpay integration for the VyapKart checkout.

Server-side concerns only: creating a Razorpay Order for the checkout amount,
verifying the payment signature after the client-side Checkout flow, and
handling Razorpay payment webhooks. Keys live on `Vyapkart Settings`.

The client (checkout page) loads Razorpay's checkout.js, calls
`vyapcart.api.create_razorpay_order`, opens the checkout with the returned
`order_id`/`amount`/`key_id`, and on success sends back `razorpay_payment_id`
+ `razorpay_order_id` + `razorpay_signature` to `vyapcart.api.verify_razorpay_payment`.
"""

import hmac
import hashlib
import json

import frappe
from frappe import _

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

RAZORPAY_API = "https://api.razorpay.com/v1"


from frappe.utils.password import get_decrypted_password


def _settings():
    return frappe.get_single("Vyapkart Settings")


def _password_field(fieldname):
    """Read a Password field's real value (not the masked '******')."""
    try:
        return get_decrypted_password("Vyapkart Settings", "Vyapkart Settings", fieldname)
    except Exception:
        return ""


def is_enabled():
    s = _settings()
    return bool(s.get("razorpay_enabled"))


def get_key_id():
    return (_settings().get("razorpay_key_id") or "").strip()


def get_key_secret():
    return (_password_field("razorpay_key_secret") or "").strip()


def _auth():
    return (get_key_id(), get_key_secret())


def create_order(amount_inr, receipt=None, currency="INR"):
    """Create a Razorpay Order (in paise) and return the response dict."""
    if not is_enabled():
        frappe.throw(_("Online payments are not enabled."), frappe.PermissionError)
    if not get_key_id() or not get_key_secret():
        frappe.throw(_("Razorpay is not configured. Contact the administrator."))
    if requests is None:
        frappe.throw(_("requests is not installed."))

    amount_paise = int(round(float(amount_inr) * 100))
    payload = {"amount": amount_paise, "currency": currency, "receipt": receipt or ""}
    try:
        resp = requests.post(
            f"{RAZORPAY_API}/orders",
            auth=_auth(),
            json=payload,
            timeout=15,
        )
    except Exception as e:
        frappe.log_error(f"Razorpay create_order request failed: {e}", "Vyapcart Razorpay")
        frappe.throw(_("Could not reach Razorpay. Please try again."))
    if resp.status_code != 200:
        frappe.log_error(f"Razorpay create_order {resp.status_code}: {resp.text}", "Vyapcart Razorpay")
        frappe.throw(_("Razorpay could not create the order. Please try again."))
    return resp.json()


def verify_signature(order_id, payment_id, signature):
    """Verify the Razorpay payment signature (HMAC-SHA256 with key secret)."""
    secret = get_key_secret()
    if not secret:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def get_payment_status(payment_id):
    """Fetch a payment's real status from Razorpay (authorized/captured/failed).

    The client-supplied signature only proves the payment was created against
    our order — it does NOT prove the money was actually captured. Razorpay
    authorizes first and captures separately; a payment can be 'authorized'
    (money held) or 'failed' (insufficient funds) while still producing a
    signature. Fetching the live status closes the "failed payment still shows
    success" hole.
    """
    if not payment_id:
        return None
    if requests is None:
        return None
    try:
        resp = requests.get(
            f"{RAZORPAY_API}/payments/{payment_id}",
            auth=_auth(),
            timeout=15,
        )
    except Exception as e:
        frappe.log_error(f"Razorpay get_payment_status request failed: {e}", "Vyapcart Razorpay")
        return None
    if resp.status_code != 200:
        frappe.log_error(f"Razorpay get_payment_status {resp.status_code}: {resp.text}", "Vyapcart Razorpay")
        return None
    data = resp.json()
    return {
        "id": data.get("id"),
        "status": data.get("status"),  # authorized | captured | failed | refunded
        "method": data.get("method"),
        "amount": (data.get("amount") or 0) / 100.0,
    }


def verify_webhook_signature(body, signature):
    """Verify a Razorpay webhook signature (HMAC-SHA256 with webhook secret)."""
    secret = (_password_field("razorpay_webhook_secret") or "").strip()
    if not secret:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def parse_webhook(event):
    """Parse a Razorpay webhook event into a normalized dict."""
    entity = event.get("payload", {}).get("payment", {}).get("entity", {})
    if not entity:
        entity = event.get("payload", {}).get("order", {}).get("entity", {})
    return {
        "event": event.get("event"),
        "payment_id": entity.get("id"),
        "order_id": entity.get("order_id"),
        "status": entity.get("status"),
        "amount": (entity.get("amount") or 0) / 100.0,
        "currency": entity.get("currency"),
        "method": entity.get("method"),
    }
