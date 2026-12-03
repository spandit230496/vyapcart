"""Automated tests for the MrsDeal order identifier generator.

Covers: format, state code mapping, sequence per (state, year, pincode),
year reset, pincode change -> new sequence, concurrency (no duplicate serials),
rollback safety, and duplicate-prevention via the unique constraint.
Run: bench execute vyapcart.tests.test_order_number (or direct python).
"""
import os
import sys
import threading
import uuid

import frappe

sys.path.insert(0, "/home/door2dev/frappe_bench_V16")
os.chdir("/home/door2dev/frappe_bench_V16/sites")

from vyapcart import order_number_service as svc

PASS = 0
FAIL = 0
FAILURES = []


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ✓", label)
    else:
        FAIL += 1
        FAILURES.append(label)
        print("  ✗", label)


def reset_sequence(state_code, year, pincode):
    frappe.db.sql(
        "DELETE FROM `tabOrder Sequence` WHERE state_code=%s AND year=%s AND pincode=%s",
        (state_code, year, pincode),
    )
    frappe.db.commit()


def run():
    frappe.init(site="vyapkart.local")
    frappe.connect()

    # Use a unique year/pincode so tests don't clash with live data.
    test_year = "2099"
    test_pin = "768001"
    test_pin2 = "768002"

    print("== 1. UUID v4 format ==")
    u = svc.generate_uuid()
    check(uuid.UUID(u).version == 4, "uuid v4 parse ok")
    check(len(u) == 36, "uuid length 36")
    check(u.count("-") == 4, "uuid has 4 dashes")

    print("== 2. State code mapping (centralized) ==")
    check(svc.get_state_code("Odisha") == "19", "Odisha -> 19")
    check(svc.get_state_code("Gujarat") == "22", "Gujarat -> 22")
    check(svc.get_state_code("Delhi") == "07", "Delhi -> 07")
    check(svc.get_state_code("Karnataka") == "27", "Karnataka -> 27")
    check(svc.get_state_code("Maharashtra") == "25", "Maharashtra -> 25")
    check(svc.get_state_code("Uttar Pradesh") == "09", "UP -> 09")
    check(svc.get_state_code("Tamil Nadu") == "31", "TN -> 31")
    check(svc.get_state_code("Orissa") == "19", "Orissa alias -> 19")
    check(svc.get_state_code("UnknownState") == "", "unknown state -> ''")

    print("== 3. Public order number format ==")
    reset_sequence("19", test_year, test_pin)
    n = svc.generate_order_number("Odisha", test_pin, year=test_year)
    check(n == "19-99-768001-000001", "format 19-99-768001-000001 (got %s)" % n)
    n2 = svc.generate_order_number("Odisha", test_pin, year=test_year)
    check(n2 == "19-99-768001-000002", "serial increments (got %s)" % n2)

    print("== 4. Sequence is per (state, year, pincode) ==")
    # Different pincode -> separate sequence, restarts at 1.
    reset_sequence("19", test_year, test_pin2)
    m = svc.generate_order_number("Odisha", test_pin2, year=test_year)
    check(m == "19-99-768002-000001", "different pincode restarts (got %s)" % m)
    # Different state -> separate sequence.
    reset_sequence("22", test_year, test_pin)
    g = svc.generate_order_number("Gujarat", test_pin, year=test_year)
    check(g == "22-99-768001-000001", "different state restarts (got %s)" % g)

    print("== 5. Year change resets sequence ==")
    reset_sequence("19", "2098", test_pin2)
    reset_sequence("19", test_year, test_pin2)
    y_prev = svc.generate_order_number("Odisha", test_pin2, year="2098")
    y_prev2 = svc.generate_order_number("Odisha", test_pin2, year="2098")
    check(y_prev == "19-98-768002-000001", "2098 first (got %s)" % y_prev)
    check(y_prev2 == "19-98-768002-000002", "2098 second (got %s)" % y_prev2)
    y_new = svc.generate_order_number("Odisha", test_pin2, year=test_year)
    check(y_new == "19-99-768002-000001", "2099 restarts (got %s)" % y_new)

    print("== 6. Rollback reverts the serial ==")
    reset_sequence("19", test_year, test_pin)
    # Commit a baseline serial first (so the sequence row exists).
    svc.generate_serial("19", test_year, test_pin)
    frappe.db.commit()
    before = frappe.db.get_value(
        "Order Sequence",
        {"state_code": "19", "year": test_year, "pincode": test_pin},
        "last_serial",
    ) or 0
    try:
        # Allocate then force a rollback (simulating a failed order save).
        svc.generate_serial("19", test_year, test_pin)
        raise RuntimeError("simulate failure")
    except RuntimeError:
        frappe.db.rollback()
    after = frappe.db.get_value(
        "Order Sequence",
        {"state_code": "19", "year": test_year, "pincode": test_pin},
        "last_serial",
    )
    check(after == before, "rollback reverts serial (%s -> %s)" % (before, after))

    print("== 7. Concurrency: no duplicate serials ==")
    reset_sequence("19", test_year, test_pin)
    results = []
    lock = threading.Lock()

    def worker():
        # Each thread gets its own frappe connection.
        frappe.init(site="vyapkart.local")
        frappe.connect()
        try:
            s = svc.generate_serial("19", test_year, test_pin)
            frappe.db.commit()
        finally:
            frappe.destroy()
        with lock:
            results.append(s)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(len(results) == 12, "all 12 workers returned")
    check(len(set(results)) == 12, "12 unique serials (no duplicates): %s" % sorted(results))
    check(sorted(results) == list(range(1, 13)), "serials are 1..12 sequential")

    print("== 8. allocate_order_identifiers returns both ==")
    reset_sequence("19", test_year, "768003")
    ids = svc.allocate_order_identifiers("Odisha", "768003", year=test_year)
    check(ids["order_uuid"] and uuid.UUID(ids["order_uuid"]).version == 4, "uuid present + v4")
    check(ids["public_order_number"] == "19-99-768003-000001", "public number (got %s)" % ids["public_order_number"])

    print("== 9. Unmapped state -> safe fallback (00) ==")
    reset_sequence("00", test_year, test_pin)
    f = svc.generate_order_number("UnknownState", test_pin, year=test_year)
    check(f == "00-99-768001-000001", "unmapped state -> 00 code (got %s)" % f)

    frappe.destroy()

    print("\n==== RESULTS: %d passed, %d failed ====" % (PASS, FAIL))
    if FAILURES:
        print("Failures:")
        for f_ in FAILURES:
            print("  -", f_)
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    run()
