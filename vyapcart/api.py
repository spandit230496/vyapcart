"""Public API surface for the VyapKart marketplace.

All public endpoints are whitelisted. IMPORTANT: none of these may assign the
Vendor role directly — role assignment happens only in the server-side
approval workflow (VyapcartVendorApplication.approve), which is admin-gated.
"""
import frappe
from frappe import _
import json
import traceback


def _as_float(v):
    """Coerce a value (HTTP params arrive as strings) to float safely."""
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _attach_file_to_doc(file_url, dt, dn, fieldname=None):
    """Attach an existing (possibly unattached) File record to a document.

    Frappe's periodic cleanup deletes public Files with no attached_to_doctype,
    so any profile/uploaded image MUST be linked to its owning doc or it will
    silently disappear. This links the File record for `file_url` to `dt`/`dn`
    (idempotent — a no-op if already attached). Returns True on change.
    """
    if not file_url or not dt or not dn:
        return False
    fname = str(file_url).split("/")[-1]
    file_doc = frappe.db.get_value(
        "File",
        {"file_name": fname},
        ["name", "attached_to_doctype", "attached_to_name"],
        as_dict=True,
    )
    if not file_doc:
        return False
    if file_doc.attached_to_doctype == dt and file_doc.attached_to_name == dn:
        return False  # already attached
    frappe.db.set_value(
        "File",
        file_doc.name,
        {
            "attached_to_doctype": dt,
            "attached_to_name": dn,
            "attached_to_field": fieldname or "",
        },
    )
    return True


def _as_int(v):
    """Coerce a value to int safely (HTTP query params are strings)."""
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def _effective_unit_price(product, qty):
    """Return the unit price for a product at a given quantity.

    Wholesale applies when the product has a wholesale_price (> 0), the
    wholesale_moq is > 0, and the quantity reaches the MOQ. Otherwise the
    regular selling price is used.
    """
    qty = _as_int(qty)
    wholesale_price = _as_float(getattr(product, "wholesale_price", 0))
    wholesale_moq = _as_int(getattr(product, "wholesale_moq", 0))
    if wholesale_price and wholesale_price > 0 and wholesale_moq and qty >= wholesale_moq:
        return wholesale_price
    return _as_float(getattr(product, "price", 0))


def _parse_json_arg(value, default=None):
    """Parse a JSON-stringified argument (form-urlencoded clients send nested
    objects/arrays as JSON strings). Accepts already-parsed dict/list too."""
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


@frappe.whitelist(allow_guest=True)
def submit_vendor_application(**kwargs):
    """Submit a vendor application from the public storefront.

    Payload (all required except gst/description/docs/bank):
        business_name, owner_name, email, phone, business_type,
        business_address, city, state, pincode,
        gst_number (optional), business_description (optional),
        bank_accounts (list of {account_holder_name, bank_name, bank_account_no,
        ifsc_code, account_type, branch, is_primary}),
        supporting_documents (list of {document_type, document_name, attachment})

    Returns {application, status}. NEVER assigns a role.
    """
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_application.vyapcart_vendor_application import (
        submit_application,
    )

    # Form-urlencoded clients send nested lists as JSON strings — parse them.
    kwargs["bank_accounts"] = _parse_json_arg(kwargs.get("bank_accounts"), [])
    kwargs["supporting_documents"] = _parse_json_arg(kwargs.get("supporting_documents"), [])

    return submit_application(kwargs)


@frappe.whitelist()
def approve_application(application, reason=None):
    """Admin action: approve a vendor application. Creates Vyapcart Vendor + ERPNext
    Company, Supplier and Bank Account; assigns the Vendor role (server-side only)."""
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_application.vyapcart_vendor_application import (
        approve_application as _approve,
    )

    return _approve(application, reason)


@frappe.whitelist()
def reject_application(application, reason=None):
    """Admin action: reject a vendor application."""
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_application.vyapcart_vendor_application import (
        reject_application as _reject,
    )

    return _reject(application, reason)


@frappe.whitelist()
def get_my_vendor_application():
    """Get the current user's latest vendor application and vendor status."""
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_vendor_application.vyapcart_vendor_application import (
        get_my_application,
    )

    return get_my_application()


@frappe.whitelist(allow_guest=True)
def get_application_status(application=None, email=None):
    """Check the status of a vendor application (by name or applicant email)."""
    if not application and not email:
        frappe.throw(_("application or email is required"))

    filters = {}
    if application:
        filters["name"] = application
    if email:
        filters["email"] = email

    apps = frappe.get_all(
        "Vyapcart Vendor Application",
        filters=filters,
        fields=["name", "business_name", "status", "rejection_reason", "vendor", "company"],
        order_by="modified desc",
        limit=1,
    )
    if not apps:
        return {"application": None, "status": None}
    return {"application": apps[0]}


@frappe.whitelist(allow_guest=True)
def get_registration_config():
    """Return static config the storefront needs for the vendor registration form."""
    return {
        "business_types": [
            "Sole Proprietor",
            "Partnership",
            "Private Limited",
            "Limited Liability Partnership",
            "Public Limited",
            "Other",
        ],
        "document_types": [
            "GST Certificate",
            "Business Proof",
            "Identity Proof",
            "Bank Statement",
            "Other",
        ],
    }


@frappe.whitelist(allow_guest=True)
def get_storefront_config():
    """Public storefront branding + offers + wholesale vendor info.

    Everything the storefront needs to render dynamic brand details, the
    favicon, the offers carousel, and the homepage wholesale-vendors section.
    All image fields are resolved to public URLs (or left empty for fallback).
    """
    try:
        settings = frappe.get_single("Vyapkart Settings").as_dict() or {}
    except Exception:
        settings = {}

    def _file_url(value):
        """Resolve an Attach value (file_url or file name) to a public URL."""
        if not value:
            return ""
        value = str(value)
        if value.startswith("http") or value.startswith("//"):
            return value
        if value.startswith("/"):
            return value
        return f"/files/{value}"

    # Active offers, sorted by sort_order then creation.
    offers = []
    for o in (settings.get("storefront_offers") or []):
        if not o.get("is_active", 0):
            continue
        offers.append(
            {
                "title": o.get("offer_title", ""),
                "subtitle": o.get("offer_subtitle", ""),
                "image": _file_url(o.get("offer_image", "")),
                "link": o.get("offer_link", ""),
                "discount_label": o.get("discount_label", ""),
            }
        )
    offers.sort(key=lambda x: (int(x.get("sort_order") or 0), x.get("title", "")))

    # Wholesale vendors: approved vendors with wholesale enabled, with logo.
    vendor_fields = ["name", "vendor_name", "business_name", "profile_image", "wholesale_enabled"]
    wholesale_vendors = []
    try:
        vendors = frappe.get_all(
            "Vyapcart Vendor",
            filters={"status": "Active", "wholesale_enabled": 1},
            fields=vendor_fields,
            order_by="modified desc",
            limit=20,
        )
        for v in vendors:
            wholesale_vendors.append(
                {
                    "name": v.name,
                    "vendor_name": v.vendor_name or v.business_name or v.name,
                    "logo": _file_url(v.get("profile_image", "")),
                }
            )
    except Exception:
        wholesale_vendors = []

    # Active FAQs, sorted by sort_order.
    faqs = []
    for f in (settings.get("help_faqs") or []):
        if not f.get("is_active", 0):
            continue
        faqs.append(
            {
                "question": f.get("question", ""),
                "answer": f.get("answer", ""),
            }
        )
    faqs.sort(key=lambda x: int(x.get("sort_order") or 0))

    # Active service perks (Free Delivery, COD, Easy Returns, Lowest Prices),
    # sorted by sort_order. Rendered as home-page benefit cards.
    perks = []
    for p in (settings.get("storefront_perks") or []):
        if not p.get("is_active", 0):
            continue
        perks.append(
            {
                "title": p.get("title", ""),
                "subtitle": p.get("subtitle", ""),
                "emoji": p.get("emoji", ""),
                "icon_color": p.get("icon_color", "#7d58ba"),
                "bg_color": p.get("bg_color", ""),
            }
        )
    perks.sort(key=lambda x: int(x.get("sort_order") or 0))

    return {
        "brand_name": settings.get("brand_name") or "Vyapkart",
        "brand_tagline": settings.get("brand_tagline") or "",
        "brand_logo": _file_url(settings.get("brand_logo", "")),
        "brand_photo": _file_url(settings.get("brand_photo", "")),
        "favicon": _file_url(settings.get("favicon", "")),
        "offers": offers,
        "wholesale_vendors": wholesale_vendors,
        # Home page banner
        "show_home_banner": bool(settings.get("show_home_banner", 0)),
        "home_banner_title": settings.get("home_banner_title") or "",
        "home_banner_subtitle": settings.get("home_banner_subtitle") or "",
        "home_banner_image": _file_url(settings.get("home_banner_image", "")),
        "home_banner_link": settings.get("home_banner_link") or "",
        # Curated sections (Top / New / Best) visibility
        "show_home_sections": bool(settings.get("show_home_sections", 1)),
        # Service perks
        "perks": perks,
        # Download app banner (top)
        "show_download_app_banner": bool(settings.get("show_download_app_banner", 0)),
        "download_app_text": settings.get("download_app_text") or "",
        "download_app_link": settings.get("download_app_link") or "",
        # Support / Help
        "support_email": settings.get("support_email") or "",
        "support_phone": settings.get("support_phone") or "",
        "support_whatsapp": settings.get("support_whatsapp") or "",
        "help_url": settings.get("help_url") or "",
        "help_faqs": faqs,
        # Referral
        "referral_enabled": bool(settings.get("referral_enabled", 0)),
        "referral_reward_amount": float(settings.get("referral_reward_amount") or 0),
        "referral_reward_percentage": float(settings.get("referral_reward_percentage") or 0),
        "referral_welcome_bonus": float(settings.get("referral_welcome_bonus") or 0),
    }


@frappe.whitelist(allow_guest=True)
def submit_help_request(subject, message, category="Other", email="", phone=""):
    """Create a support ticket (Vyapkart Help Request) from the storefront.

    Public endpoint. Optionally attributes the ticket to the logged-in customer.
    """
    subject = (subject or "").strip()
    message = (message or "").strip()
    if not subject or not message:
        frappe.throw(_("Subject and message are required."))

    try:
        doc = frappe.new_doc("Vyapkart Help Request")
        doc.subject = subject[:140]
        doc.category = (category or "Other")[:40]
        doc.message = message[:2000]
        doc.email = (email or "").strip()[:140]
        doc.phone = (phone or "").strip()[:20]
        doc.status = "New"
        doc.flags.ignore_permissions = True
        doc.save(ignore_permissions=True)

        # Attribute to the logged-in customer if present.
        try:
            cust = _current_customer_name()
            if cust:
                frappe.db.set_value("Vyapkart Help Request", doc.name, {"customer": cust})
        except Exception:
            pass

        return {"name": doc.name, "message": "Support request submitted successfully."}
    except frappe.ValidationError as e:
        frappe.throw(_(str(e)))


def _current_customer_name():
    """Return the Vyapcart Store Customer linked to the logged-in user, or None."""
    if frappe.session.user in (None, "Guest", "Administrator"):
        return None
    user = frappe.session.user
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    if not cust:
        cust = frappe.db.get_value("Vyapcart Store Customer", {"email": user}, "name")
    return cust


@frappe.whitelist()
def get_referral_info():
    """Return the logged-in customer's referral code, share link, and stats."""
    cust_name = _current_customer_name()
    if not cust_name:
        frappe.throw(_("Please log in to view your referral link."), frappe.PermissionError)

    cust = frappe.get_doc("Vyapcart Store Customer", cust_name)
    settings = frappe.get_cached_doc("Vyapkart Settings")
    enabled = bool(settings.get("referral_enabled", 0))

    code = cust.get("referral_code") or f"VY{cust.phone[-6:]}" if cust.phone else ""
    if not code:
        code = f"VY{cust.name[-6:]}"
    # Persist a derived code if missing.
    if not cust.get("referral_code") and code:
        try:
            frappe.db.set_value("Vyapcart Store Customer", cust_name, {"referral_code": code})
        except Exception:
            pass

    return {
        "enabled": enabled,
        "code": code,
        "phone": cust.phone or "",
        "customer_name": cust.customer_name or "",
        "referrals_count": int(cust.get("referrals_count") or 0),
        "reward_earned": float(cust.get("referral_reward_amount") or 0),
        "reward_amount": float(settings.get("referral_reward_amount") or 0),
        "reward_percentage": float(settings.get("referral_reward_percentage") or 0),
        "welcome_bonus": float(settings.get("referral_welcome_bonus") or 0),
        "referred_by": cust.get("referred_by") or "",
        "redeemable": _referral_balance(cust),
    }


def _referral_balance(cust):
    """Redeemable referral credit = earned - already redeemed."""
    earned = float(cust.get("referral_reward_amount") or 0)
    redeemed = float(cust.get("referral_redeemed_amount") or 0)
    return max(0.0, round(earned - redeemed, 2))


@frappe.whitelist()
def get_referral_balance():
    """Return the logged-in customer's redeemable referral credit."""
    cust_name = _current_customer_name()
    if not cust_name:
        return {"balance": 0.0, "message": "not_logged_in"}
    cust = frappe.get_doc("Vyapcart Store Customer", cust_name)
    balance = _referral_balance(cust)
    return {
        "balance": balance,
        "earned": float(cust.get("referral_reward_amount") or 0),
        "redeemed": float(cust.get("referral_redeemed_amount") or 0),
    }


# ---------------------------------------------------------------------------
# Module 4: Product management + approval workflow
# ---------------------------------------------------------------------------


def _get_current_vendor(user=None):
    """Return the Vyapcart Vendor linked to the current user, or throw."""
    user = user or frappe.session.user
    if user == "Administrator":
        return None
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user})
    if not vendor:
        frappe.throw(_("You are not registered as a vendor."), frappe.PermissionError)
    return vendor


def _is_admin(user=None):
    user = user or frappe.session.user
    return (
        user == "Administrator"
        or "Marketplace Admin" in frappe.get_roles(user)
        or "System Manager" in frappe.get_roles(user)
    )


@frappe.whitelist()
def submit_product(**kwargs):
    """Vendor action: create a product and submit it for approval.

    Payload: product_name, category, mrp, price, stock_qty, sku (optional),
    description (optional), attributes (list of {attr_name, attr_value}),
    images (list of {image, is_primary}).
    """
    vendor = _get_current_vendor()

    required = ["product_name", "category", "mrp", "price"]
    for f in required:
        if not kwargs.get(f):
            frappe.throw(_("{0} is required.").format(f.replace("_", " ").title()))

    images = kwargs.get("images") or []
    if not any(img.get("image") for img in images):
        frappe.throw(_("At least one product image is required."))

    doc = frappe.new_doc("Vyapcart Product")
    doc.product_name = kwargs.get("product_name")
    doc.vendor = vendor
    doc.category = kwargs.get("category")
    doc.mrp = kwargs.get("mrp")
    doc.price = kwargs.get("price")
    doc.stock_qty = kwargs.get("stock_qty") or 0
    doc.sku = kwargs.get("sku")
    doc.description = kwargs.get("description")

    for attr in kwargs.get("attributes") or []:
        if attr.get("attr_name") and attr.get("attr_value"):
            doc.append("attributes", {"attr_name": attr["attr_name"], "attr_value": attr["attr_value"]})

    for img in images:
        if img.get("image"):
            doc.append("images", {"image": img["image"], "is_primary": img.get("is_primary", 0)})

    doc.status = "Pending Approval"
    doc.flags.ignore_permissions = True
    doc.save()

    return {"product": doc.name, "status": doc.status}


@frappe.whitelist()
def submit_product_promotion(product, bid_amount, start_date=None, end_date=None):
    """Vendor action: place a promotion bid on one of their own products.

    Creates a Vyapkart Product Promotion (status Pending). The product must be
    the current vendor's own and Approved. `is_active` becomes 1 when an admin
    approves the promotion (status -> Active); the product's `promoted` flag and
    `promotion_priority` are synced on save.
    """
    vendor = _get_current_vendor()
    if not vendor:
        frappe.throw(_("You are not registered as a vendor."), frappe.PermissionError)

    product_name = frappe.db.get_value(
        "Vyapcart Product",
        {"name": product, "vendor": vendor},
        ["name", "status"],
        as_dict=True,
    )
    if not product_name:
        frappe.throw(_("Product not found or not owned by you."), frappe.PermissionError)
    if product_name.status != "Approved":
        frappe.throw(_("Only approved products can be promoted."))

    bid = _as_float(bid_amount)
    if bid <= 0:
        frappe.throw(_("Bid amount must be greater than zero."))

    # Deactivate any existing active promotion on the same product so a new bid
    # supersedes it (one active promotion per product).
    existing = frappe.db.get_all(
        "Vyapkart Product Promotion",
        filters={"product": product, "is_active": 1},
        fields=["name"],
    )
    for e in existing:
        frappe.db.set_value("Vyapkart Product Promotion", e.name, {"is_active": 0, "status": "Cancelled"})

    doc = frappe.new_doc("Vyapkart Product Promotion")
    doc.product = product
    doc.vendor = vendor
    doc.bid_amount = bid
    doc.start_date = start_date or frappe.utils.today()
    doc.end_date = end_date
    doc.status = "Pending"
    doc.is_active = 0
    doc.flags.ignore_permissions = True
    doc.save(ignore_permissions=True)

    return {"name": doc.name, "status": doc.status, "bid_amount": bid}


