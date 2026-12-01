"""Create the Vyapcart Vendor Dashboard Custom HTML Block + workspace assets."""
import json

import frappe
from frappe.utils import now


def _read(p):
    with open(p) as f:
        return f.read()


def create_custom_html_block():
    base = "/home/door2dev/frappe_bench_V16/apps/vyapcart/vyapcart/vyapkart_marketplace/doctype/vyapcart_vendor_dashboard_block"
    html = _read(base + "/html.html")
    css = _read(base + "/css.css")
    js = _read(base + "/js.js")

    # Create or update the Custom HTML Block record (the standard DocType).
    # autoname=prompt -> the document name is user-entered.
    if frappe.db.exists("Custom HTML Block", "Vyapcart Vendor Dashboard"):
        doc = frappe.get_doc("Custom HTML Block", "Vyapcart Vendor Dashboard")
    else:
        doc = frappe.new_doc("Custom HTML Block")
    doc.name = "Vyapcart Vendor Dashboard"
    doc.private = 0
    doc.html = html
    doc.script = js
    doc.style = css
    doc.flags.ignore_permissions = True
    doc.save()
    return doc.name


def ensure_workspace():
    """Ensure the Vendor Portal workspace is present (migrate syncs the JSON)."""
    # The workspace JSON is a standard DocType export; it syncs on migrate.
    # But the custom_blocks link needs the Custom HTML Block to exist first.
    name = "Vendor Portal"
    if frappe.db.exists("Workspace", name):
        return frappe.db.get_value("Workspace", name, "label")
    return None


def run():
    block = create_custom_html_block()
    ws = ensure_workspace()
    return {"custom_html_block": block, "workspace": ws}


def verify_workspace():
    """Verify the Vendor Portal workspace resolves correctly."""
    import json

    frappe.set_user("Administrator")
    ws = frappe.get_doc("Workspace", "Vendor Portal")
    content = json.loads(ws.content or "[]")
    return {
        "label": ws.label,
        "public": ws.public,
        "standard": ws.standard,
        "roles": [r.role for r in ws.roles],
        "content_types": [b.get("type") for b in content],
        "custom_blocks": [c.custom_block_name for c in ws.custom_blocks],
        "number_cards": [n.number_card_name for n in ws.number_cards],
        "charts": [c.chart_name for c in ws.charts],
        "shortcuts": [s.label for s in ws.shortcuts],
        "card_breaks": [l.label for l in ws.links if l.type == "Card Break"],
        "links": [l.label for l in ws.links if l.type == "Link"],
        "block_exists": frappe.db.exists("Custom HTML Block", "Vyapcart Vendor Dashboard"),
    }


def with_doc_check():
    """Verify the Custom HTML Block doc delivers html/script/style (with_doc contract)."""
    frappe.set_user("Administrator")
    doc = frappe.get_doc("Custom HTML Block", "Vyapcart Vendor Dashboard")
    return {
        "name": doc.name,
        "html_len": len(doc.html or ""),
        "script_len": len(doc.script or ""),
        "style_len": len(doc.style or ""),
        "has_root_element_usage": "root_element" in (doc.script or ""),
        "has_frappe_call": "vyapcart.dashboard.get_vendor_dashboard" in (doc.script or ""),
    }


def verify_http():
    """Live HTTP verification of the Vendor Portal workspace + dashboard API.

    Logs in as Administrator over the real HTTP request path and:
    1. Fetches the Vendor Portal workspace (get_workspace).
    2. Verifies the custom block, number cards, chart, shortcuts resolve.
    3. Calls the dashboard API (get_vendor_dashboard) and checks shape.
    """
    import urllib.error
    import urllib.request

    def _http(method, path, data=None, cookies=None):
        url = "http://127.0.0.1:8003" + path
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        if cookies:
            req.add_header("Cookie", cookies)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, dict(resp.headers), resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode()

    # Get admin password server-side (never printed).
    import importlib
    password_mod = importlib.import_module("frappe.utils.password")
    pwd = password_mod.get_decrypted_password("User", "Administrator", "password")
    status, headers, body = _http("POST", "/api/method/login", {"usr": "Administrator", "pwd": pwd})
    cookie = headers.get("Set-Cookie", "").split(";")[0]
    if status != 200:
        return {"login_status": status, "body": body[:200]}

    status, _, body = _http("POST", "/api/method/frappe.desk.desktop.get_workspace", {"workspace": "Vendor Portal"}, cookie)
    try:
        ws = json.loads(body).get("message", {})
    except Exception:
        return {"workspace_status": status, "raw": body[:300]}
    custom_blocks = ws.get("custom_blocks") or []
    block = custom_blocks[0] if custom_blocks else {}

    status2, _, body2 = _http("POST", "/api/method/vyapcart.dashboard.get_vendor_dashboard", None, cookie)
    try:
        dash = json.loads(body2).get("message", {})
    except Exception:
        return {"dash_status": status2, "raw": body2[:300]}

    return {
        "login": "ok",
        "workspace": {
            "status": status,
            "label": ws.get("label"),
            "charts": [c.get("label") for c in (ws.get("charts") or [])],
            "number_cards": [c.get("label") for c in (ws.get("number_cards") or [])],
            "shortcuts": [s.get("label") for s in (ws.get("shortcuts") or [])],
            "custom_blocks": [c.get("custom_block_name") for c in custom_blocks],
            "block_label": block.get("label"),
        },
        "dashboard_api": {
            "status": status2,
            "vendor": dash.get("vendor"),
            "is_admin": dash.get("is_admin"),
            "metric_keys": list((dash.get("metrics") or {}).keys()),
            "chart_keys": list((dash.get("charts") or {}).keys()),
            "recent_orders_len": len(dash.get("recent_orders") or []),
        },
    }
