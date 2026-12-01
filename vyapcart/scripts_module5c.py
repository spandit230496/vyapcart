"""Probe: replicate accept() as VENDOR user to find the real exception (retry)."""
import frappe
import traceback


def run():
    out = {}
    vo = frappe.get_all("Vyapcart Vendor Order", order_by="creation desc", limit=1, pluck="name")
    if not vo:
        return {"error": "no vendor order"}
    d = frappe.get_doc("Vyapcart Vendor Order", vo[0])
    out["vo"] = d.name
    vendor = frappe.get_doc("Vyapcart Vendor", d.vendor)
    frappe.set_user(vendor.user)
    out["user"] = frappe.session.user
    try:
        # Call accept() exactly as the vendor would
        res = d.accept()
        out["accept_result"] = res
    except Exception:
        out["tb_tail"] = traceback.format_exc()[-2000:]
    finally:
        frappe.set_user("Administrator")
    return out