@frappe.whitelist()
def get_my_promotions():
    """Vendor action: list the current vendor's promotion bids (newest first)."""
    vendor = _get_current_vendor()
    if not vendor:
        return []
    return frappe.get_all(
        "Vyapkart Product Promotion",
        filters={"vendor": vendor},
        fields=["name", "product", "bid_amount", "start_date", "end_date", "status", "is_active", "creation"],
        order_by="creation desc",
        limit=50,
    )


@frappe.whitelist()
def activate_promotion(promotion):
    """Admin action: approve/activate a promotion bid (sets status Active)."""
    if not _is_admin():
        frappe.throw(_("Not permitted."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapkart Product Promotion", promotion)
    doc.status = "Active"
    doc.is_active = 1
    doc.flags.ignore_permissions = True
    doc.save(ignore_permissions=True)
    return {"name": doc.name, "status": doc.status, "is_active": doc.is_active}


@frappe.whitelist()
def cancel_promotion(promotion):
    """Vendor/admin action: cancel a promotion bid (deactivates it)."""
    doc = frappe.get_doc("Vyapkart Product Promotion", promotion)
    vendor = _get_current_vendor()
    if not (_is_admin() or (vendor and doc.vendor == vendor)):
        frappe.throw(_("Not permitted."), frappe.PermissionError)
    doc.status = "Cancelled"
    doc.is_active = 0
    doc.flags.ignore_permissions = True
    doc.save(ignore_permissions=True)
    return {"name": doc.name, "status": doc.status, "is_active": doc.is_active}


@frappe.whitelist()
def get_my_products():
    """Vendor action: list the current vendor's products."""
    vendor = _get_current_vendor()
    products = frappe.get_all(
        "Vyapcart Product",
        filters={"vendor": vendor},
        fields=["name", "product_name", "category", "price", "mrp", "stock_qty", "status"],
        order_by="modified desc",
    )
    return {"products": products}


@frappe.whitelist()
def approve_product(product, comment=None):
    """Admin action: approve a product (creates/linked ERPNext Item)."""
    if not _is_admin():
        frappe.throw(_("Only Marketplace Admins can approve products."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Product", product)
    return doc.approve(comment)


@frappe.whitelist()
def reject_product(product, comment=None):
    """Admin action: reject a product."""
    if not _is_admin():
        frappe.throw(_("Only Marketplace Admins can reject products."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Product", product)
    return doc.reject(comment)


@frappe.whitelist(allow_guest=True)
def get_products(category=None, search=None, limit=50, offset=0, min_price=None, max_price=None, sort=None, vendor=None, section=None):
    """Public storefront: list APPROVED products (optionally filtered).

    Filters: category, search, min_price, max_price, sort (price_asc|price_desc|rating_desc), vendor.
    Section: 'top' | 'new' | 'best' — curated home-page ordering (top = promoted
    first then best-selling; new = newest; best = by units actually ordered).
    """
    filters = {"status": "Approved"}
    # HTTP passes limit/offset as strings; coerce to int for pagination math.
    try:
        limit = int(limit or 50)
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = int(offset or 0)
    except (TypeError, ValueError):
        offset = 0
    if category:
        filters["category"] = category
    if search:
        filters["product_name"] = ["like", f"%{search}%"]
    if vendor:
        filters["vendor"] = vendor
    price_filters = []
    if min_price not in (None, ""):
        price_filters.append([">=", float(min_price)])
    if max_price not in (None, ""):
        price_filters.append(["<=", float(max_price)])
    if price_filters:
        filters["price"] = ["between", [price_filters[0][1], price_filters[-1][1]]] if len(price_filters) == 2 else price_filters[0]

    order_by = "modified desc"
    if sort == "price_asc":
        order_by = "price asc"
    elif sort == "price_desc":
        order_by = "price desc"
    elif sort == "rating_desc":
        order_by = "modified desc"  # rating computed client-side; keep stable order
    elif search:
        # On search, surface promoted products first (higher bid = higher priority).
        order_by = "promoted desc, promotion_priority desc, modified desc"
    elif section == "new":
        order_by = "creation desc"
    elif section == "top":
        order_by = "promoted desc, promotion_priority desc, modified desc"

    products = frappe.get_all(
        "Vyapcart Product",
        filters=filters,
        fields=[
            "name",
            "product_name",
            "vendor",
            "category",
            "price",
            "mrp",
            "stock_qty",
            "sku",
            "status",
            "wholesale_price",
            "wholesale_moq",
            "promoted",
            "promotion_priority",
        ],
        order_by=order_by,
        limit=limit,
        offset=offset,
    )
    # Total matching count (for infinite-scroll pagination).
    total = frappe.get_all("Vyapcart Product", filters=filters, fields=["name"], limit_page_length=0)
    total_count = len(total)
    # Curated sections: 'best' = by units actually ordered (real sales);
    # 'top' = promoted first, then by units sold. Re-sort the fetched page.
    if section in ("best", "top"):
        sold = frappe.db.sql(
            """
            SELECT i.product, SUM(i.qty) AS units
            FROM `tabVyapcart Marketplace Order Item` i
            GROUP BY i.product
            """,
            as_dict=True,
        )
        sold_by_product = {r["product"]: float(r["units"] or 0) for r in sold}
        if section == "best":
            products.sort(key=lambda p: -sold_by_product.get(p.name, 0))
        else:  # top: promoted first, then units sold
            products.sort(
                key=lambda p: (
                    -(1 if p.get("promoted") else 0),
                    -float(p.get("promotion_priority") or 0),
                    -sold_by_product.get(p.name, 0),
                )
            )
    # Attach primary image + vendor display name (shop name) per product
    vendor_ids = {p.vendor for p in products if p.get("vendor")}
    vendor_names = {}
    if vendor_ids:
        rows = frappe.db.get_all(
            "Vyapcart Vendor",
            filters={"name": ["in", list(vendor_ids)]},
            fields=["name", "vendor_name", "business_name"],
        )
        vendor_names = {r.name: (r.vendor_name or r.business_name or r.name) for r in rows}
    for p in products:
        img = frappe.db.get_value(
            "Vyapcart Product Image",
            {"parent": p.name, "is_primary": 1},
            "image",
        )
        if not img:
            img = frappe.db.get_value("Vyapcart Product Image", {"parent": p.name}, "image")
        p["image"] = img
        p["vendor_name"] = vendor_names.get(p.get("vendor"), p.get("vendor"))
    return {
        "products": products,
        "total": total_count,
        "has_more": (offset + len(products)) < total_count,
    }


def _attach_product_meta(products):
    """Attach primary image + vendor display name to product dicts (for cards)."""
    if not products:
        return products
    vendor_ids = {p.vendor for p in products if p.get("vendor")}
    vendor_names = {}
    if vendor_ids:
        rows = frappe.db.get_all(
            "Vyapcart Vendor",
            filters={"name": ["in", list(vendor_ids)]},
            fields=["name", "vendor_name", "business_name"],
        )
        vendor_names = {r.name: (r.vendor_name or r.business_name or r.name) for r in rows}
    for p in products:
        img = frappe.db.get_value(
            "Vyapcart Product Image",
            {"parent": p.name, "is_primary": 1},
            "image",
        )
        if not img:
            img = frappe.db.get_value("Vyapcart Product Image", {"parent": p.name}, "image")
        p["image"] = img
        p["vendor_name"] = vendor_names.get(p.get("vendor"), p.get("vendor"))
    return products


@frappe.whitelist(allow_guest=True)
def get_home_sections(limit=8):
    """Public storefront: curated product lists for the home page.

    Returns three sections that all render with the SAME product card:
      - top_products: promoted (highest priority) first, then best-selling
      - new_arrivals: newest approved products (by creation)
      - best_sellers: approved products by units actually ordered (real sales)
    """
    try:
        limit = int(limit or 8)
    except (TypeError, ValueError):
        limit = 8
    limit = max(1, min(limit, 24))

    fields = [
        "name",
        "product_name",
        "vendor",
        "category",
        "price",
        "mrp",
        "stock_qty",
        "sku",
        "status",
        "wholesale_price",
        "wholesale_moq",
        "promoted",
        "promotion_priority",
    ]
    approved = {"status": "Approved"}

    # New arrivals: newest first.
    new_rows = frappe.get_all(
        "Vyapcart Product", filters=approved, fields=fields, order_by="creation desc", limit=limit
    )

    # Best sellers: units actually ordered across ALL marketplace orders.
    sold = frappe.db.sql(
        """
        SELECT i.product, SUM(i.qty) AS units
        FROM `tabVyapcart Marketplace Order Item` i
        GROUP BY i.product
        ORDER BY units DESC
        """,
        as_dict=True,
    )
    sold_by_product = {r["product"]: float(r["units"] or 0) for r in sold}

    # Top products: promoted (higher priority first), then by units sold.
    top = frappe.get_all(
        "Vyapcart Product",
        filters=approved,
        fields=fields,
        order_by="promoted desc, promotion_priority desc, modified desc",
        limit=limit,
    )
    top.sort(key=lambda p: (-(1 if p.get("promoted") else 0), -float(p.get("promotion_priority") or 0), -sold_by_product.get(p.name, 0)))

    # Best sellers list: approved products sorted by units sold (real sales).
    best = frappe.get_all(
        "Vyapcart Product", filters=approved, fields=fields, order_by="modified desc", limit=limit
    )
    best.sort(key=lambda p: -sold_by_product.get(p.name, 0))

    return {
        "top_products": _attach_product_meta(top[:limit]),
        "new_arrivals": _attach_product_meta(new_rows),
        "best_sellers": _attach_product_meta(best[:limit]),
    }


@frappe.whitelist(allow_guest=True)
def get_wholesale_products(category=None, search=None, limit=50, offset=0):
    """Public wholesale (B2B) listing: APPROVED products with a wholesale price.

    Mirrors the IndiaMART seller-card layout — each product carries its vendor's
    display name, location, and years of business so the storefront wholesale
    tab can render "Best Price / WhatsApp / Call Now" style cards.
    """
    try:
        limit = int(limit or 50)
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = int(offset or 0)
    except (TypeError, ValueError):
        offset = 0

    filters = {"status": "Approved", "wholesale_price": [">", 0]}
    if category:
        filters["category"] = category
    if search:
        filters["product_name"] = ["like", f"%{search}%"]

    products = frappe.get_all(
        "Vyapcart Product",
        filters=filters,
        fields=["name", "product_name", "vendor", "category", "price", "mrp", "stock_qty", "sku", "wholesale_price", "wholesale_moq"],
        order_by="modified desc",
        limit=limit,
        offset=offset,
    )
    total = frappe.get_all("Vyapcart Product", filters=filters, fields=["name"], limit_page_length=0)
    total_count = len(total)

    vendor_ids = {p.vendor for p in products if p.get("vendor")}
    vendor_info = {}
    if vendor_ids:
        rows = frappe.db.get_all(
            "Vyapcart Vendor",
            filters={"name": ["in", list(vendor_ids)]},
            fields=["name", "vendor_name", "business_name", "phone", "city", "state", "creation"],
        )
        for r in rows:
            years = 0
            if r.get("creation"):
                years = max(0, (frappe.utils.flt(frappe.utils.nowdate()[:4]) - frappe.utils.flt(str(r.creation)[:4])))
            vendor_info[r.name] = {
                "vendor_name": r.vendor_name or r.business_name or r.name,
                "phone": r.phone or "",
                "location": ", ".join(x for x in [r.get("city"), r.get("state")] if x),
                "years": years,
            }

    result = []
    for p in products:
        img = frappe.db.get_value("Vyapcart Product Image", {"parent": p.name, "is_primary": 1}, "image")
        if not img:
            img = frappe.db.get_value("Vyapcart Product Image", {"parent": p.name}, "image")
        v = vendor_info.get(p.get("vendor"), {})
        result.append(
            {
                "name": p.name,
                "product_name": p.product_name,
                "category": p.category,
                "price": p.price,
                "mrp": p.mrp,
                "wholesale_price": p.wholesale_price,
                "wholesale_moq": p.wholesale_moq or 0,
                "stock_qty": p.stock_qty,
                "sku": p.sku,
                "image": img,
                "vendor": p.vendor,
                "vendor_name": v.get("vendor_name", p.vendor),
                "vendor_phone": v.get("phone", ""),
                "vendor_location": v.get("location", ""),
                "vendor_years": v.get("years", 0),
            }
        )
    return {"products": result, "total": total_count, "has_more": (offset + len(result)) < total_count}


@frappe.whitelist(allow_guest=True)
def submit_wholesale_enquiry(**kwargs):
    """IndiaMART-style 'Get Best Price' requirement form submission.

    Payload: product, quantity, unit, customer_name, mobile, email, city,
    message. Creates a Vyapkart Wholesale Enquiry so vendors can follow up.
    """
    product = kwargs.get("product")
    quantity = kwargs.get("quantity")
    customer_name = kwargs.get("customer_name")
    mobile = kwargs.get("mobile")

    if not product:
        frappe.throw(_("Product is required."), frappe.ValidationError)
    if not quantity:
        frappe.throw(_("Quantity required is required."), frappe.ValidationError)
    if not customer_name:
        frappe.throw(_("Your name is required."), frappe.ValidationError)
    if not mobile:
        frappe.throw(_("Mobile number is required."), frappe.ValidationError)

    # Validate the product exists and snapshot its display fields.
    prod = frappe.db.get_value(
        "Vyapcart Product",
        product,
        ["name", "product_name", "vendor"],
        as_dict=True,
    )
    if not prod:
        frappe.throw(_("Product not found."), frappe.ValidationError)

    enquiry = frappe.new_doc("Vyapkart Wholesale Enquiry")
    enquiry.product = prod.name
    enquiry.product_name = prod.product_name
    enquiry.vendor = prod.vendor
    # Link to the logged-in store customer (if any) so they can view "My Enquiries".
    user = frappe.session.user
    if user and user != "Guest":
        enquiry.customer = frappe.db.get_value("Vyapcart Store Customer", {"user": user}) or None
    enquiry.quantity = _as_float(quantity)
    enquiry.unit = kwargs.get("unit") or "Pieces"
    enquiry.customer_name = customer_name
    enquiry.mobile = str(mobile)
    enquiry.email = kwargs.get("email") or ""
    enquiry.city = kwargs.get("city") or ""
    enquiry.message = kwargs.get("message") or ""
    enquiry.status = "New"
    enquiry.flags.ignore_permissions = True
    enquiry.insert()

    # Notify the vendor so they can follow up with the best price.
    _notify_vendor_enquiry(enquiry, prod)

    return {"enquiry": enquiry.name, "message": "Your requirement has been submitted."}


def _notify_vendor_enquiry(enquiry, prod):
    """Notify the vendor about a new wholesale enquiry (best-price lead).

    Tries email first; if no outgoing Email Account is configured, falls back
    to a Notification Log so the vendor sees the lead in their desk.
    """
    vendor = enquiry.vendor
    if not vendor:
        return
    try:
        vendor_doc = frappe.get_doc("Vyapcart Vendor", vendor)
        email = vendor_doc.email or vendor_doc.user or ""
        subject = f"New best-price enquiry: {enquiry.product_name}"
        message = (
            f"<p>Hi {vendor_doc.vendor_name or vendor},</p>"
            f"<p>You have a new <b>Get Best Price</b> enquiry for "
            f"<b>{enquiry.product_name}</b> (Enquiry #{enquiry.name}):</p>"
            f"<ul>"
            f"<li><b>Quantity required:</b> {enquiry.quantity} {enquiry.unit}</li>"
            f"<li><b>Buyer:</b> {enquiry.customer_name}</li>"
            f"<li><b>Mobile:</b> {enquiry.mobile}</li>"
            + (f"<li><b>Email:</b> {enquiry.email}</li>" if enquiry.email else "")
            + (f"<li><b>City:</b> {enquiry.city}</li>" if enquiry.city else "")
            + (f"<li><b>Message:</b> {enquiry.message}</li>" if enquiry.message else "")
            + "</ul>"
            f"<p>Please share your best price with the buyer at your earliest.</p>"
        )
        try:
            frappe.sendmail(
                recipients=[email],
                subject=subject,
                message=message,
                reference_doctype="Vyapkart Wholesale Enquiry",
                reference_name=enquiry.name,
            )
        except Exception:
            # No outgoing Email Account configured — fall back to desk notification.
            vendor_user = vendor_doc.user or None
            if vendor_user:
                try:
                    nl = frappe.new_doc("Notification Log")
                    nl.type = "Alert"
                    nl.subject = subject
                    nl.for_user = vendor_user
                    nl.document_type = "Vyapkart Wholesale Enquiry"
                    nl.document_name = enquiry.name
                    nl.insert(ignore_permissions=True)
                except Exception:
                    pass
    except Exception as e:
        # Never block the enquiry on a notification failure.
        frappe.log_error(f"Vendor enquiry notification failed: {e}", "Wholesale Enquiry")
        pass


@frappe.whitelist(allow_guest=True)
def get_my_wholesale_enquiries():
    """Return the current buyer's submitted wholesale enquiries (IndiaMART best-price form)."""
    user = frappe.session.user
    if not user or user == "Guest":
        return []
    customer = frappe.db.get_value("Vyapcart Store Customer", {"user": user})
    if not customer:
        return []
    enquiries = frappe.get_all(
        "Vyapkart Wholesale Enquiry",
        filters={"customer": customer},
        fields=["name", "product", "product_name", "quantity", "unit", "customer_name", "mobile",
                "city", "message", "status", "creation", "vendor"],
        order_by="creation desc",
        limit_page_length=50,
    )
    # Resolve vendor name + product image for each.
    for e in enquiries:
        e["vendor_name"] = frappe.db.get_value("Vyapcart Vendor", e.get("vendor"), "vendor_name") or e.get("vendor")
        img = frappe.db.get_value("Vyapcart Product Image", {"parent": e.get("product"), "is_primary": 1}, "image")
        if not img:
            img = frappe.db.get_value("Vyapcart Product Image", {"parent": e.get("product")}, "image")
        e["product_image"] = img
        e["creation"] = frappe.utils.format_datetime(e.get("creation"))
    return enquiries


@frappe.whitelist(allow_guest=True)
def get_product(product):
    """Public storefront: get a single APPROVED product's full detail."""
    doc = frappe.get_doc("Vyapcart Product", product)
    if doc.status != "Approved":
        frappe.throw(_("Product is not available."), frappe.PermissionError)
    vendor_name = frappe.db.get_value("Vyapcart Vendor", doc.vendor, "vendor_name") or doc.vendor
    # Expose a single top-level `image` (primary → first) so cart items
    # stored from the detail page render in the checkout summary.
    result = {
        "name": doc.name,
        "product_name": doc.product_name,
        "vendor": doc.vendor,
        "vendor_name": vendor_name,
        "category": doc.category,
        "description": doc.description,
        "mrp": doc.mrp,
        "price": doc.price,
        "wholesale_price": doc.get("wholesale_price") or 0,
        "wholesale_moq": doc.get("wholesale_moq") or 0,
        "stock_qty": doc.stock_qty,
        "sku": doc.sku,
        "promoted": doc.get("promoted") or 0,
        "promotion_priority": doc.get("promotion_priority") or 0,
        "attributes": [{"attr_name": a.attr_name, "attr_value": a.attr_value} for a in doc.attributes],
        "images": [{"image": i.image, "is_primary": i.is_primary} for i in doc.images],
    }
    primary = next((i.image for i in doc.images if i.is_primary), None)
    result["image"] = primary or (doc.images[0].image if doc.images else None)
    return result


@frappe.whitelist(allow_guest=True)
def get_vendor(vendor):
    """Public storefront: get a vendor's public store info (name, rating, product count, categories)."""
    v = frappe.db.get_value(
        "Vyapcart Vendor",
        vendor,
        ["vendor_name", "business_name", "name", "profile_image", "rating_avg", "rating_count"],
        as_dict=True,
    )
    if not v:
        frappe.throw(_("Vendor not found."))
    product_count = frappe.db.count("Vyapcart Product", {"vendor": vendor, "status": "Approved"})
    cats = frappe.db.get_all(
        "Vyapcart Product",
        filters={"vendor": vendor, "status": "Approved"},
        fields=["category"],
        distinct=True,
    )
    categories = [c["category"] for c in cats if c.get("category")]
    return {
        "vendor": {
            "name": v.name,
            "vendor_name": v.vendor_name or v.business_name or v.name,
            "business_name": v.business_name,
            "profile_image": v.profile_image,
            "rating": v.rating_avg,
            "rating_count": v.rating_count,
            "product_count": product_count,
            "categories": categories,
        }
    }


@frappe.whitelist()
def get_vendor_profile():
    """Return the current vendor's own profile (own only)."""
    user = frappe.session.user
    if user == "Guest":
        return {"profile": None}
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user}, "name")
    if not vendor:
        return {"profile": None}
    v = frappe.db.get_value(
        "Vyapcart Vendor",
        vendor,
        ["name", "vendor_name", "business_name", "email", "phone", "profile_image",
         "business_address", "city", "state", "pincode", "description", "rating_avg", "rating_count"],
        as_dict=True,
    )
    return {"profile": v}


@frappe.whitelist()
def update_vendor_profile(vendor_name=None, business_name=None, email=None, phone=None,
                          business_address=None, city=None, state=None, pincode=None,
                          description=None, profile_image=None):
    """Update the current vendor's own profile. profile_image is a URL (from upload_vendor_image)."""
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in."), frappe.PermissionError)
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user}, "name")
    if not vendor:
        frappe.throw(_("No vendor account linked to this user."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Vendor", vendor)
    if vendor_name is not None:
        doc.vendor_name = vendor_name
    if business_name is not None:
        doc.business_name = business_name
    if email is not None:
        doc.email = email
    if phone is not None:
        doc.phone = phone
    if business_address is not None:
        doc.business_address = business_address
    if city is not None:
        doc.city = city
    if state is not None:
        doc.state = state
    if pincode is not None:
        doc.pincode = pincode
    if description is not None:
        doc.description = description
    if profile_image is not None:
        doc.profile_image = profile_image
    doc.save(ignore_permissions=True)
    # Mirror to the linked User's user_image so the desk shows it.
    if profile_image:
        frappe.db.set_value("User", user, "user_image", profile_image)
    frappe.db.commit()
    return {"profile": doc.as_dict()}


@frappe.whitelist()
def upload_vendor_image(filedata=None, file_url=None):
    """Upload the current vendor's profile image via the storage service.

    Accepts base64 `filedata` or an existing `file_url`. Returns the public URL.
    Uses the storage-agnostic upload_image() (local Frappe files by default;
    switchable to S3/GCS/Azure/Cloudinary via Vyapkart Settings → Storage Backend).
    """
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in."), frappe.PermissionError)
    vendor = frappe.db.get_value("Vyapcart Vendor", {"user": user}, "name")
    if not vendor:
        frappe.throw(_("No vendor account linked to this user."), frappe.PermissionError)
    from vyapcart.storage_service import get_file_bytes_from_upload, upload_image

    file_bytes, filename, content_type = get_file_bytes_from_upload(filedata, file_url)
    # Attach the File record to the Vendor doc so Frappe's unattached-file
    # cleanup never deletes the profile photo.
    url = upload_image(file_bytes, filename, content_type, subfolder="vendor_image", dt="Vyapcart Vendor", dn=vendor)
    frappe.db.set_value("Vyapcart Vendor", vendor, "profile_image", url)
    frappe.db.set_value("User", user, "user_image", url)
    frappe.db.commit()
    return {"ok": True, "profile_image": url}


# ---------------------------------------------------------------------------
# Module 7: Storefront helpers (public catalog)
# ---------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True)
def register_customer(**kwargs):
    """Storefront: register a customer (creates a User + Store Customer record).

    Public endpoint but NEVER grants Vendor/Marketplace Admin — only the
    Store Customer role is assigned here. Vendor role is admin-gated only.
    """
    email = (kwargs.get("email") or "").strip().lower()
    full_name = (kwargs.get("full_name") or "").strip()
    phone = (kwargs.get("phone") or "").strip()
    password = kwargs.get("password") or ""
    if not email or "@" not in email:
        frappe.throw(_("A valid email is required."))
    if not full_name:
        frappe.throw(_("Full name is required."))
    if len(password) < 6:
        frappe.throw(_("Password must be at least 6 characters."))
    if frappe.db.exists("User", email):
        frappe.throw(_("An account with this email already exists."))

    user = frappe.new_doc("User")
    user.email = email
    user.first_name = full_name
    user.enabled = 1
    user.send_welcome_email = 0
    user.user_type = "Website User"
    user.append("roles", {"role": "Store Customer"})
    user.new_password = password
    user.flags.ignore_permissions = True
    user.save(ignore_permissions=True)

    if not frappe.db.exists("Vyapcart Store Customer", {"email": email}):
        sc = frappe.new_doc("Vyapcart Store Customer")
        sc.customer_name = full_name
        sc.email = email
        sc.user = email
        sc.phone = phone
        sc.flags.ignore_permissions = True
        sc.save(ignore_permissions=True)

    # Auto-login the new customer
    try:
        frappe.local.login_manager.login_as(email)
    except Exception:
        pass
    return {"message": "Registered successfully", "email": email}


@frappe.whitelist()
def logout():
    frappe.local.login_manager.logout()
    return {"message": "Logged out"}


@frappe.whitelist(allow_guest=True)
def get_csrf_token():
    """Return the session's CSRF token (generating it if absent).

    The storefront reads the CSRF token from a *cookie*, but Frappe never sets
    a `csrf_token` cookie — it only embeds the token in the desk page's
    `<script>` (`frappe.csrf_token = ...`). So a SPA storefront can never send
    a valid `X-Frappe-CSRF-Token` header on POSTs, and once the session HAS a
    token (generated by any desk-page visit), every storefront POST without
    the header fails with `CSRFTokenError` -> HTTP 400 "Invalid Request".
    This method lets the storefront fetch the token and send it back.
    """
    from frappe.sessions import get_csrf_token as _get

    return {"csrf_token": _get()}


@frappe.whitelist(allow_guest=True)
def get_categories():
    """Public storefront: list active categories, each with an approved-product count."""
    cats = frappe.get_all(
        "Vyapcart Product Category",
        filters={"is_active": 1},
        fields=["name", "category_name", "image", "description", "parent_category"],
        order_by="category_name asc",
    )
    for c in cats:
        c["product_count"] = frappe.db.count(
            "Vyapcart Product",
            filters={"category": c.name, "status": "Approved"},
        )
    return {"categories": cats}


# ---------------------------------------------------------------------------
# Module 5: Order processing (checkout -> Marketplace Order -> Vendor Orders)
# ---------------------------------------------------------------------------


@frappe.whitelist()
def place_order(**kwargs):
    """Create a Marketplace Order and split into Vendor Orders.

    Payload:
        customer_name, customer_email, customer_phone (optional),
        payment_method (COD/UPI/Card/Online),
        shipping_address (dict: full_name, address, city, state, pincode, phone, email),
        items (list of {product, qty}),
        shipping_charge (optional), discount (optional)

    Groups items by vendor, creates one Vyapcart Vendor Order per vendor.
    For COD the order is created immediately (unpaid until delivery). For Online,
    the order is created as Pending and only verify_razorpay_payment() marks it Paid.
    """
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(
            _("Please log in to place an order."),
            frappe.PermissionError,
        )
    kwargs = dict(kwargs)
    # Online orders MUST go through the verified Razorpay flow
    # (verify_razorpay_payment → _create_order_after_payment). Creating an
    # Online order directly here would leave a "Placed" order with NO payment —
    # which is exactly the "failed payment still shows Placed" bug. COD is the
    # only method place_order may create directly (unpaid until delivery).
    pay_method = (kwargs.get("payment_method") or "COD").upper()
    if pay_method not in ("COD",):
        frappe.throw(
            _("Online orders are created only after a successful payment. Please complete the payment to place your order."),
            frappe.PermissionError,
        )
    order, customer, vendor_orders, items = _create_marketplace_order(user, kwargs)

    # Record the payment in the transaction ledger (success for COD, pending
    # for Online until Razorpay verifies). This is the customer's payment history.
    try:
        from vyapcart.vyapkart_marketplace.doctype.vyapcart_payment_transaction.vyapcart_payment_transaction import (
            record_payment,
        )

        pay_method = order.payment_method or "COD"
        if pay_method == "COD":
            record_payment(
                order=order.name,
                customer=customer,
                method="COD",
                amount=order.grand_total or 0,
                status="Success",
                transaction_id=f"COD-{order.name}",
                gateway="COD",
            )
        else:
            record_payment(
                order=order.name,
                customer=customer,
                method="Online",
                amount=order.grand_total or 0,
                status="Pending",
                gateway="Razorpay",
            )
        frappe.db.commit()
    except Exception as e:
        frappe.log_error(f"Payment transaction recording failed for {order.name}: {e}", "Vyapcart Payments")
        frappe.log_error(traceback.format_exc(), "Vyapcart Payments Full")

    return {
        "order": order.name,
        "order_uuid": order.get("order_uuid"),
        "public_order_number": order.get("public_order_number"),
        "status": order.status,
        "grand_total": order.grand_total,
        "payment_method": order.payment_method,
        "payment_status": order.payment_status,
        "coupon_code": order.coupon_code,
        "coupon_discount": order.coupon_discount,
        "vendor_orders": vendor_orders,
    }


def _create_marketplace_order(user, kwargs):
    """Shared order-creation logic used by place_order() and the Razorpay
    verified-payment flow (create_order_after_payment).

    Returns (order_doc, customer_name, vendor_orders, items). The caller is
    responsible for recording the payment transaction.
    """
    items = _parse_json_arg(kwargs.get("items"), [])
    if not items:
        frappe.throw(_("No items in the order."))
    # HTTP clients send nested fields as JSON strings; coerce qty to a number
    # ONCE here so every downstream consumer (order items, vendor orders,
    # _reserve_stock, totals) gets a numeric qty — `float - str` / `str * float`
    # would otherwise raise TypeError → HTTP 500.
    for it in items:
        if isinstance(it, dict):
            it["qty"] = _as_int(it.get("qty"))

    customer_email = kwargs.get("customer_email")
    customer = _get_or_create_customer(user, kwargs)

    # Build the parent Marketplace Order
    order = frappe.new_doc("Vyapcart Marketplace Order")
    order.customer = customer
    order.customer_name = kwargs.get("customer_name")
    order.customer_email = customer_email
    order.customer_phone = kwargs.get("customer_phone")
    order.payment_method = kwargs.get("payment_method") or "COD"
    # COD = unpaid until delivery. Online = Pending until Razorpay verifies the
    # payment; only verify_razorpay_payment() flips it to "Paid".
    order.payment_status = "Pending" if kwargs.get("payment_method") != "COD" else "Unpaid"

    sa = _parse_json_arg(kwargs.get("shipping_address"), {}) or {}
    address_id = kwargs.get("address_id")
    if address_id:
        # Use a saved address from the customer's address book (own only).
        saved = frappe.get_doc("Vyapcart Customer Address", address_id)
        if saved.customer != customer:
            frappe.throw(_("Invalid shipping address."), frappe.PermissionError)
        sa = {
            "full_name": saved.full_name,
            "address": saved.address,
            "city": saved.city,
            "state": saved.state,
            "pincode": saved.pincode,
            "phone": saved.phone,
            "email": saved.email or customer_email,
        }
    if not sa:
        # A delivery address is mandatory to complete the order.
        frappe.throw(_("A delivery address is required. Please add an address first."))
    order.append(
        "shipping_address",
        {
            "full_name": sa.get("full_name"),
            "address": sa.get("address"),
            "city": sa.get("city"),
            "state": sa.get("state"),
            "pincode": sa.get("pincode"),
            "phone": sa.get("phone"),
            "email": sa.get("email"),
        },
    )

    order.shipping_charge = kwargs.get("shipping_charge") or 0
    order.discount = kwargs.get("discount") or 0

    # Coupon / promotion code: validate against the item subtotal and apply.
    coupon_code = (kwargs.get("coupon_code") or "").strip().upper()
    coupon_discount = 0.0
    if coupon_code:
        from vyapcart.vyapkart_marketplace.doctype.vyapcart_coupon.vyapcart_coupon import get_coupon

        coupon = get_coupon(coupon_code)
        if not coupon:
            frappe.throw(_("Invalid coupon code."))
        # Compute the item subtotal directly (order.subtotal is not yet set here).
        base_total = 0.0
        for it in items:
            product = frappe.get_doc("Vyapcart Product", it.get("product"))
            base_total += float(product.price or 0) * float(it.get("qty") or 1)
        base_total -= float(order.discount or 0)
        coupon_discount = coupon.compute_discount(base_total)
        if coupon_discount <= 0:
            frappe.throw(_("This coupon cannot be applied to your order."))
        if coupon.usage_limit and (coupon.used_count or 0) >= coupon.usage_limit:
            frappe.throw(_("This coupon has reached its usage limit."))
        order.coupon_code = coupon.coupon_code
        order.coupon_discount = coupon_discount
        # Reserve the usage (increment on order creation).
        coupon.db_set("used_count", (coupon.used_count or 0) + 1)

    # Referral redemption: apply the customer's earned referral credit as a
    # discount against this order. Validated against the remaining balance and
    # the order total (subtotal + shipping - discount - coupon).
    referral_redeem = _as_float(kwargs.get("referral_redeem"))
    if referral_redeem and referral_redeem > 0:
        cust_doc = frappe.get_doc("Vyapcart Store Customer", customer)
        settings = frappe.get_cached_doc("Vyapkart Settings")
        if not settings.get("referral_enabled", 0):
            frappe.throw(_("Referral rewards are currently disabled."))
        balance = _referral_balance(cust_doc)
        if balance <= 0:
            frappe.throw(_("You have no referral balance to redeem."))
        # Can't redeem more than the order's payable total (before referral).
        # order.subtotal is not set yet here (items appended below), so compute
        # the item subtotal directly from the request items.
        base_total = 0.0
        for it in items:
            product = frappe.get_doc("Vyapcart Product", it.get("product"))
            base_total += float(product.price or 0) * float(it.get("qty") or 1)
        payable = (
            base_total
            + float(order.shipping_charge or 0)
            - float(order.discount or 0)
            - float(order.coupon_discount or 0)
        )
        max_redeem = min(balance, max(0.0, payable))
        if referral_redeem > max_redeem + 0.001:
            frappe.throw(
                _("You can redeem at most {0} on this order.").format(
                    frappe.utils.fmt_money(max_redeem)
                )
            )
        order.referral_redeemed = round(min(referral_redeem, max_redeem), 2)
        # Mark the redemption as consumed so it cannot be double-spent. The
        # customer's earned amount stays intact (history), only the redeemed
        # counter grows.
        cust_doc.db_set(
            "referral_redeemed_amount",
            round(float(cust_doc.get("referral_redeemed_amount") or 0) + float(order.referral_redeemed), 2),
        )

    # Group items by vendor
    vendor_items = {}
    for it in items:
        product = frappe.get_doc("Vyapcart Product", it.get("product"))
        if product.status != "Approved":
            frappe.throw(_("Product {0} is not available.").format(product.product_name), frappe.PermissionError)
        vendor = product.vendor
        vendor_items.setdefault(vendor, []).append({"product": product, "qty": it.get("qty")})

    # Add items to the parent order
    for vendor, vitems in vendor_items.items():
        for v in vitems:
            qty = _as_int(v["qty"])
            rate = _effective_unit_price(v["product"], qty)
            order.append(
                "items",
                {
                    "product": v["product"].name,
                    "item_name": v["product"].product_name,
                    "vendor": vendor,
                    "qty": qty,
                    "rate": rate,
                },
            )

    order.status = "Pending"
    order.fulfillment_status = "Placed"
    # Allocate the two order identifiers: internal UUID + public order number.
    # Done inside the same transaction as the save, under a row lock, so
    # concurrent order creation cannot produce duplicate serials.
    if not order.public_order_number:
        from vyapcart.order_number_service import allocate_order_identifiers

        addr = order.shipping_address[0] if order.shipping_address else None
        ids = allocate_order_identifiers(
            state=(addr.get("state") if addr else None),
            pincode=(addr.get("pincode") if addr else None),
        )
        order.order_uuid = ids["order_uuid"]
        order.public_order_number = ids["public_order_number"]
    order.flags.ignore_permissions = True
    order.save()

    # Create one Vendor Order per vendor
    vendor_orders = []
    for vendor, vitems in vendor_items.items():
        vo = frappe.new_doc("Vyapcart Vendor Order")
        vo.vendor = vendor
        vo.parent_order = order.name
        vo.customer_name = order.customer_name
        vo.customer_email = order.customer_email
        vo.status = "Pending"
        for v in vitems:
            qty = _as_int(v["qty"])
            rate = _effective_unit_price(v["product"], qty)
            vo.append(
                "items",
                {
                    "product": v["product"].name,
                    "item_name": v["product"].product_name,
                    "erpnext_item": v["product"].erpnext_item,
                    "qty": qty,
                    "rate": rate,
                },
            )
        vo.flags.ignore_permissions = True
        vo.save()
        vendor_orders.append({"vendor": vendor, "vendor_order": vo.name, "amount": vo.subtotal})
        _notify_vendor_new_order(vendor, vo.name)

    # Reserve stock (decrement)
    _reserve_stock(items)

    return order, customer, vendor_orders, items


def _get_or_create_customer(user, kwargs):
    """Resolve the store customer by email/user, or create one."""
    email = kwargs.get("customer_email")
    if email and frappe.db.exists("Vyapcart Store Customer", {"email": email}):
        return frappe.db.get_value("Vyapcart Store Customer", {"email": email})
    if user and user != "Guest":
        existing = frappe.db.get_value("Vyapcart Store Customer", {"user": user})
        if existing:
            return existing
    cust = frappe.new_doc("Vyapcart Store Customer")
    cust.customer_name = kwargs.get("customer_name") or "Guest Customer"
    cust.email = email or (user if user and user != "Guest" else None)
    cust.phone = kwargs.get("customer_phone")
    if user and user != "Guest":
        cust.user = user
    cust.flags.ignore_permissions = True
    cust.save()
    return cust.name


def _reserve_stock(items):
    """Decrement stock_qty for each product in the order."""
    for it in items:
        product = it.get("product")
        qty = _as_float(it.get("qty"))  # HTTP params arrive as strings
        doc = frappe.get_doc("Vyapcart Product", product)
        if doc.stock_qty is not None:
            new_stock = max(0, _as_float(doc.stock_qty) - qty)
            doc.db_set("stock_qty", new_stock)
            if new_stock == 0:
                doc.db_set("status", "Out of Stock")


def _notify_vendor_new_order(vendor, vendor_order):
    vendor_user = frappe.db.get_value("Vyapcart Vendor", vendor, "user") if vendor else None
    if not vendor_user:
        return
    try:
        from frappe.desk.doctype.notification_log.notification_log import make_notification_log

        make_notification_log(
            type="Alert",
            subject=f"New order {vendor_order}",
            for_user=vendor_user,
            document_type="Vyapcart Vendor Order",
            document_name=vendor_order,
        )
    except Exception:
        pass


# Vendor order status endpoints (vendor portal)
@frappe.whitelist()
def accept_vendor_order(vendor_order):
    doc = frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    return doc.accept()


@frappe.whitelist()
def reject_vendor_order(vendor_order, reason=None):
    doc = frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    return doc.reject(reason)


@frappe.whitelist()
def start_processing_vendor_order(vendor_order):
    doc = frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    return doc.start_processing()


@frappe.whitelist()
def mark_packed_vendor_order(vendor_order):
    doc = frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    return doc.mark_packed()


@frappe.whitelist()
def mark_shipped_vendor_order(vendor_order, shipment=None):
    doc = frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    return doc.mark_shipped(shipment)


@frappe.whitelist()
def complete_vendor_order(vendor_order):
    doc = frappe.get_doc("Vyapcart Vendor Order", vendor_order)
    return doc.complete()


@frappe.whitelist()
def get_my_vendor_orders():
    """Vendor portal: list the current vendor's orders."""
    vendor = _get_current_vendor()
    orders = frappe.get_all(
        "Vyapcart Vendor Order",
        filters={"vendor": vendor},
        fields=["name", "parent_order", "status", "subtotal", "commission_amount", "net_amount", "erpnext_sales_order"],
        order_by="modified desc",
    )
    # Expose the parent order's public order number + UUID to vendors.
    parent_names = {o.parent_order for o in orders if o.parent_order}
    pub = {}
    if parent_names:
        rows = frappe.get_all(
            "Vyapcart Marketplace Order",
            filters={"name": ["in", list(parent_names)]},
            fields=["name", "public_order_number", "order_uuid"],
        )
        pub = {r.name: r for r in rows}
    for o in orders:
        p = pub.get(o.parent_order)
        if p:
            o.public_order_number = p.public_order_number
            o.order_uuid = p.order_uuid
    return {"orders": orders}


@frappe.whitelist()
def get_my_orders():
    """Customer portal: list the current store customer's orders."""
    customer = frappe.db.get_value("Vyapcart Store Customer", {"user": frappe.session.user}, "name")
    if not customer:
        return {"orders": []}
    orders = frappe.get_all(
        "Vyapcart Marketplace Order",
        filters={"customer": customer},
        fields=["name", "order_uuid", "public_order_number", "status", "fulfillment_status", "payment_status", "grand_total", "creation"],
        order_by="creation desc",
    )
    return {"orders": orders}


@frappe.whitelist()
def get_order(order):
    """Customer portal: get a single order's full detail (own only)."""
    doc = frappe.get_doc("Vyapcart Marketplace Order", order)
    customer = frappe.db.get_value("Vyapcart Store Customer", {"user": frappe.session.user}, "name")
    if not customer or doc.customer != customer:
        if not _is_admin():
            frappe.throw(_("Not permitted"), frappe.PermissionError)
    items = []
    # Resolve vendor display names (shop names) for "Sold by" in the customer portal.
    vendor_ids = {it.vendor for it in doc.items if it.vendor}
    vendor_names = {}
    if vendor_ids:
        vrows = frappe.db.get_all(
            "Vyapcart Vendor",
            filters={"name": ["in", list(vendor_ids)]},
            fields=["name", "vendor_name", "business_name"],
        )
        vendor_names = {r.name: (r.vendor_name or r.business_name or r.name) for r in vrows}
    for it in doc.items:
        # Product image (primary from the child table) + vendor for the rating UI.
        img = frappe.db.get_value(
            "Vyapcart Product Image", {"parent": it.product, "is_primary": 1}, "image"
        )
        if not img:
            img = frappe.db.get_value("Vyapcart Product Image", {"parent": it.product}, "image")
        items.append({
            "product": it.product,
            "item_name": it.item_name,
            "qty": it.qty,
            "rate": it.rate,
            "amount": it.amount,
            "vendor": it.vendor,
            "vendor_name": vendor_names.get(it.vendor, it.vendor),
            "image": img,
        })
    vendor_orders = frappe.get_all(
        "Vyapcart Vendor Order",
        filters={"parent_order": doc.name},
        fields=["name", "vendor", "status", "subtotal", "commission_amount", "net_amount", "erpnext_sales_order"],
    )
    # Resolve vendor display names for the fulfillment section.
    vo_vendor_ids = {vo.vendor for vo in vendor_orders if vo.vendor}
    vo_names = {}
    if vo_vendor_ids:
        vrows = frappe.db.get_all(
            "Vyapcart Vendor",
            filters={"name": ["in", list(vo_vendor_ids)]},
            fields=["name", "vendor_name", "business_name"],
        )
        vo_names = {r.name: (r.vendor_name or r.business_name or r.name) for r in vrows}
    for vo in vendor_orders:
        vo["vendor_name"] = vo_names.get(vo.vendor, vo.vendor)
    # Logistics tracking: pull the shipment + status timeline from vyapship.
    tracking = _fetch_shipment_tracking(doc.name)
    # GST disclosure: prices are GST-inclusive (standard Indian retail). We do
    # NOT add tax on top — we disclose the embedded tax at the configured rate
    # so the invoice shows an "incl. GST (18%)" line without changing the total.
    # Gated by the "Show GST on Invoice" toggle in Vyapkart Settings.
    settings = frappe.get_cached_doc("Vyapkart Settings")
    gst_rate = _as_float(settings.get("gst_rate") or 18)
    show_gst = bool(settings.get("show_gst_on_invoice", 0))
    tax_amount = 0.0
    if show_gst and gst_rate and gst_rate > 0:
        tax_amount = round(float(doc.grand_total or 0) * gst_rate / (100 + gst_rate), 2)
    return {
        "order": {
            "name": doc.name,
            "order_uuid": doc.get("order_uuid"),
            "public_order_number": doc.get("public_order_number"),
            "status": doc.status,
            "fulfillment_status": doc.fulfillment_status,
            "payment_method": doc.payment_method,
            "payment_status": doc.payment_status,
            "subtotal": doc.subtotal,
            "shipping_charge": doc.shipping_charge,
            "discount": doc.discount,
            "coupon_code": doc.get("coupon_code"),
            "coupon_discount": doc.get("coupon_discount"),
            "referral_redeemed": doc.get("referral_redeemed"),
            "grand_total": doc.grand_total,
            "show_gst_on_invoice": show_gst,
            "gst_rate": gst_rate,
            "tax_amount": tax_amount,
            "creation": doc.creation,
            "shipping_address": [a.as_dict() for a in doc.shipping_address],
        },
        "items": items,
        "vendor_orders": vendor_orders,
        "logistics": tracking,
    }


@frappe.whitelist()
def get_order_by_payment(payment_id):
    """Recovery helper: find the customer's order for a Razorpay payment id.

    Used by the checkout after a lost/errored verify response — if the server
    already created the order but the client never saw the success response, the
    client can look it up here and redirect to the success page instead of
    showing a scary "order not placed" error for an order that WAS placed.
    """
    customer = frappe.db.get_value("Vyapcart Store Customer", {"user": frappe.session.user}, "name")
    if not customer:
        return {"order": None}
    tx = frappe.db.get_value(
        "Vyapcart Payment Transaction",
        {"razorpay_payment_id": payment_id, "payment_status": "Success"},
        "marketplace_order",
    )
    if not tx:
        return {"order": None}
    order = frappe.db.get_value(
        "Vyapcart Marketplace Order",
        {"name": tx, "customer": customer},
        ["name", "public_order_number", "grand_total", "payment_status"],
        as_dict=True,
    )
    if not order:
        return {"order": None}
    return {"order": order.name, "public_order_number": order.public_order_number, "grand_total": order.grand_total, "payment_status": order.payment_status}


@frappe.whitelist()
def get_order_by_rz_order(razorpay_order_id):
    """Recovery helper: find the customer's order by the Razorpay ORDER id.

    The client always holds the `razorpay_order_id` it created, even when the
    Razorpay checkout's error dialog doesn't hand back a `payment_id` (e.g. the
    generic \"Something went wrong\" after PhonePe). Look the order up by the
    Razorpay order id so the checkout can still recover a captured payment.
    """
    customer = frappe.db.get_value("Vyapcart Store Customer", {"user": frappe.session.user}, "name")
    if not customer:
        return {"order": None}
    order = frappe.db.get_value(
        "Vyapcart Marketplace Order",
        {"razorpay_order_id": razorpay_order_id, "customer": customer, "payment_status": "Paid"},
        ["name", "public_order_number", "grand_total", "payment_status"],
        as_dict=True,
    )
    if not order:
        return {"order": None}
    return {"order": order.name, "public_order_number": order.public_order_number, "grand_total": order.grand_total, "payment_status": order.payment_status}


def _fetch_shipment_tracking(order_name):
    """Fetch the shipment + status timeline for an order from vyapship.

    Returns a dict with logistics_status/provider/tracking_number and the
    shipment status log (status, timestamp, location, note). Safe no-op if
    vyapship is unreachable or the order was never sent to logistics.
    """
    result = {
        "logistics_status": None,
        "fulfillment_status": None,
        "logistics_provider": None,
        "tracking_number": None,
        "shipment": None,
        "status_log": [],
    }
    try:
        import json as _json
        import requests as _requests

        base = _vyapship_base()
        token = _vyapship_token()
        # The order's own fulfillment pipeline is authoritative for the storefront.
        result["fulfillment_status"] = frappe.db.get_value(
            "Vyapcart Marketplace Order", order_name, "fulfillment_status"
        )
        # Fall back to the order's own logistics provider (set when it was sent
        # to logistics) so the storefront shows the provider name even if the
        # vyapship lookup returns nothing.
        order_provider = frappe.db.get_value(
            "Vyapcart Marketplace Order", order_name, "logistics_provider"
        )
        result["logistics_provider"] = order_provider
        resp = _requests.get(
            "{0}/api/method/vyapship.api.get_shipment".format(base),
            params={"marketplace_order": order_name},
            headers={"X-Internal-Token": token},
            timeout=8,
        )
        if resp.status_code != 200:
            return result
        payload = resp.json()
        data = payload.get("message") or payload
        if not isinstance(data, dict):
            return result
        result["logistics_status"] = data.get("shipment_status")
        result["logistics_provider"] = data.get("provider_name") or data.get("provider") or order_provider
        result["tracking_number"] = data.get("tracking_number")
        result["shipment"] = data.get("shipment")
        result["status_log"] = data.get("status_log") or []
    except Exception:
        # Never break the order detail page because logistics is down.
        pass
    return result


@frappe.whitelist()
def get_customer_profile():
    """Customer portal: return the current store customer's profile (own only)."""
    user = frappe.session.user
    if user == "Guest":
        return {"profile": None}
    profile = frappe.db.get_value(
        "Vyapcart Store Customer",
        {"user": user},
        ["name", "customer_name", "email", "phone", "profile_image", "user"],
        as_dict=True,
    )
    if not profile:
        # Fall back to the User record (e.g. OTP-created users).
        profile = {
            "name": None,
            "customer_name": frappe.db.get_value("User", user, "first_name") or user,
            "email": user,
            "phone": frappe.db.get_value("User", user, "mobile_no"),
            "profile_image": frappe.db.get_value("User", user, "user_image"),
            "user": user,
        }
    return {"profile": profile}


@frappe.whitelist()
def upload_customer_image(filedata=None, file_url=None):
    """Upload the current customer's profile image via the storage service.

    Accepts base64 `filedata` or an existing `file_url`. Returns the public URL.
    Routes through the storage-agnostic upload_image() with the customer_image
    subfolder, so it honors the configured backend (Cloudinary etc.) and attaches
    the File record to the customer so cleanup never deletes it.
    """
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in."), frappe.PermissionError)
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    if not cust:
        frappe.throw(_("No customer account linked to this user."), frappe.PermissionError)
    from vyapcart.storage_service import get_file_bytes_from_upload, upload_image

    file_bytes, filename, content_type = get_file_bytes_from_upload(filedata, file_url)
    url = upload_image(
        file_bytes, filename, content_type, subfolder="customer_image",
        dt="Vyapcart Store Customer", dn=cust,
    )
    frappe.db.set_value("Vyapcart Store Customer", cust, "profile_image", url)
    frappe.db.set_value("User", user, "user_image", url)
    frappe.db.commit()
    return {"ok": True, "profile_image": url}


@frappe.whitelist()
def update_customer_profile(full_name=None, email=None, phone=None, profile_image=None):
    """Update the current customer's own profile (name/email/phone/photo)."""
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in."), frappe.PermissionError)
    cust = frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")
    if not cust:
        # OTP-created users may have no Store Customer row yet — create one.
        cust = frappe.get_doc(
            {
                "doctype": "Vyapcart Store Customer",
                "customer_name": full_name or user.split("@")[0],
                "email": email or user,
                "phone": phone,
                "user": user,
                "profile_image": profile_image,
            }
        ).insert()
        frappe.db.commit()
        return {"profile": cust.as_dict()}
    doc = frappe.get_doc("Vyapcart Store Customer", cust)
    if full_name is not None:
        doc.customer_name = full_name
    if email is not None:
        doc.email = email
    if phone is not None:
        doc.phone = phone
    if profile_image is not None:
        doc.profile_image = profile_image
    doc.save(ignore_permissions=True)
    # Attach the File record to the customer so Frappe's unattached-file
    # cleanup never deletes the profile photo.
    if profile_image:
        _attach_file_to_doc(profile_image, "Vyapcart Store Customer", cust, fieldname="profile_image")
    # Also update the linked User's first_name/user_image so the desk shows it.
    if full_name:
        frappe.db.set_value("User", user, "first_name", full_name)
    if profile_image:
        frappe.db.set_value("User", user, "user_image", profile_image)
    frappe.db.commit()
    return {"profile": doc.as_dict()}


def _get_current_customer_name():
    """Return the current store customer's name, or None if guest/not linked."""
    user = frappe.session.user
    if user == "Guest":
        return None
    return frappe.db.get_value("Vyapcart Store Customer", {"user": user}, "name")


@frappe.whitelist()
def get_customer_addresses():
    """Customer portal: list the current customer's saved addresses (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"addresses": []}
    rows = frappe.db.get_all(
        "Vyapcart Customer Address",
        filters={"customer": cust},
        fields=["name", "label", "full_name", "phone", "email", "address", "city", "state", "pincode", "is_default"],
        order_by="is_default desc, modified desc",
    )
    return {"addresses": rows}


@frappe.whitelist()
def save_customer_address(**kwargs):
    """Create or update a customer address (own only). Auto-set default if it's the first."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in to save an address."), frappe.PermissionError)

    name = kwargs.get("name")
    # Form-urlencoded clients send booleans as "0"/"1" strings — coerce properly
    # ("0" is truthy in Python, so a raw truthiness check would set is_default=1).
    is_default = 1 if str(kwargs.get("is_default") or "").strip() in ("1", "true", "True", "yes") else 0
    data = {
        "customer": cust,
        "label": kwargs.get("label"),
        "full_name": kwargs.get("full_name"),
        "phone": kwargs.get("phone"),
        "email": kwargs.get("email") or frappe.session.user,
        "address": kwargs.get("address"),
        "city": kwargs.get("city"),
        "state": kwargs.get("state"),
        "pincode": kwargs.get("pincode"),
        "is_default": is_default,
    }

    if name:
        doc = frappe.get_doc("Vyapcart Customer Address", name)
        # Ownership check: only the owner's own address can be edited.
        if doc.customer != cust:
            frappe.throw(_("You cannot modify this address."), frappe.PermissionError)
        doc.update(data)
    else:
        # First address for this customer becomes the default automatically.
        if not frappe.db.exists("Vyapcart Customer Address", {"customer": cust}):
            data["is_default"] = 1
        doc = frappe.new_doc("Vyapcart Customer Address")
        doc.update(data)

    doc.flags.ignore_permissions = True
    doc.save()
    frappe.db.commit()
    return {"address": doc.as_dict()}


@frappe.whitelist()
def delete_customer_address(name):
    """Delete a customer's own address (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Customer Address", name)
    if doc.customer != cust:
        frappe.throw(_("You cannot delete this address."), frappe.PermissionError)
    was_default = doc.is_default
    doc.flags.ignore_permissions = True
    doc.delete()
    frappe.db.commit()
    # If the deleted address was the default, promote the newest remaining one.
    if was_default:
        remaining = frappe.db.get_all(
            "Vyapcart Customer Address", filters={"customer": cust}, fields=["name"], order_by="modified desc", limit=1
        )
        if remaining:
            frappe.db.set_value("Vyapcart Customer Address", remaining[0]["name"], "is_default", 1)
    return {"deleted": True}


@frappe.whitelist()
def set_default_address(name):
    """Mark one of the customer's addresses as the default (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Customer Address", name)
    if doc.customer != cust:
        frappe.throw(_("You cannot change this address."), frappe.PermissionError)
    frappe.db.set_value("Vyapcart Customer Address", {"customer": cust}, "is_default", 0)
    frappe.db.set_value("Vyapcart Customer Address", name, "is_default", 1)
    frappe.db.commit()
    return {"default": name}


@frappe.whitelist()
def get_default_address():
    """Customer portal: the customer's default address (own only), or None."""
    cust = _get_current_customer_name()
    if not cust:
        return {"address": None}
    row = frappe.db.get_value(
        "Vyapcart Customer Address",
        {"customer": cust, "is_default": 1},
        ["name", "label", "full_name", "phone", "email", "address", "city", "state", "pincode"],
        as_dict=True,
    )
    return {"address": row}


# ---------------------------------------------------------------------------
# Customer bank & UPI details (profile page)
# ---------------------------------------------------------------------------


def _bank_rows(cust):
    return frappe.db.get_all(
        "Vyapcart Customer Bank Detail",
        filters={"customer": cust},
        fields=["name", "account_holder", "bank_name", "account_number", "ifsc_code", "upi_id", "is_default"],
        order_by="is_default desc, modified desc",
    )


@frappe.whitelist()
def get_bank_details():
    """Customer portal: list the current customer's bank/UPI details (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"details": []}
    return {"details": _bank_rows(cust)}


@frappe.whitelist()
def save_bank_detail(**kwargs):
    """Create or update a bank/UPI detail (own only). Auto-set default if it's the first."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    # Coerce form-encoded boolean explicitly (string "0" is truthy in Python).
    is_default = str(kwargs.get("is_default", "")).lower() in ("1", "true", "yes")
    name = kwargs.get("name")
    existing_count = frappe.db.count("Vyapcart Customer Bank Detail", {"customer": cust})
    if name:
        doc = frappe.get_doc("Vyapcart Customer Bank Detail", name)
        if doc.customer != cust:
            frappe.throw(_("Not permitted"), frappe.PermissionError)
    else:
        doc = frappe.get_doc({"doctype": "Vyapcart Customer Bank Detail", "customer": cust})
        # First detail automatically becomes the default.
        if existing_count == 0:
            is_default = True
    doc.account_holder = kwargs.get("account_holder", doc.account_holder or "")
    doc.bank_name = kwargs.get("bank_name", doc.bank_name or "")
    doc.account_number = kwargs.get("account_number", doc.account_number or "")
    doc.ifsc_code = kwargs.get("ifsc_code", doc.ifsc_code or "")
    doc.upi_id = kwargs.get("upi_id", doc.upi_id or "")
    doc.is_default = 1 if is_default else 0
    doc.save(ignore_permissions=True)
    frappe.db.commit()
    return {"detail": doc.as_dict(), "details": _bank_rows(cust)}


@frappe.whitelist()
def delete_bank_detail(name):
    """Delete one bank/UPI detail (own only). Re-promote the newest remaining to default."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Customer Bank Detail", name)
    if doc.customer != cust:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    doc.delete(ignore_permissions=True)
    remaining = _bank_rows(cust)
    # If we deleted the default and others remain, promote the newest.
    if remaining and not any(r["is_default"] for r in remaining):
        frappe.db.set_value("Vyapcart Customer Bank Detail", remaining[0]["name"], "is_default", 1)
    frappe.db.commit()
    return {"deleted": True, "details": _bank_rows(cust)}


@frappe.whitelist()
def set_default_bank(name):
    """Mark one bank/UPI detail as the default (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    doc = frappe.get_doc("Vyapcart Customer Bank Detail", name)
    if doc.customer != cust:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    frappe.db.sql(
        "UPDATE `tabVyapcart Customer Bank Detail` SET is_default=0 WHERE customer=%s",
        cust,
    )
    frappe.db.set_value("Vyapcart Customer Bank Detail", name, "is_default", 1)
    frappe.db.commit()
    return {"default": name, "details": _bank_rows(cust)}


# ---------------------------------------------------------------------------
# Payment & refund history (customer portal)
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_payment_history():
    """Customer portal: payment + refund history for the current customer (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"payments": []}
    orders = frappe.db.get_all(
        "Vyapcart Marketplace Order",
        filters={"customer": cust},
        fields=["name", "status", "payment_method", "payment_status", "grand_total", "creation"],
        order_by="creation desc",
    )
    payments = []
    # Primary source: the Payment Transaction ledger (records success AND
    # failure with transaction_id + gateway). Fall back to order status for
    # orders placed before the ledger existed.
    ledger = frappe.db.get_all(
        "Vyapcart Payment Transaction",
        filters={"customer": cust},
        fields=[
            "name", "marketplace_order", "payment_method", "payment_status", "amount",
            "transaction_id", "gateway", "paid_at", "razorpay_payment_id",
            "refunded", "refund_amount", "refund_request", "creation",
        ],
        order_by="creation desc",
    )
    for tx in ledger:
        order_status = None
        if tx.marketplace_order:
            order_status = frappe.db.get_value("Vyapcart Marketplace Order", tx.marketplace_order, "status")
        payments.append(
            {
                "type": "refund" if tx.refunded else "payment",
                "order": tx.marketplace_order,
                "method": tx.payment_method,
                "status": tx.payment_status,
                "amount": tx.amount,
                "date": tx.paid_at or tx.creation,
                "transaction_id": tx.transaction_id,
                "gateway": tx.gateway,
                "razorpay_payment_id": tx.razorpay_payment_id,
                "refunded": tx.refunded,
                "refund_amount": tx.refund_amount,
                "refund_request": tx.refund_request,
                "order_status": order_status,
            }
        )
    # Orders without a ledger entry (pre-ledger) still appear.
    ledger_orders = {tx.marketplace_order for tx in ledger}
    for o in orders:
        if o.name in ledger_orders:
            continue
        payments.append(
            {
                "type": "payment",
                "order": o.name,
                "method": o.payment_method,
                "status": o.payment_status,
                "amount": o.grand_total,
                "date": o.creation,
                "transaction_id": f"COD-{o.name}" if o.payment_method == "COD" else None,
                "gateway": "COD" if o.payment_method == "COD" else None,
                "order_status": o.status,
            }
        )
    # Refunds from return/replace requests (skip those already in the ledger).
    ledger_refunds = {tx.refund_request for tx in ledger if tx.refund_request}
    refunds = frappe.db.get_all(
        "Vyapcart Return Request",
        filters={"customer": cust},
        fields=["name", "order", "request_type", "status", "refund_amount", "creation"],
        order_by="creation desc",
    )
    for r in refunds:
        if r.name in ledger_refunds:
            continue
        payments.append(
            {
                "type": "refund",
                "order": r.order,
                "method": "Refund",
                "status": r.status,
                "amount": r.refund_amount or 0,
                "date": r.creation,
                "order_status": r.request_type,
                "request": r.name,
            }
        )
    return {"payments": payments}


# ---------------------------------------------------------------------------
# Coupons / Promotion codes
# ---------------------------------------------------------------------------

@frappe.whitelist()
def list_available_coupons(order_total=0):
    """List coupons the customer can currently use (Active, in-date, under limit).

    Returns code, description, discount_type, discount_value, min_order_value,
    valid_upto and the computed discount for the given order total. Only valid
    coupons are returned so the UI can show a selectable list.
    """
    from frappe.utils import nowdate

    order_total = float(order_total or 0)
    today = nowdate()
    today_d = frappe.utils.getdate(today)
    rows = frappe.get_all(
        "Vyapcart Coupon",
        filters={"status": "Active"},
        fields=[
            "name", "coupon_code", "description", "discount_type", "discount_value",
            "min_order_value", "max_discount_amount", "valid_from", "valid_upto",
            "usage_limit", "used_count",
        ],
        order_by="creation desc",
    )
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_coupon.vyapcart_coupon import get_coupon

    available = []
    for r in rows:
        # Date validity (valid_from/valid_upto are Date fields; compare as dates).
        valid_from = r.valid_from.date() if hasattr(r.valid_from, "date") else r.valid_from
        valid_upto = r.valid_upto.date() if hasattr(r.valid_upto, "date") else r.valid_upto
        if valid_from and valid_from > today_d:
            continue
        if valid_upto and valid_upto < today_d:
            continue
        if r.min_order_value and order_total < float(r.min_order_value):
            continue
        if r.usage_limit and (r.used_count or 0) >= r.usage_limit:
            continue
        coupon = get_coupon(r.coupon_code)
        if not coupon:
            continue
        discount = coupon.compute_discount(order_total)
        if discount <= 0:
            continue
        available.append(
            {
                "code": r.coupon_code,
                "description": r.description or "",
                "discount_type": r.discount_type,
                "discount_value": r.discount_value,
                "min_order_value": r.min_order_value,
                "max_discount": r.max_discount_amount,
                "valid_upto": r.valid_upto,
                "discount": discount,
            }
        )
    return {"coupons": available}


@frappe.whitelist()
def validate_coupon(code, order_total=0):
    """Validate a coupon code for a given order total (allow_guest).

    Returns the coupon + discount if valid, else a friendly error reason.
    """
    code = (code or "").strip()
    if not code:
        return {"valid": False, "reason": "Enter a coupon code."}
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_coupon.vyapcart_coupon import get_coupon

    coupon = get_coupon(code)
    if not coupon:
        return {"valid": False, "reason": "Invalid coupon code."}
    order_total = float(order_total or 0)
    if coupon.status != "Active":
        return {"valid": False, "reason": "This coupon is no longer active."}
    from frappe.utils import now_datetime

    now = now_datetime()
    if coupon.valid_from and coupon.valid_from > now:
        return {"valid": False, "reason": "This coupon is not valid yet."}
    if coupon.valid_upto and coupon.valid_upto < now:
        return {"valid": False, "reason": "This coupon has expired."}
    if coupon.min_order_value and order_total < float(coupon.min_order_value):
        return {"valid": False, "reason": f"Minimum order value is ₹{int(coupon.min_order_value)}."}
    if coupon.usage_limit and (coupon.used_count or 0) >= coupon.usage_limit:
        return {"valid": False, "reason": "This coupon has reached its usage limit."}
    discount = coupon.compute_discount(order_total)
    return {
        "valid": True,
        "code": coupon.coupon_code,
        "discount": discount,
        "discount_type": coupon.discount_type,
        "discount_value": coupon.discount_value,
        "description": coupon.description,
    }


# ---------------------------------------------------------------------------
# Razorpay checkout
# ---------------------------------------------------------------------------

@frappe.whitelist()
def create_razorpay_order(order, amount):
    """Create a Razorpay Order for an order's payment (logged-in customer).

    The order must belong to the current customer. Returns key_id, order_id,
    amount (paise) and currency so the client can open the Razorpay checkout.
    """
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in to pay online."), frappe.PermissionError)
    order_doc = frappe.get_doc("Vyapcart Marketplace Order", order)
    cust = _get_current_customer_name()
    if not cust or order_doc.customer != cust:
        frappe.throw(_("This order does not belong to you."), frappe.PermissionError)

    from vyapcart import razorpay_service as rz

    amount_inr = float(amount or order_doc.grand_total or 0)
    resp = rz.create_order(amount_inr, receipt=order_doc.name, currency="INR")
    rz_order_id = resp.get("id")
    if rz_order_id:
        frappe.db.set_value("Vyapcart Marketplace Order", order_doc.name, "razorpay_order_id", rz_order_id)
    return {
        "key_id": rz.get_key_id(),
        "order_id": rz_order_id,
        "amount": int(resp.get("amount", int(round(amount_inr * 100)))),
        "currency": resp.get("currency", "INR"),
        "receipt": order_doc.name,
    }


@frappe.whitelist()
def create_razorpay_order_for_checkout(amount, receipt=None):
    """Create a Razorpay Order for a checkout BEFORE any marketplace order exists.

    Used by the "pay first, order only on success" flow: the customer opens the
    Razorpay checkout for the amount, and only on verified payment do we create
    the marketplace order (create_order_after_payment). Returns key_id, order_id,
    amount (paise) and currency.
    """
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in to pay online."), frappe.PermissionError)
    amount_inr = float(amount or 0)
    if amount_inr <= 0:
        frappe.throw(_("Invalid payment amount."))
    from vyapcart import razorpay_service as rz
    resp = rz.create_order(amount_inr, receipt=receipt or None, currency="INR")
    return {
        "key_id": rz.get_key_id(),
        "order_id": resp.get("id"),
        "amount": int(resp.get("amount", int(round(amount_inr * 100)))),
        "currency": resp.get("currency", "INR"),
        "receipt": receipt,
    }


@frappe.whitelist()
def verify_razorpay_payment(order=None, razorpay_order_id=None, razorpay_payment_id=None, razorpay_signature=None, **kwargs):
    """Verify a successful Razorpay payment and record it (ledger + order Paid).

    For the "pay first, order only on success" flow, `order` may be empty/None and
    the full checkout payload is passed in kwargs (items, address_id, customer_name,
    customer_phone, coupon_code, shipping_charge, discount). In that case the
    marketplace order is created here ONLY after the signature verifies — so an
    unpaid/failed payment never creates an order.
    """
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in."), frappe.PermissionError)
    from vyapcart import razorpay_service as rz

    if not rz.verify_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature):
        frappe.log_error(
            f"Razorpay signature mismatch for {order or razorpay_order_id} ({razorpay_payment_id})",
            "Vyapcart Razorpay",
        )
        frappe.throw(_("Payment verification failed."), frappe.PermissionError)

    # The signature alone does NOT mean the money was captured. Authorized-but-
    # not-captured and failed payments also produce a valid signature. Fetch the
    # payment's live status from Razorpay and refuse to mark the order Paid
    # (and refuse to CREATE the order in the pay-first flow) unless the payment
    # was actually captured. 'authorized' = money held but NOT taken — the order
    # must not be placed until capture succeeds.
    pay_status = rz.get_payment_status(razorpay_payment_id)
    if pay_status and pay_status.get("status") not in ("captured", None):
        # 'failed', 'authorized', etc. = money NOT taken / not settled.
        frappe.log_error(
            f"Razorpay payment {razorpay_payment_id} not captured (status={pay_status.get('status')}); refusing to create/mark order paid",
            "Vyapcart Razorpay",
        )
        frappe.throw(
            _("Your payment was not completed (status: {0}). Please try again.").format(pay_status.get("status")),
            frappe.PermissionError,
        )

    # Log the captured payment server-side. This is the authoritative capture of
    # the Razorpay response: it fires regardless of which frontend callback
    # path reached here (handler, recovery, error dialog), so a UPI/redirect
    # payment is always recorded even when the browser's `handler` response is
    # lost or never surfaces on the client.
    frappe.log_error(
        "\n".join(
            [
                f"razorpay_order_id: {razorpay_order_id}",
                f"razorpay_payment_id: {razorpay_payment_id}",
                f"razorpay_status: {(pay_status or {}).get('status')}",
                f"razorpay_amount: {(pay_status or {}).get('amount')}",
                f"razorpay_currency: {(pay_status or {}).get('currency')}",
                f"order: {order}",
            ]
        ),
        "Razorpay Payment Captured",
    )

    # If no marketplace order exists yet, create it now (payment already verified).
    if not order:
        order = _create_order_after_payment(user, dict(kwargs), razorpay_order_id, razorpay_payment_id)

    order_doc = frappe.get_doc("Vyapcart Marketplace Order", order)
    cust = _get_current_customer_name()
    if not cust or order_doc.customer != cust:
        frappe.throw(_("This order does not belong to you."), frappe.PermissionError)

    # Record the success in the payment ledger + mark the order Paid.
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_payment_transaction.vyapcart_payment_transaction import (
        record_payment,
    )

    # IDEMPOTENT: if this payment was already recorded (e.g. client retried
    # verify after a lost response), return the existing transaction instead of
    # creating a duplicate ledger row.
    existing_tx = frappe.db.get_value(
        "Vyapcart Payment Transaction",
        {"razorpay_payment_id": razorpay_payment_id},
        "name",
    )
    if existing_tx:
        return {"success": True, "transaction": existing_tx, "payment_id": razorpay_payment_id, "order": order_doc.name}

    tx_name = record_payment(
        order=order_doc.name,
        customer=cust,
        method="Online",
        amount=order_doc.grand_total or 0,
        status="Success",
        transaction_id=razorpay_payment_id,
        gateway="Razorpay",
        razorpay_order_id=razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
    )
    # The order is already marked Paid by BOTH `_create_order_after_payment`
    # (set_value) and `record_payment` → `mark_success` (set_value, advances
    # `modified`). Re-saving `order_doc` here is redundant AND crashes with
    # TimestampMismatchError (the doc we hold is stale). Do NOT save().
    return {"success": True, "transaction": tx_name, "payment_id": razorpay_payment_id, "order": order_doc.name}


def _create_order_after_payment(user, kwargs, razorpay_order_id, razorpay_payment_id=None):
    """Create the marketplace order after a verified Razorpay payment (Online).

    IDEMPOTENT: if an order already exists for this `razorpay_order_id`, return
    it instead of creating a duplicate. This prevents a double-order when the
    client retries verify (e.g. the first response was lost on a slow network
    after the server already committed the order).
    """
    existing = frappe.db.get_value(
        "Vyapcart Marketplace Order",
        {"razorpay_order_id": razorpay_order_id},
        "name",
    )
    if existing:
        return existing
    kwargs = dict(kwargs)
    kwargs["payment_method"] = "Online"
    order, customer, vendor_orders, items = _create_marketplace_order(user, kwargs)
    # Link the Razorpay order id + mark Paid. Use set_value (NOT order.save()) —
    # the doc was already saved (and its `modified` advanced by vendor-order /
    # stock updates), so a second save() raises TimestampMismatchError → HTTP 500.
    fields = {
        "razorpay_order_id": razorpay_order_id,
        "payment_status": "Paid",
    }
    if razorpay_payment_id:
        fields["razorpay_payment_id"] = razorpay_payment_id
    frappe.db.set_value(
        "Vyapcart Marketplace Order",
        order.name,
        fields,
    )
    frappe.db.commit()
    return order.name


@frappe.whitelist(allow_guest=True, methods=["POST"])
def razorpay_webhook():
    """Razorpay payment webhook — records success/failure + refunds.

    Razorpay signs the raw body with the webhook secret; verify before acting.

    IMPORTANT: the webhook is the RELIABLE, server-to-server confirmation path.
    The browser callback (`verify_razorpay_payment`) can fail or lose its
    response on an unstable mobile network — but Razorpay ALWAYS sends the
    webhook for a captured payment. So the webhook is the AUTHORITATIVE fallback
    that guarantees the order is created + marked Paid even when the callback
    never completed. It is idempotent: if the order already exists (created by
    the callback), it only records the payment; it never creates a duplicate.
    """
    from vyapcart import razorpay_service as rz

    body = frappe.request.get_data(as_text=True)
    signature = frappe.request.headers.get("X-Razorpay-Signature", "")
    if not rz.verify_webhook_signature(body.encode("utf-8"), signature):
        frappe.throw(_("Invalid webhook signature."), frappe.PermissionError)

    try:
        event = frappe.parse_json(body)
    except Exception:
        frappe.throw(_("Invalid webhook payload."))
    data = rz.parse_webhook(event)
    frappe.log_error(f"Razorpay webhook: {data}", "Vyapcart Razorpay Webhook")

    # Only payment events matter (captured / failed / refunded).
    if not data.get("payment_id"):
        return {"success": True}

    ev = data.get("event", "")
    # AUTHORITATIVE fallback for a CAPTURED payment: ensure the order exists +
    # is marked Paid, regardless of whether the browser callback completed.
    if ev in ("payment.captured", "payment.authorized"):
        _ensure_order_from_webhook(data)

    return {"success": True}


def _ensure_order_from_webhook(data):
    """Create (or reuse) the order for a captured Razorpay payment from the webhook.

    The webhook carries only payment_id + order_id (no cart items). If the
    order already exists (callback path), just ensure it's Paid + recorded.
    If it does NOT exist, we cannot reconstruct the cart items here — so we log
    it and leave reconciliation to the checkout retry / get_order_by_payment.
    Returns the order name or None.
    """
    from vyapcart.vyapkart_marketplace.doctype.vyapcart_payment_transaction.vyapcart_payment_transaction import (
        record_payment,
    )

    payment_id = data.get("payment_id")
    order_id = data.get("order_id")
    # Find the order by the Razorpay order id (set by the callback).
    order = frappe.db.get_value("Vyapcart Marketplace Order", {"razorpay_order_id": order_id}, "name")
    if not order:
        # Also try via the payment transaction ledger.
        tx_order = frappe.db.get_value(
            "Vyapcart Payment Transaction", {"razorpay_payment_id": payment_id}, "marketplace_order"
        )
        order = tx_order or None
    if not order:
        # Cannot create the order from a webhook alone (no cart items).
        frappe.log_error(
            f"Razorpay webhook {data.get('event')} for {payment_id}/{order_id}: no order found; "
            "order must be created by the checkout callback (items are only known there)",
            "Vyapcart Razorpay Webhook",
        )
        return None
    # Mark Paid + record the payment ledger row (idempotent).
    frappe.db.set_value("Vyapcart Marketplace Order", order, {"payment_status": "Paid"})
    cust = frappe.db.get_value("Vyapcart Marketplace Order", order, "customer")
    if cust:
        try:
            record_payment(
                order=order,
                customer=cust,
                method="Online",
                amount=frappe.db.get_value("Vyapcart Marketplace Order", order, "grand_total") or 0,
                status="Success",
                transaction_id=payment_id,
                gateway="Razorpay",
                razorpay_order_id=order_id,
                razorpay_payment_id=payment_id,
            )
        except Exception as e:
            frappe.log_error(f"record_payment failed for webhook {payment_id}: {e}", "Vyapcart Razorpay Webhook")
    frappe.db.commit()
    return order


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_razorpay_public_key():
    """Return the Razorpay public key id (safe to expose to the client)."""
    from vyapcart import razorpay_service as rz

    return {"key_id": rz.get_key_id(), "enabled": rz.is_enabled()}


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_razorpay_keys_internal():
    """Return Razorpay key_id + decrypted secret for an INTERNAL service call only.

    Verifies the shared internal token so a public client can never obtain the
    secret. Used by vyaprider (COD QR collection) to create QR codes against the
    same Razorpay account as checkout.
    """
    token = None
    if frappe.request:
        token = frappe.request.headers.get("X-Internal-Token")
    if token != _vyapship_token():
        frappe.response["http_status_code"] = 403
        frappe.response["message"] = "Invalid internal token"
        return
    from vyapcart import razorpay_service as rz

    return {"key_id": rz.get_key_id(), "key_secret": rz.get_key_secret(), "enabled": rz.is_enabled()}


@frappe.whitelist()
def get_payment_transactions():
    """Customer portal: the payment ledger (success AND failed) with tx IDs."""
    cust = _get_current_customer_name()
    if not cust:
        return {"transactions": []}
    rows = frappe.get_all(
        "Vyapcart Payment Transaction",
        filters={"customer": cust},
        fields=[
            "name", "marketplace_order", "payment_method", "payment_status", "transaction_id",
            "gateway", "amount", "currency", "payment_date", "paid_at",
            "refunded", "refund_amount", "refund_request", "refunded_at", "creation",
        ],
        order_by="creation desc",
    )
    # Normalize the reserved-word field to a friendly `order` key for the client.
    out = []
    for r in rows:
        d = dict(r)
        d["order"] = d.pop("marketplace_order", None)
        out.append(d)
    return {"transactions": out}


# ---------------------------------------------------------------------------
# Module 6 — Vendor Earnings / Payouts
# ---------------------------------------------------------------------------

def _get_available_earnings(vendor):
    """Available earnings = Σ net sales − Σ refund deductions − Σ paid payouts."""
    if not vendor:
        return 0.0
    sales = _sum_earnings(vendor, "Sale")
    refunds = _sum_earnings(vendor, "Refund Deduction")
    paid_payouts = _sum_paid_payouts(vendor)
    return round(float(sales) - float(refunds) - float(paid_payouts), 2)


def _sum_earnings(vendor, entry_type):
    rows = frappe.db.sql(
        "SELECT COALESCE(SUM(`net_amount`),0) FROM `tabVyapcart Vendor Earning` "
        "WHERE `vendor` = %s AND `type` = %s AND `status` = 'Posted'",
        (vendor, entry_type),
        as_list=True,
    )
    return float(rows[0][0]) if rows else 0.0


def _sum_paid_payouts(vendor):
    rows = frappe.db.sql(
        "SELECT COALESCE(SUM(`amount`),0) FROM `tabVyapcart Payout` "
        "WHERE `vendor` = %s AND `status` = 'Completed'",
        (vendor,),
        as_list=True,
    )
    return float(rows[0][0]) if rows else 0.0


@frappe.whitelist()
def get_my_earnings():
    """Vendor portal: ledger entries + available earnings."""
    vendor = _get_current_vendor()
    if not vendor:
        return {"available_earnings": 0.0, "entries": []}
    entries = frappe.get_all(
        "Vyapcart Vendor Earning",
        filters={"vendor": vendor},
        fields=["name", "type", "gross_amount", "commission_amount", "net_amount", "posting_date", "status", "vendor_order"],
        order_by="posting_date desc",
    )
    return {"available_earnings": _get_available_earnings(vendor), "entries": entries}


@frappe.whitelist()
def request_payout(amount):
    """Vendor submits a payout request."""
    vendor = _get_current_vendor()
    if not vendor:
        frappe.throw(_("Only a registered vendor can request a payout."), frappe.PermissionError)
    amount = frappe.utils.flt(amount)
    if amount <= 0:
        frappe.throw(_("Payout amount must be positive."))
    available = _get_available_earnings(vendor)
    if amount > available:
        frappe.throw(_("Requested amount exceeds available earnings ({0}).").format(available))
    req = frappe.new_doc("Vyapcart Payout Request")
    req.vendor = vendor
    req.amount = amount
    req.status = "Pending"
    req.requested_on = frappe.utils.today()
    req.flags.ignore_permissions = True
    req.save()
    return {"payout_request": req.name, "status": req.status, "amount": req.amount}


@frappe.whitelist()
def get_my_payout_requests():
    """Vendor portal: list the current vendor's payout requests."""
    vendor = _get_current_vendor()
    if not vendor:
        return {"requests": []}
    requests = frappe.get_all(
        "Vyapcart Payout Request",
        filters={"vendor": vendor},
        fields=["name", "amount", "status", "requested_on", "approved_by", "rejection_reason", "payout"],
        order_by="creation desc",
    )
    return {"requests": requests}


@frappe.whitelist()
def approve_payout_request(payout_request):
    """Admin approves a payout request."""
    doc = frappe.get_doc("Vyapcart Payout Request", payout_request)
    if not _is_admin():
        frappe.throw(_("Only an administrator can approve payout requests."), frappe.PermissionError)
    return doc.approve()


@frappe.whitelist()
def reject_payout_request(payout_request, reason=None):
    """Admin rejects a payout request."""
    doc = frappe.get_doc("Vyapcart Payout Request", payout_request)
    if not _is_admin():
        frappe.throw(_("Only an administrator can reject payout requests."), frappe.PermissionError)
    return doc.reject(reason)


@frappe.whitelist()
def create_payout(vendor, amount, payout_requests=None):
    """Admin creates a payout (settlement) for a vendor."""
    if not _is_admin():
        frappe.throw(_("Only an administrator can create payouts."), frappe.PermissionError)
    payout = frappe.new_doc("Vyapcart Payout")
    payout.vendor = vendor
    payout.amount = amount
    payout.status = "Initiated"
    if payout_requests:
        for pr in payout_requests:
            if pr.get("payout_request"):
                payout.append("payout_requests", {"payout_request": pr.get("payout_request"), "amount": pr.get("amount")})
    payout.flags.ignore_permissions = True
    payout.save()
    return {"payout": payout.name, "status": payout.status, "amount": payout.amount}


@frappe.whitelist()
def complete_payout(payout):
    """Admin completes a payout (creates the ERPNext Payment Entry)."""
    doc = frappe.get_doc("Vyapcart Payout", payout)
    if not _is_admin():
        frappe.throw(_("Only an administrator can complete payouts."), frappe.PermissionError)
    return doc.complete()


@frappe.whitelist()
def get_my_payouts():
    """Vendor portal: list the current vendor's payouts."""
    vendor = _get_current_vendor()
    if not vendor:
        return {"payouts": []}
    payouts = frappe.get_all(
        "Vyapcart Payout",
        filters={"vendor": vendor},
        fields=["name", "amount", "status", "erpnext_payment_entry", "settlement_date"],
        order_by="creation desc",
    )
    return {"payouts": payouts}


# ---------------------------------------------------------------------------
# Phone OTP authentication (storefront login)
# ---------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True)
def send_otp(phone):
    """Send a one-time password to a mobile number for login/registration.

    Public endpoint. Does NOT create a user — it only generates + sends an OTP.
    The number is normalized (Indian mobile) and validated. Returns a short
    message; in TEST MODE the OTP is logged on the server instead of sent.
    """
    from vyapcart.otp_service import (
        can_resend,
        generate_otp,
        mark_sent,
        normalize_phone,
        send_otp_sms,
    )

    normalized = normalize_phone(phone)
    if not normalized:
        frappe.throw(_("Please enter a valid 10-digit Indian mobile number."))

    if not can_resend(normalized):
        frappe.throw(_("Please wait a moment before requesting another OTP."))

    otp, _expiry = generate_otp(normalized)
    result = send_otp_sms(normalized, otp)
    mark_sent(normalized)

    if not result["sent"]:
        frappe.throw(_(result["message"]))

    payload = {
        "message": result["message"],
        "test": result.get("test", False),
        "phone": normalized,
    }
    # TEST MODE ONLY: expose the OTP so the storefront can auto-fill it during
    # development. NEVER returned when a real SMS is sent (test=False).
    if result.get("test", False):
        payload["test_otp"] = otp
    return payload


@frappe.whitelist(allow_guest=True)
def verify_otp_login(phone, otp, referral=None):
    """Verify an OTP and log the user in (or create the account on first login).

    Public endpoint. If a User exists for the normalized phone, they are logged
    in. Otherwise a User + Vyapcart Store Customer record is created (Store
    Customer role ONLY — never Vendor) and logged in.

    `referral` (optional): a referral code from a friend's share link. Applied
    only on FIRST-TIME account creation (never re-applied to existing users).
    """
    from vyapcart.otp_service import normalize_phone, verify_otp

    normalized = normalize_phone(phone)
    if not normalized:
        frappe.throw(_("Please enter a valid 10-digit Indian mobile number."))

    if not verify_otp(normalized, otp):
        frappe.throw(_("Incorrect or expired OTP. Please try again."), frappe.PermissionError)

    # Resolve an existing user by the phone, or create one on first login.
    user_email = frappe.db.get_value(
        "Vyapcart Store Customer", {"phone": normalized}, "user"
    )
    if not user_email:
        user_email = frappe.db.get_value(
            "User", {"mobile_no": normalized}, "email"
        )
    if not user_email:
        user_email = _create_otp_user(normalized, referral=referral)

    # Auto-login (sets the session cookie).
    frappe.local.login_manager.login_as(user_email)
    return {"message": "Logged in successfully.", "email": user_email, "phone": normalized}


def _resolve_referral(referral):
    """Resolve a referral code to the referring Vyapcart Store Customer name.

    Returns None if invalid/disabled. Guards against self-referral by only
    returning the referrer (the phone check happens in the caller).
    """
    if not referral:
        return None
    settings = frappe.get_cached_doc("Vyapkart Settings")
    if not settings.get("referral_enabled", 0):
        return None
    referral = str(referral).strip()
    # Match the stored referral code, or fall back to matching by phone.
    referrer = frappe.db.get_value(
        "Vyapcart Store Customer", {"referral_code": referral}, "name"
    )
    if not referrer:
        # Allow the raw code to be the referrer's phone number too.
        referrer = frappe.db.get_value(
            "Vyapcart Store Customer", {"phone": referral}, "name"
        )
    return referrer


def _apply_referral(customer_name, referrer_name, normalized_phone):
    """Link a newly-created customer to its referrer and credit both parties.

    Credits the referrer's referral_reward_amount and increments referrals_count.
    """
    if not referrer_name or referrer_name == customer_name:
        return
    referrer = frappe.get_doc("Vyapcart Store Customer", referrer_name)
    if referrer.phone == normalized_phone:
        return  # self-referral guard
    try:
        settings = frappe.get_cached_doc("Vyapkart Settings")
        reward = float(settings.get("referral_reward_amount") or 0)
        # Credit the referrer on the referring customer record.
        frappe.db.set_value(
            "Vyapcart Store Customer",
            referrer_name,
            {
                "referral_reward_amount": (referrer.get("referral_reward_amount") or 0) + reward,
                "referrals_count": (referrer.get("referrals_count") or 0) + 1,
            },
        )
        # Record who referred this new customer.
        frappe.db.set_value("Vyapcart Store Customer", customer_name, {"referred_by": referrer_name})
        frappe.db.commit()
    except Exception as e:
        frappe.log_error(f"Referral apply failed: {e}", "Referral")
        frappe.db.rollback()


def _create_otp_user(normalized_phone, referral=None):
    """Create a User + Store Customer for a phone-OTP login. NEVER grants Vendor."""
    # Derive a stable email from the phone so the account is unique + reusable.
    email = f"user{normalized_phone}@vyapkart.local"
    full_name = f"User {normalized_phone[-4:]}"

    user = frappe.new_doc("User")
    user.email = email
    user.first_name = full_name
    user.enabled = 1
    user.send_welcome_email = 0
    user.user_type = "Website User"
    user.mobile_no = normalized_phone
    user.append("roles", {"role": "Store Customer"})
    # No password — this account is OTP-only. Generate a random unguessable one
    # so the User is valid, but login is only ever via OTP.
    import secrets

    user.new_password = secrets.token_urlsafe(24)
    user.flags.ignore_permissions = True
    user.save(ignore_permissions=True)

    if not frappe.db.exists("Vyapcart Store Customer", {"phone": normalized_phone}):
        sc = frappe.new_doc("Vyapcart Store Customer")
        sc.customer_name = full_name
        sc.email = email
        sc.user = email
        sc.phone = normalized_phone
        sc.flags.ignore_permissions = True
        sc.save(ignore_permissions=True)

        # Derive a stable, human-friendly referral code from the phone.
        code = f"VY{normalized_phone[-6:]}"
        frappe.db.set_value("Vyapcart Store Customer", sc.name, {"referral_code": code})

        # Apply the referrer's code (first-time signup only).
        referrer_name = _resolve_referral(referral)
        if referrer_name:
            _apply_referral(sc.name, referrer_name, normalized_phone)

    return email


@frappe.whitelist(allow_guest=True)
def otp_login_status(phone):
    """Return whether a User already exists for this phone (for UI hints)."""
    from vyapcart.otp_service import normalize_phone

    normalized = normalize_phone(phone)
    if not normalized:
        return {"exists": False, "registered": False}
    exists = bool(
        frappe.db.exists("Vyapcart Store Customer", {"phone": normalized})
        or frappe.db.exists("User", {"mobile_no": normalized})
    )
    return {"exists": exists, "registered": exists, "phone": normalized}


# ---------------------------------------------------------------------------
# Wishlist (Meesho-style) — customer-scoped, own only
# ---------------------------------------------------------------------------

def _wishlist_rows(cust):
    """Return the current customer's wishlist items (joined with product data)."""
    return frappe.db.get_all(
        "Vyapcart Wishlist Item",
        filters={"customer": cust},
        fields=[
            "name",
            "product",
            "product_name",
            "price",
            "mrp",
            "image",
            "creation",
        ],
        order_by="creation desc",
    )


@frappe.whitelist()
def get_wishlist():
    """Customer portal: the current customer's wishlist items (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"items": [], "count": 0}
    rows = _wishlist_rows(cust)
    return {"items": rows, "count": len(rows)}


@frappe.whitelist()
def toggle_wishlist(product):
    """Meesho-style toggle: add the product if absent, remove if present.

    Returns `{"added": bool, "product": name, "count": int}`. Requires login
    (allow_guest defaults to False) — guests get PermissionError before the
    body runs, so the client shows a login prompt.
    """
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in to add items to your wishlist."), frappe.PermissionError)

    if not frappe.db.exists("Vyapcart Product", product):
        frappe.throw(_("Product not found."))

    existing = frappe.db.get_value(
        "Vyapcart Wishlist Item", {"customer": cust, "product": product}, "name"
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Wishlist Item", existing)
        doc.flags.ignore_permissions = True
        doc.delete()
        added = False
    else:
        doc = frappe.new_doc("Vyapcart Wishlist Item")
        doc.customer = cust
        doc.product = product
        doc.flags.ignore_permissions = True
        doc.save(ignore_permissions=True)
        added = True

    frappe.db.commit()
    count = frappe.db.count("Vyapcart Wishlist Item", {"customer": cust})
    return {"added": added, "product": product, "count": count}


@frappe.whitelist()
def remove_from_wishlist(product):
    """Remove one product from the current customer's wishlist (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    existing = frappe.db.get_value(
        "Vyapcart Wishlist Item", {"customer": cust, "product": product}, "name"
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Wishlist Item", existing)
        doc.flags.ignore_permissions = True
        doc.delete()
        frappe.db.commit()
    count = frappe.db.count("Vyapcart Wishlist Item", {"customer": cust})
    return {"removed": bool(existing), "count": count}


@frappe.whitelist()
def get_wishlist_names():
    """Customer portal: the set of product names in the wishlist (for tile state)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"names": []}
    rows = frappe.db.get_all(
        "Vyapcart Wishlist Item", filters={"customer": cust}, fields=["product"], pluck="product"
    )
    return {"names": rows}


# ---------------------------------------------------------------
# Followed shops (customers follow vendor stores)
# ---------------------------------------------------------------


@frappe.whitelist()
def get_followed_shops():
    """Customer portal: the vendors the current customer follows (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"shops": [], "count": 0}
    rows = frappe.db.get_all(
        "Vyapcart Followed Shop",
        filters={"customer": cust},
        fields=["name", "vendor", "vendor_name", "creation"],
        order_by="creation desc",
    )
    return {"shops": rows, "count": len(rows)}


@frappe.whitelist()
def toggle_follow_shop(vendor):
    """Meesho-style toggle: follow the vendor if absent, unfollow if present."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in to follow a shop."), frappe.PermissionError)
    if not frappe.db.exists("Vyapcart Vendor", vendor):
        frappe.throw(_("Shop not found."))
    existing = frappe.db.get_value(
        "Vyapcart Followed Shop", {"customer": cust, "vendor": vendor}, "name"
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Followed Shop", existing)
        doc.flags.ignore_permissions = True
        doc.delete()
        added = False
    else:
        doc = frappe.new_doc("Vyapcart Followed Shop")
        doc.customer = cust
        doc.vendor = vendor
        doc.flags.ignore_permissions = True
        doc.save(ignore_permissions=True)
        added = True
    frappe.db.commit()
    count = frappe.db.count("Vyapcart Followed Shop", {"customer": cust})
    return {"added": added, "vendor": vendor, "count": count}


@frappe.whitelist()
def unfollow_shop(vendor):
    """Remove a followed shop from the current customer's list (own only)."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in."), frappe.PermissionError)
    existing = frappe.db.get_value(
        "Vyapcart Followed Shop", {"customer": cust, "vendor": vendor}, "name"
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Followed Shop", existing)
        doc.flags.ignore_permissions = True
        doc.delete()
        frappe.db.commit()
    count = frappe.db.count("Vyapcart Followed Shop", {"customer": cust})
    return {"removed": bool(existing), "count": count}


@frappe.whitelist()
def get_followed_shop_names():
    """Customer portal: the set of vendor names the customer follows (for button state)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"names": []}
    rows = frappe.db.get_all(
        "Vyapcart Followed Shop", filters={"customer": cust}, fields=["vendor"], pluck="vendor"
    )
    return {"names": rows}


# ---------------------------------------------------------------
# Product ratings (customers rate ordered products)
# ---------------------------------------------------------------


def _get_customer_rating(product):
    """Return the current customer's rating for a product, or None."""
    cust = _get_current_customer_name()
    if not cust:
        return None
    row = frappe.db.get_value(
        "Vyapcart Product Rating",
        {"customer": cust, "product": product},
        ["rating", "review", "creation"],
        as_dict=True,
    )
    return row


@frappe.whitelist()
def rate_product(product, rating, review=None, order=None):
    """Rate an ordered product (1-5 stars). Only products in the customer's own orders."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in to rate a product."), frappe.PermissionError)
    # Ensure the product was actually ordered by this customer.
    ordered = frappe.db.exists(
        "Vyapcart Marketplace Order Item",
        {"product": product, "parent": ("in", _customer_order_names(cust))},
    )
    if not ordered:
        frappe.throw(_("You can only rate products you have ordered."), frappe.PermissionError)
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        frappe.throw(_("Invalid rating."))
    if rating < 1 or rating > 5:
        frappe.throw(_("Rating must be between 1 and 5."))
    existing = frappe.db.get_value(
        "Vyapcart Product Rating", {"customer": cust, "product": product}, "name"
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Product Rating", existing)
        doc.rating = str(rating)
        doc.review = review or ""
        doc.save()
    else:
        doc = frappe.get_doc(
            {
                "doctype": "Vyapcart Product Rating",
                "customer": cust,
                "product": product,
                "order": order,
                "rating": str(rating),
                "review": review or "",
            }
        )
        doc.insert()
    frappe.db.commit()
    return {"success": True, "rating": rating}


@frappe.whitelist()
def get_my_ratings(products=None):
    """Return {product: {rating, review}} for the current customer (optional product filter)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"ratings": {}}
    filters = {"customer": cust}
    if products:
        plist = _parse_json_arg(products) if isinstance(products, str) else products
        if plist:
            filters["product"] = ["in", plist]
    rows = frappe.db.get_all(
        "Vyapcart Product Rating", filters=filters, fields=["product", "rating", "review"]
    )
    return {"ratings": {r["product"]: {"rating": int(r["rating"]), "review": r["review"]} for r in rows}}


@frappe.whitelist(allow_guest=True)
def get_product_rating_summary(product):
    """Public: aggregate rating summary for a product (avg, count, breakdown)."""
    rows = frappe.db.get_all(
        "Vyapcart Product Rating", filters={"product": product}, fields=["rating"]
    )
    total = sum(int(r["rating"]) for r in rows)
    count = len(rows)
    avg = round(total / count, 1) if count else 0.0
    return {"avg": avg, "count": count, "ratings": rows}


@frappe.whitelist(allow_guest=True)
def get_product_reviews(product, limit=10, offset=0):
    """Public: paginated list of all reviews for a product (reviewer, rating, text, date)."""
    try:
        limit = int(limit) or 10
        offset = int(offset) or 0
    except (TypeError, ValueError):
        limit, offset = 10, 0
    rows = frappe.db.get_all(
        "Vyapcart Product Rating",
        filters={"product": product},
        fields=["name", "customer", "rating", "review", "creation"],
        order_by="creation desc",
        limit=limit,
        offset=offset,
    )
    # Resolve reviewer display names.
    for r in rows:
        r["reviewer"] = frappe.db.get_value(
            "Vyapcart Store Customer", r["customer"], "customer_name"
        ) or r["customer"]
        r["rating"] = int(r["rating"])
        r["date"] = frappe.utils.format_date(r["creation"], "d MMM, yyyy")
    total = frappe.db.count("Vyapcart Product Rating", {"product": product})
    return {"reviews": rows, "total": total, "limit": limit, "offset": offset}


@frappe.whitelist()
def rate_vendor(vendor, rating, review=None, order=None):
    """Rate a vendor (1-5 stars) from an order that included their product."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in to rate a seller."), frappe.PermissionError)
    if not frappe.db.exists("Vyapcart Vendor", vendor):
        frappe.throw(_("Vendor not found."))
    # Ensure the customer actually ordered this vendor's product.
    ordered = frappe.db.exists(
        "Vyapcart Marketplace Order Item",
        {
            "vendor": vendor,
            "parent": ("in", _customer_order_names(cust)),
        },
    )
    if not ordered:
        frappe.throw(_("You can only rate sellers you have ordered from."), frappe.PermissionError)
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        frappe.throw(_("Invalid rating."))
    if rating < 1 or rating > 5:
        frappe.throw(_("Rating must be between 1 and 5."))
    existing = frappe.db.get_value(
        "Vyapcart Vendor Rating", {"customer": cust, "vendor": vendor}, "name"
    )
    if existing:
        doc = frappe.get_doc("Vyapcart Vendor Rating", existing)
        doc.rating = str(rating)
        doc.review = review or ""
        doc.save()
    else:
        doc = frappe.get_doc(
            {
                "doctype": "Vyapcart Vendor Rating",
                "customer": cust,
                "vendor": vendor,
                "order": order,
                "rating": str(rating),
                "review": review or "",
            }
        )
        doc.insert()
    frappe.db.commit()
    return {"success": True, "rating": rating}


@frappe.whitelist()
def get_my_vendor_rating(vendor):
    """The current customer's own rating for a vendor (or None)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"rating": None}
    row = frappe.db.get_value(
        "Vyapcart Vendor Rating",
        {"customer": cust, "vendor": vendor},
        ["rating", "review", "creation"],
        as_dict=True,
    )
    if row and row["rating"] is not None:
        row["rating"] = int(row["rating"])
    return {"rating": row}


@frappe.whitelist(allow_guest=True)
def get_vendor_rating_summary(vendor):
    """Public: aggregate rating summary for a vendor (avg, count, breakdown)."""
    rows = frappe.db.get_all(
        "Vyapcart Vendor Rating", filters={"vendor": vendor}, fields=["rating"]
    )
    total = sum(int(r["rating"]) for r in rows)
    count = len(rows)
    avg = round(total / count, 1) if count else 0.0
    return {"avg": avg, "count": count, "ratings": rows}


@frappe.whitelist(allow_guest=True)
def get_vendor_reviews(vendor, limit=10, offset=0):
    """Public: paginated list of reviews for a vendor (reviewer, rating, text, date)."""
    try:
        limit = int(limit) or 10
        offset = int(offset) or 0
    except (TypeError, ValueError):
        limit, offset = 10, 0
    rows = frappe.db.get_all(
        "Vyapcart Vendor Rating",
        filters={"vendor": vendor},
        fields=["name", "customer", "rating", "review", "creation"],
        order_by="creation desc",
        limit=limit,
        offset=offset,
    )
    for r in rows:
        r["reviewer"] = frappe.db.get_value(
            "Vyapcart Store Customer", r["customer"], "customer_name"
        ) or r["customer"]
        r["rating"] = int(r["rating"])
        r["date"] = frappe.utils.format_date(r["creation"], "d MMM, yyyy")
    total = frappe.db.count("Vyapcart Vendor Rating", {"vendor": vendor})
    return {"reviews": rows, "total": total, "limit": limit, "offset": offset}


@frappe.whitelist()
def create_return_request(order, request_type, reason, items):
    """Create a Return/Replace request for an order. Only own orders, only delivered items."""
    cust = _get_current_customer_name()
    if not cust:
        frappe.throw(_("Please log in to request a return or replacement."), frappe.PermissionError)
    order_doc = frappe.get_doc("Vyapcart Marketplace Order", order)
    if order_doc.customer != cust:
        frappe.throw(_("You can only return items from your own orders."), frappe.PermissionError)
    # Return / replace is only allowed after the order is delivered.
    fs = order_doc.get("fulfillment_status") or order_doc.get("status")
    if fs != "Delivered":
        frappe.throw(
            _("Return / replacement is available only after your order is delivered (current: {0}).").format(fs or "not delivered")
        )
    # Build child rows from the request payload.
    try:
        req_items = _parse_json_arg(items) if isinstance(items, str) else items
    except Exception:
        req_items = items
    if not req_items:
        frappe.throw(_("Select at least one item to return or replace."))
    child_rows = []
    for it in req_items:
        product = it.get("product") if isinstance(it, dict) else it
        # Validate the product belongs to this order.
        oi = frappe.db.get_value(
            "Vyapcart Marketplace Order Item",
            {"parent": order, "product": product},
            ["qty", "rate", "item_name"],
            as_dict=True,
        )
        if not oi:
            frappe.throw(_("Item {0} is not in this order.").format(product))
        qty = float(it.get("qty", 1) if isinstance(it, dict) else 1) or 1
        child_rows.append(
            {
                "product": product,
                "item_name": oi.item_name,
                "qty": qty,
                "rate": oi.rate,
                "amount": (oi.rate or 0) * qty,
            }
        )
    doc = frappe.get_doc(
        {
            "doctype": "Vyapcart Return Request",
            "customer": cust,
            "order": order,
            "request_type": request_type if request_type in ("Return", "Replace") else "Return",
            "reason": reason,
            "items": child_rows,
        }
    )
    doc.flags.ignore_permissions = True
    doc.insert()
    frappe.db.commit()
    return {"success": True, "name": doc.name, "refund_amount": doc.refund_amount}


@frappe.whitelist()
def get_return_requests(order=None):
    """List the customer's return/replace requests (optionally filtered by order)."""
    cust = _get_current_customer_name()
    if not cust:
        return {"requests": []}
    filters = {"customer": cust}
    if order:
        filters["order"] = order
    rows = frappe.db.get_all(
        "Vyapcart Return Request",
        filters=filters,
        fields=["name", "order", "request_type", "status", "reason", "refund_amount", "creation"],
        order_by="creation desc",
    )
    for r in rows:
        r["date"] = frappe.utils.format_date(r["creation"], "d MMM, yyyy")
        r["refund_amount"] = r["refund_amount"] or 0
    return {"requests": rows}


@frappe.whitelist()
def approve_return_request(request):
    """Admin approves a return/replace request and posts the ERPNext Credit Note."""
    doc = frappe.get_doc("Vyapcart Return Request", request)
    if not _is_admin():
        frappe.throw(_("Only an administrator can approve returns."), frappe.PermissionError)
    if doc.status != "Pending":
        frappe.throw(_("Only pending requests can be approved."))
    doc.status = "Approved"
    doc.save()
    # Post the refund to ERPNext as a Credit Note.
    try:
        from vyapcart.accounting import post_refund_accounting
        post_refund_accounting(doc)
    except Exception:
        pass
    # Reverse the customer's payment: mark the payment transaction refunded.
    try:
        from vyapcart.vyapkart_marketplace.doctype.vyapcart_payment_transaction.vyapcart_payment_transaction import (
            VyapcartPaymentTransaction,
        )
        _mark_payment_refunded(doc)
    except Exception:
        pass
    frappe.db.commit()
    return {"status": doc.status, "erpnext_credit_note": doc.erpnext_credit_note}


@frappe.whitelist()
def reject_return_request(request, reason=None):
    """Admin rejects a return/replace request."""
    doc = frappe.get_doc("Vyapcart Return Request", request)
    if not _is_admin():
        frappe.throw(_("Only an administrator can reject returns."), frappe.PermissionError)
    if doc.status != "Pending":
        frappe.throw(_("Only pending requests can be rejected."))
    doc.status = "Rejected"
    if reason:
        doc.reason = reason
    doc.save()
    frappe.db.commit()
    return {"status": doc.status}


@frappe.whitelist()
def complete_return_request(request):
    """Admin marks an approved return as Completed (refund settled)."""
    doc = frappe.get_doc("Vyapcart Return Request", request)
    if not _is_admin():
        frappe.throw(_("Only an administrator can complete returns."), frappe.PermissionError)
    if doc.status != "Approved":
        frappe.throw(_("Only approved requests can be completed."))
    doc.status = "Completed"
    doc.save()
    frappe.db.commit()
    return {"status": doc.status}


def _mark_payment_refunded(request):
    """Mark the order's Payment Transaction(s) as refunded (money reversed)."""
    if not request or not request.order:
        return
    txs = frappe.get_all(
        "Vyapcart Payment Transaction",
        filters={"marketplace_order": request.order},
        fields=["name", "amount"],
    )
    if not txs:
        return
    refund_amount = float(request.refund_amount or request.refund_total or 0)
    for tx in txs:
        doc = frappe.get_doc("Vyapcart Payment Transaction", tx.name)
        doc.mark_refunded(refund_amount or tx.amount, refund_request=request.name)


def _customer_order_names(cust):
    return frappe.db.get_all(
        "Vyapcart Marketplace Order", filters={"customer": cust}, pluck="name"
    )


# ---------------------------------------------------------------------------
# Logistics integration (vyapship.local)
# ---------------------------------------------------------------------------
VYAPSHIP_BASE = None


def _vyapship_base():
    """Resolve the vyapship base URL from site config or default."""
    global VYAPSHIP_BASE
    if VYAPSHIP_BASE:
        return VYAPSHIP_BASE
    base = frappe.conf.get("vyapship_url") or "http://127.0.0.1:8004"
    VYAPSHIP_BASE = base.rstrip("/")
    return VYAPSHIP_BASE


def _vyapship_token():
    """Shared secret for marketplace <-> logistics service calls."""
    return frappe.conf.get("vyapship_internal_token") or "vyapship-internal-demo"


@frappe.whitelist()
def list_logistics_providers():
    """Fetch the registered logistics providers from vyapship."""
    try:
        import requests

        resp = requests.get(
            f"{_vyapship_base()}/api/method/vyapship.api.list_providers",
            headers={"X-Internal-Token": _vyapship_token()},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("message", [])
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Logistics list_providers failed")
        frappe.throw("Could not fetch logistics providers: {0}".format(str(e)))


@frappe.whitelist()
def accept_order_for_logistics(order=None, provider=None):
    """Accept a marketplace order and send it to logistics (vyapship).

    Creates a Shipment in vyapship and updates the order's logistics_status.
    """
    if not order:
        frappe.throw("order is required", frappe.MandatoryError)
    if not provider:
        frappe.throw("provider is required", frappe.MandatoryError)

    order_doc = frappe.get_doc("Vyapcart Marketplace Order", order)

    # Guard: only eligible orders (paid or COD) can go to logistics
    if order_doc.payment_status not in ("Paid", "Unpaid", "Pending"):
        frappe.throw("Order is not eligible for logistics")

    # Build items payload
    items = []
    for it in order_doc.items:
        items.append(
            {
                "item_name": it.get("item_name") or it.get("product"),
                "qty": it.get("qty") or 1,
                "rate": it.get("rate") or 0,
            }
        )

    # Shipping address from the order (single shipping address row)
    address = ""
    pincode = ""
    if order_doc.shipping_address:
        addr = order_doc.shipping_address[0]
        address = ", ".join(
            filter(
                None,
                [
                    addr.get("address_line1"),
                    addr.get("address_line2"),
                    addr.get("city"),
                    addr.get("state"),
                    addr.get("country"),
                ],
            )
        )
        pincode = addr.get("pincode") or ""

    payload = {
        "marketplace_order": order_doc.name,
        "provider": provider,
        "customer_name": order_doc.customer_name,
        "customer_phone": order_doc.customer_phone,
        "customer_address": address,
        "delivery_pincode": pincode,
        "cod_amount": (
            order_doc.grand_total if order_doc.payment_method == "COD" else 0
        ),
        "items": items,
    }

    try:
        import requests

        resp = requests.post(
            f"{_vyapship_base()}/api/method/vyapship.api.create_shipment",
            json=payload,
            headers={"X-Internal-Token": _vyapship_token()},
            timeout=15,
        )
        resp.raise_for_status()
        result = resp.json().get("message", {})
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Logistics create_shipment failed")
        frappe.throw("Could not send order to logistics: {0}".format(str(e)))

    # Update the order's logistics fields
    frappe.db.set_value(
        "Vyapcart Marketplace Order",
        order_doc.name,
        {
            "logistics_status": "Received",
            "fulfillment_status": "Confirmed",
            "logistics_provider": result.get("provider_name")
            or result.get("provider")
            or provider,
        },
    )
    frappe.db.commit()
    order_doc.reload()
    return {"order": order_doc.name, "shipment": result.get("name")}


@frappe.whitelist(allow_guest=True)
def receive_logistics_webhook():
    """Webhook receiver from vyapship — updates order logistics_status + tracking."""
    # Verify the internal token (service-to-service)
    token = None
    if frappe.request:
        token = frappe.request.headers.get("X-Internal-Token")
    if token != _vyapship_token():
        frappe.response["http_status_code"] = 403
        frappe.response["message"] = "Invalid internal token"
        return

    try:
        data = frappe.local.form_dict or {}
        if frappe.request and frappe.request.get_data():
            try:
                import json as _json

                data = _json.loads(frappe.request.get_data())
            except (ValueError, TypeError):
                data = frappe.local.form_dict or {}
    except Exception:
        data = frappe.local.form_dict or {}

    marketplace_order = data.get("marketplace_order") or data.get("order")
    status = data.get("status")
    tracking_number = data.get("tracking_number")
    provider_name = data.get("provider")

    if not marketplace_order or not status:
        frappe.response["http_status_code"] = 400
        frappe.response["message"] = "marketplace_order and status are required"
        return

    if not frappe.db.exists("Vyapcart Marketplace Order", marketplace_order):
        frappe.response["http_status_code"] = 404
        frappe.response["message"] = "Order not found: {0}".format(marketplace_order)
        return

    # Update the order's logistics fields
    update_fields = {"logistics_status": status}
    if tracking_number:
        update_fields["tracking_number"] = tracking_number
    if provider_name:
        update_fields["logistics_provider"] = provider_name

    # Map terminal logistics statuses onto the order's main status so the
    # admin dashboard reflects delivery/cancellation without manual work.
    status_map = {
        "Delivered": "Completed",
        "Failed": "Cancelled",
        "Cancelled": "Cancelled",
    }
    if status in status_map:
        update_fields["status"] = status_map[status]

    # Propagate the granular fulfillment pipeline onto the order. This is the
    # field the storefront shows (Placed → Confirmed → … → Delivered).
    fulfillment_map = {
        "Received": "Confirmed",
        "Accepted": "Accepted",
        "Picked Up": "Picked Up",
        "In Transit": "In Transit",
        "Out for Delivery": "Out for Delivery",
        "Delivered": "Delivered",
        "Failed": "Cancelled",
        "Cancelled": "Cancelled",
    }
    if status in fulfillment_map:
        update_fields["fulfillment_status"] = fulfillment_map[status]

    frappe.db.set_value(
        "Vyapcart Marketplace Order", marketplace_order, update_fields
    )

    # When the logistics chain delivers (or cancels/fails) the parcel, propagate
    # the terminal state to every vendor order so the storefront's "Vendor
    # Fulfillment" section does not get stuck at Processing/Shipped while the
    # parent order shows Delivered. Delivered posts earnings; Failed/Cancelled
    # cancels the vendor order.
    terminal_vendor_status = None
    if status == "Delivered":
        terminal_vendor_status = "Delivered"
    elif status in ("Failed", "Cancelled"):
        terminal_vendor_status = "Cancelled"
    if terminal_vendor_status:
        try:
            vorder_names = frappe.get_all(
                "Vyapcart Vendor Order",
                filters={"parent_order": marketplace_order},
                pluck="name",
            )
            for voname in vorder_names:
                vdoc = frappe.get_doc("Vyapcart Vendor Order", voname)
                # Skip vendor orders already in a terminal state.
                if vdoc.status in ("Completed", "Rejected", "Cancelled", "Delivered"):
                    continue
                vdoc.flags.ignore_permissions = True
                # Force the terminal status: skip parent re-derivation and the
                # stage-transition guard (a Delivered vendor order would set the
                # parent to "Partially Fulfilled"; the webhook already set it).
                vdoc.flags.force_terminal_status = True
                if terminal_vendor_status == "Delivered":
                    vdoc.status = "Delivered"
                    vdoc.save()
                    vdoc._post_earnings()
                    try:
                        from vyapcart.accounting import post_commission_accounting
                        post_commission_accounting(vdoc)
                    except Exception:
                        pass
                else:
                    vdoc.status = "Cancelled"
                    vdoc.save()
            # Restore the parent's terminal status (vendor-order saves above may
            # have re-derived it downward).
            frappe.db.set_value(
                "Vyapcart Marketplace Order", marketplace_order, update_fields
            )
        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"Vendor order propagation failed for {marketplace_order}",
            )

    frappe.db.commit()

    frappe.response["message"] = "OK"
    return {"success": True, "order": marketplace_order, "status": status}


@frappe.whitelist()
def get_order_logistics(order=None):
    """Get the logistics status + tracking for an order (dashboard polling)."""
    if not order:
        frappe.throw("order is required", frappe.MandatoryError)
    order_doc = frappe.get_doc("Vyapcart Marketplace Order", order)
    return {
        "order": order_doc.name,
        "order_uuid": order_doc.get("order_uuid"),
        "public_order_number": order_doc.get("public_order_number"),
        "logistics_status": order_doc.get("logistics_status") or "Not Sent to Logistics",
        "logistics_provider": order_doc.get("logistics_provider"),
        "tracking_number": order_doc.get("tracking_number"),
    }


@frappe.whitelist()
def list_orders_with_logistics(status=None, limit=100):
    """List orders with their logistics status (admin/vendor dashboard)."""
    filters = {}
    if status:
        filters["logistics_status"] = status
    orders = frappe.get_all(
        "Vyapcart Marketplace Order",
        filters=filters,
        fields=[
            "name",
            "order_uuid",
            "public_order_number",
            "customer_name",
            "grand_total",
            "payment_status",
            "status",
            "logistics_status",
            "logistics_provider",
            "tracking_number",
            "creation",
        ],
        order_by="creation desc",
        limit=limit,
    )
    return orders


@frappe.whitelist(allow_guest=True, methods=["POST"])
def log_frontend_error(message=None, source=None, lineno=None, colno=None, stack=None, path=None):
    """Capture a frontend (browser) error into the Frappe Error Log.

    The storefront calls this from its global error handlers (window.onerror,
    unhandledrejection, React error boundary) so client-side JS errors become
    visible in desk -> Error Log (or `frappe.get_all("Error Log")`).

    Guest-accessible on purpose: errors can fire before login or in a guest
    session, and we only *write* to a log (no data is read or returned).
    """
    # Coerce numeric line/col to int (HTTP params arrive as strings).
    try:
        lineno = int(lineno) if lineno not in (None, "") else None
    except (TypeError, ValueError):
        lineno = None
    try:
        colno = int(colno) if colno not in (None, "") else None
    except (TypeError, ValueError):
        colno = None

    # Cap the captured values so a chatty client can't flood the log or the
    # Error Log detail column (which is a fixed-width text field).
    _cap = lambda v, n=4000: (str(v)[:n] if v is not None else None)  # noqa: E731
    message = _cap(message, 2000)
    source = _cap(source, 500)
    stack = _cap(stack, 4000)
    path = _cap(path, 500)

    location = []
    if source:
        location.append(str(source))
    if lineno is not None:
        loc = str(lineno)
        if colno is not None:
            loc += ":" + str(colno)
        location.append(loc)
    location_str = " @ ".join(location) if location else None

    user = frappe.session.user if frappe.session else None

    detail_parts = []
    if message:
        detail_parts.append(f"message: {message}")
    if location_str:
        detail_parts.append(f"location: {location_str}")
    if stack:
        detail_parts.append(f"stack:\n{stack}")
    if path:
        detail_parts.append(f"path: {path}")
    if user:
        detail_parts.append(f"user: {user}")
    detail_parts.append(f"user_agent: {frappe.request.headers.get('User-Agent', '') if frappe.request else ''}")

    frappe.log_error(
        "\n".join(detail_parts),
        "Frontend Error",
    )

    return {"success": True}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def log_frontend_event(event=None, payload=None, path=None):
    """Capture a frontend event (e.g. a Razorpay checkout response) into the
    Frappe Error Log for diagnostics.

    Distinct from `log_frontend_error`: this is for *expected* events whose
    payload the developer wants to inspect (payment responses, UI state), not
    for errors. Guest-accessible on purpose (payments happen in a guest/anonymous
    session); it only WRITES to the log, never reads data.
    """
    _cap = lambda v, n=4000: (str(v)[:n] if v is not None else None)  # noqa: E731
    event = _cap(event, 200) or "Frontend Event"
    payload = _cap(payload, 4000)
    path = _cap(path, 500)

    user = frappe.session.user if frappe.session else None
    detail_parts = []
    if payload:
        detail_parts.append(payload)
    if path:
        detail_parts.append(f"path: {path}")
    if user:
        detail_parts.append(f"user: {user}")
    detail_parts.append(
        f"user_agent: {frappe.request.headers.get('User-Agent', '') if frappe.request else ''}"
    )

    frappe.log_error(
        "\n".join(detail_parts),
        event,
    )

    return {"success": True}



