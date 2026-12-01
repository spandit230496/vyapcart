# Copyright (c) 2026, VyapKart
# For license information, please see license.txt
"""SMS / OTP service for the VyapKart storefront.

Reads configuration from the `Vyapkart Settings` Single DocType and sends
one-time passwords. The actual SMS transport is pluggable: fill the provider
credentials in the settings DocType (API key, sender ID, base URL) and the
`send_sms` call below will use them. In TEST MODE the OTP is logged instead of
sent, so the flow can be developed end-to-end before real credentials exist.

The OTP itself is stored in `frappe.cache` with a TTL (never in the database),
keyed by the normalized mobile number.
"""

import random

import frappe

# Cache key prefix + TTLs (seconds). The TTL is the OTP validity window.
_OTP_CACHE_PREFIX = "vyapcart:otp"
_OTP_SENT_PREFIX = "vyapcart:otp_sent"


def _get_settings():
    """Return the SMS settings as a dict (never None — Single always exists)."""
    return frappe.get_cached_doc("Vyapkart Settings")


def normalize_phone(phone):
    """Normalize an Indian mobile to a bare 10-digit string.

    Accepts 10 digits, +91-prefixed, or spaces/dashes. Returns None if invalid
    (not a valid Indian mobile: starts with 6-9 and is exactly 10 digits).
    """
    import re

    digits = re.sub(r"\D", "", (phone or "").strip())
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if re.fullmatch(r"[6-9]\d{9}", digits):
        return digits
    return None


def _otp_cache_key(phone):
    return f"{_OTP_CACHE_PREFIX}:{phone}"


def _sent_cache_key(phone):
    return f"{_OTP_SENT_PREFIX}:{phone}"


def _now():
    import time

    return time.time()


def generate_otp(phone, length=None):
    """Generate + cache an OTP for a phone number. Returns (otp, expiry_seconds).

    NOTE: `frappe.cache.set_value(key, val, ttl)` is BROKEN in Frappe 16.61 —
    keys set WITH a TTL are stored under a `user:<ttl>:`-prefixed key and are
    NEVER readable via `get_value` (returns None). So we store a JSON blob
    WITHOUT a TTL and enforce expiry ourselves with `expires_at`.
    """
    import json

    settings = _get_settings()
    length = int(length or settings.get("otp_length") or 6)
    expiry_minutes = int(settings.get("otp_expiry_minutes") or 5)
    otp = "".join([str(random.randint(0, 9)) for _ in range(length)])
    blob = json.dumps({"otp": otp, "expires_at": _now() + expiry_minutes * 60, "attempts": 0})
    frappe.cache.set_value(_otp_cache_key(phone), blob)
    return otp, expiry_minutes * 60


def verify_otp(phone, otp, consume=True):
    """Verify a submitted OTP against the cached value.

    Returns True if valid; when `consume` is True a successful match invalidates
    the cached OTP (one-time use). An incorrect attempt increments a failed-attempt
    counter; when it exceeds `max_attempts` the cached OTP is invalidated.
    """
    import json

    settings = _get_settings()
    max_attempts = int(settings.get("max_attempts") or 5)
    key = _otp_cache_key(phone)
    raw = frappe.cache.get_value(key)

    # No OTP issued / already consumed / expired
    if not raw:
        return False
    try:
        blob = json.loads(raw)
    except (TypeError, ValueError):
        return False

    if _now() > float(blob.get("expires_at", 0)):
        frappe.cache.delete_value(key)
        return False

    if str(otp).strip() == str(blob.get("otp")):
        if consume:
            frappe.cache.delete_value(key)
        return True

    # Wrong OTP — track attempts
    attempts = int(blob.get("attempts") or 0) + 1
    blob["attempts"] = attempts
    frappe.cache.set_value(key, json.dumps(blob))
    if attempts >= max_attempts:
        frappe.cache.delete_value(key)
    return False


def _attempts_cache_key(phone):
    return f"{_OTP_CACHE_PREFIX}:attempts:{phone}"


def can_resend(phone):
    """True when the cooldown has elapsed since the last OTP send for this phone."""
    settings = _get_settings()
    cooldown = int(settings.get("resend_cooldown_seconds") or 30)
    last_sent = frappe.cache.get_value(_sent_cache_key(phone))
    if not last_sent:
        return True
    try:
        return (_now() - float(last_sent)) >= cooldown
    except (TypeError, ValueError):
        return True


def mark_sent(phone):
    """Record that an OTP was just sent (for resend cooldown). No TTL — see generate_otp note."""
    frappe.cache.set_value(_sent_cache_key(phone), str(_now()))


def send_otp_sms(phone, otp):
    """Send the OTP SMS via the configured provider, or log it in test mode.

    Returns a dict: {"sent": bool, "test": bool, "message": str}. When the
    provider is not configured (no API key / base URL) this returns sent=False
    so callers can surface a friendly error instead of silently failing.
    """
    settings = _get_settings()
    template = settings.get("otp_template") or "Your VyapKart OTP is {otp}. It is valid for {minutes} minutes."
    minutes = int(settings.get("otp_expiry_minutes") or 5)
    message = template.replace("{otp}", otp).replace("{minutes}", str(minutes))

    test_mode = bool(settings.get("test_mode"))
    if test_mode:
        frappe.log_error(
            title="Vyapcart OTP (TEST MODE)",
            message=f"OTP for {phone}: {otp} — SMS: {message}",
        )
        return {"sent": True, "test": True, "message": "OTP generated (test mode, see server log)."}

    api_key = (settings.get("api_key") or "").strip()
    base_url = (settings.get("base_url") or "").strip()
    sender_id = (settings.get("sender_id") or "").strip()
    if not api_key or not base_url or not sender_id:
        return {
            "sent": False,
            "test": False,
            "message": "SMS provider not configured. Fill Vyapkart Settings (API key, base URL, sender ID) or enable Test Mode.",
        }

    # Pluggable transport — swap this block when the provider's exact API shape
    # is known. The generic shape below POSTs JSON to `{base_url}` with the
    # credentials in the Authorization header.
    import json

    import requests

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "to": phone,
        "from": sender_id,
        "message": message,
        "sender_id": sender_id,
    }
    try:
        resp = requests.post(base_url, json=payload, headers=headers, timeout=10)
        resp.raise_for_status()
        return {"sent": True, "test": False, "message": "OTP sent."}
    except Exception as e:  # noqa: BLE001
        frappe.log_error(
            title="Vyapcart OTP send failed",
            message=f"{phone}: {e}",
        )
        return {"sent": False, "test": False, "message": f"Failed to send SMS: {e}"}


# Convenience used by tests / dev — not a whitelisted endpoint.
def get_cached_otp(phone):
    return frappe.cache.get_value(_otp_cache_key(phone))
