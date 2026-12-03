"""Reusable order identifier generator for the MrsDeal marketplace.

Every marketplace order gets two identifiers:

1. ``order_uuid`` — a UUID v4 string, used as the internal ID for database
   relationships, APIs and integrations.
2. ``public_order_number`` — a human-readable, structured order number of the
   form ``STATECODE-YY-PINCODE-SERIAL`` (e.g. ``19-26-768001-000001``).

The public order number is generated atomically: the sequence row is locked
with ``SELECT ... FOR UPDATE``, incremented and committed in the same
transaction as the order creation, so concurrent order creation never produces
a duplicate serial. The sequence resets automatically when the year changes
(sequence rows are keyed by year, so a new year starts a fresh row at 1).
"""

import uuid
from datetime import datetime

import frappe


def generate_uuid() -> str:
    """Return a fresh UUID v4 string (RFC 4122)."""
    return str(uuid.uuid4())


def normalize_state(state: str) -> str:
    """Normalize a state string to a canonical lookup key.

    Handles the common variants seen in address data: full names
    (``Odisha``), title case, and common abbreviations (``S`` -> Odisha is NOT
    mapped here — only exact/aliased full names are). Returns the trimmed,
    title-cased state name.
    """
    if not state:
        return ""
    s = str(state).strip().title()
    # Common aliases (short forms used in some address books).
    aliases = {
        "Orissa": "Odisha",
        "J&K": "Jammu And Kashmir",
        "Jammu & Kashmir": "Jammu And Kashmir",
        "Nct Of Delhi": "Delhi",
        "Nct Delhi": "Delhi",
        "Ap": "Andhra Pradesh",
        "Tn": "Tamil Nadu",
        "Karnataka": "Karnataka",
        "Mh": "Maharashtra",
        "Wb": "West Bengal",
        "Gj": "Gujarat",
        "Rj": "Rajasthan",
        "Up": "Uttar Pradesh",
        "Mp": "Madhya Pradesh",
        "Bihar": "Bihar",
        "Punjab": "Punjab",
        "Kerala": "Kerala",
        "Haryana": "Haryana",
        "Telangana": "Telangana",
    }
    return aliases.get(s, s)


def get_state_code(state: str) -> str:
    """Resolve a state name to its two-digit numeric code (01-36).

    Reads from the centralized ``State Code`` DocType. Returns the code, or
    raises if the state is not mapped (so callers can fall back to a safe
    default or surface a validation error).
    """
    normalized = normalize_state(state)
    if not normalized:
        return ""
    row = frappe.db.get_value(
        "State Code", {"state_name": normalized}, "state_code"
    )
    if row:
        return str(row).zfill(2)
    # Case-insensitive fallback.
    row = frappe.db.get_value(
        "State Code",
        {"state_name": ["like", normalized]},
        "state_code",
    )
    if row:
        return str(row).zfill(2)
    return ""


def normalize_pincode(pincode: str) -> str:
    """Return a 6-digit pincode, or '' if not parseable."""
    if not pincode:
        return ""
    digits = "".join(ch for ch in str(pincode) if ch.isdigit())
    return digits.zfill(6) if digits else ""


def get_sequence_row(state_code: str, year: str, pincode: str, for_update: bool = True):
    """Fetch (or create) the Order Sequence row for (state, year, pincode).

    When ``for_update`` is True, issues ``SELECT ... FOR UPDATE`` so the caller
    holds a row lock until the transaction commits/rolls back — preventing
    duplicate serials under concurrency. The row is auto-created with
    ``last_serial = 0`` if it doesn't exist yet (year change -> new row -> the
    serial effectively restarts at 1).
    """
    where = "state_code=%s AND year=%s AND pincode=%s"
    lock = " FOR UPDATE" if for_update else ""
    row = frappe.db.sql(
        "SELECT name, last_serial FROM `tabOrder Sequence` WHERE "
        + where
        + lock,
        (state_code, year, pincode),
        as_dict=True,
    )
    if row:
        return row[0]
    # No row yet: create it (still inside the transaction). Use a plain insert
    # with the composite unique index guarding against a concurrent race.
    seq = frappe.new_doc("Order Sequence")
    seq.state_code = state_code
    seq.year = year
    seq.pincode = pincode
    seq.last_serial = 0
    seq.flags.ignore_permissions = True
    try:
        seq.insert(ignore_permissions=True)
    except Exception:
        # Lost a race: re-read the row (now locked).
        row = frappe.db.sql(
            "SELECT name, last_serial FROM `tabOrder Sequence` WHERE "
            + where
            + lock,
            (state_code, year, pincode),
            as_dict=True,
        )
        if row:
            return row[0]
        raise
    return {"name": seq.name, "last_serial": 0}


def generate_serial(state_code: str, year: str, pincode: str) -> int:
    """Atomically increment and return the next serial for (state, year, pincode).

    Uses SELECT ... FOR UPDATE on the sequence row; the increment is committed
    with the caller's transaction, so a rollback reverts the serial too.
    """
    state_code = str(state_code or "").zfill(2)
    year = str(year or "")
    pincode = normalize_pincode(pincode)
    if not year or not pincode:
        raise ValueError(
            "year and pincode are required to generate an order number"
        )

    row = get_sequence_row(state_code, year, pincode, for_update=True)
    next_serial = (row.get("last_serial") or 0) + 1
    frappe.db.sql(
        "UPDATE `tabOrder Sequence` SET last_serial=%s WHERE name=%s",
        (next_serial, row["name"]),
    )
    return next_serial


def generate_order_number(state: str, pincode: str, year=None) -> str:
    """Generate a public order number: ``STATECODE-YY-PINCODE-SERIAL``.

    E.g. for Odisha (19), year 2026, pincode 768001 -> ``19-26-768001-000001``.

    Must be called inside an open Frappe transaction (the caller owns the
    commit). The serial is allocated under a row lock so concurrent order
    creation cannot collide.
    """
    if year is None:
        year = str(datetime.now().year)
    year = str(year)
    yy = year[-2:]

    state_code = get_state_code(state)
    pincode = normalize_pincode(pincode)

    if not state_code:
        # No mapped state code -> still produce a safe, valid number using a
        # reserved code ("00") so order creation never fails on an unmapped
        # state. The state can be mapped later and old numbers are preserved.
        state_code = "00"

    serial = generate_serial(state_code, year, pincode)
    return "{0}-{1}-{2}-{3:06d}".format(state_code, yy, pincode, serial)


def allocate_order_identifiers(state: str, pincode: str, year=None):
    """Allocate both identifiers for a new order.

    Returns ``{"order_uuid": "<uuid4>", "public_order_number": "<...>"}``.
    Generates the public number under a row lock; the caller commits both the
    sequence increment and the order insert together.
    """
    return {
        "order_uuid": generate_uuid(),
        "public_order_number": generate_order_number(state, pincode, year),
    }
