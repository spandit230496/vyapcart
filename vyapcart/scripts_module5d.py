"""Probe: verify parent status propagation on vendor order save."""
import frappe


def run():
    out = {}
    vo = frappe.get_doc("Vyapcart Vendor Order", "VO-00092")
    out["vo_status"] = vo.status
    out["parent"] = vo.parent_order
    parent = frappe.get_doc("Vyapcart Marketplace Order", vo.parent_order)
    out["parent_status_before"] = parent.status
    # Manually invoke the parent status recompute
    parent._update_parent_status()
    out["parent_status_after_compute"] = parent.status
    # Now check what the vendor on_update would do
    vo2 = frappe.get_doc("Vyapcart Vendor Order", "VO-00092")
    vo2._update_parent_status()
    parent2 = frappe.get_doc("Vyapcart Marketplace Order", vo2.parent_order)
    out["parent_status_after_vendor_prop"] = parent2.status
    return out
