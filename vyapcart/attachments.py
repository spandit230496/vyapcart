"""Global file-attachment helper for the VyapKart app.

Frappe's `relink_mismatched_files` (frappe/core/doctype/file/utils.py) only
runs when `doc.__temporary_name` is set — i.e. only for freshly-created desk
docs. When a doc is saved via a whitelisted API (`doc.save()`) or is an
existing doc being updated, `__temporary_name` is absent, so referenced
Files are NEVER auto-attached. Unattached public Files are then deleted by
Frappe's periodic cleanup → profile/product photos silently disappear.

This hook attaches every File referenced by an `Attach`/`Attach Image` field
(top-level AND child-table rows) to the owning document, so photos persist.
"""
import frappe


def attach_files_on_save(doc):
    """Attach File records referenced by Attach/Attach Image fields to `doc`.

    Idempotent; safe to call from doc_events for any doctype. Child-table
    Attach fields (e.g. product images) are handled too.
    """
    try:
        _attach(doc)
    except Exception:
        # Never break a save because of attachment bookkeeping.
        frappe.log_error(frappe.get_traceback(), "vyapcart.attach_files_on_save")


def _attach(doc):
    attach_fields = doc.meta.get("fields", {"fieldtype": ["in", ["Attach", "Attach Image"]]})
    for df in attach_fields:
        url = doc.get(df.fieldname)
        if url:
            _attach_file(url, doc.doctype, doc.name, df.fieldname)

    # Child-table Attach fields (e.g. Vyapcart Product Image.image)
    table_fields = doc.meta.get("fields", {"fieldtype": "Table"})
    for table_df in table_fields:
        rows = doc.get(table_df.fieldname) or []
        if not rows:
            continue
        child_meta = frappe.get_meta(table_df.options)
        child_attach = child_meta.get("fields", {"fieldtype": ["in", ["Attach", "Attach Image"]]})
        for row in rows:
            for cdf in child_attach:
                url = row.get(cdf.fieldname)
                if url:
                    _attach_file(url, doc.doctype, doc.name, cdf.fieldname)


def _attach_file(file_url, dt, dn, fieldname):
    if not file_url or not dt or not dn:
        return
    fname = str(file_url).split("/")[-1]
    file_doc = frappe.db.get_value(
        "File",
        {"file_name": fname},
        ["name", "attached_to_doctype", "attached_to_name"],
        as_dict=True,
    )
    if not file_doc:
        return
    if file_doc.attached_to_doctype == dt and file_doc.attached_to_name == dn:
        return  # already attached
    frappe.db.set_value(
        "File",
        file_doc.name,
        {"attached_to_doctype": dt, "attached_to_name": dn, "attached_to_field": fieldname or ""},
    )
