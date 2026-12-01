"""Seed demo data for the VyapKart storefront (Meesho-style catalog).

Creates active categories, vendors, and approved products with realistic
names/prices/images so the storefront has content to display. Idempotent —
skips records that already exist. Run as Administrator.

Usage: bench --site vyapkart.local execute vyapcart.scripts_seed.run
"""

import frappe

VENDORS = [
    {"user": "seller@vyapkart.local", "business": "Aarav Fashion House", "commission": 10},
    {"user": "seller2@vyapkart.local", "business": "Bhavna Textiles", "commission": 12},
    {"user": "seller3@vyapkart.local", "business": "Chandan Electronics", "commission": 8},
    {"user": "seller4@vyapkart.local", "business": "Divya Home Decor", "commission": 10},
    {"user": "seller5@vyapkart.local", "business": "Eshan Beauty & Care", "commission": 12},
]

CATEGORIES = [
    {"name": "Fashion", "emoji": "👗"},
    {"name": "Electronics", "emoji": "📱"},
    {"name": "Home & Living", "emoji": "🛋️"},
    {"name": "Beauty", "emoji": "💄"},
    {"name": "Footwear", "emoji": "👟"},
    {"name": "Bags & Luggage", "emoji": "👜"},
    {"name": "Baby & Kids", "emoji": "🧸"},
    {"name": "Sports", "emoji": "🏏"},
]

# Unsplash photo IDs per category for realistic product images
IMG = {
    "Fashion": [
        "photo-1515372039744-b8f02a3ae446", "photo-1524504388940-b1c1722653e1", "photo-1485968579580-b6d095142e6e",
        "photo-1496747611176-843222e1e57a", "photo-1509631179647-0177331693ae", "photo-1521572163474-6864f9cf17ab",
    ],
    "Electronics": [
        "photo-1523275335684-37898b6baf30", "photo-1546868871-7041f2a55e12", "photo-1560701814-de5e72b8d346",
        "photo-1526738549149-8e07eca6c147", "photo-1583394838336-acd977736f90", "photo-1524504388940-b1c1722653e1",
    ],
    "Home & Living": [
        "photo-1555041469-a586c61ea9bc", "photo-1522708323590-d24dbb6b0267", "photo-1484101403633-562f891dc89a",
        "photo-1524758631624-e2822e304c36", "photo-1567016432779-094069958ea5", "photo-1519710164239-da123dc03ef4",
    ],
    "Beauty": [
        "photo-1596462502278-27bfdc403348", "photo-1522338242992-e1a54906a8da", "photo-1571781926291-c477ebfd024b",
        "photo-1512496015851-a90fb38ba796", "photo-1598440947619-2c35fc9aa908", "photo-1570194065650-d99fb4bedf0a",
    ],
    "Footwear": [
        "photo-1542291026-7eec264c27ff", "photo-1549298916-b41d501d3772", "photo-1595950653106-6c9ebd614d3a",
        "photo-1600185365926-3a2ce3cdb9eb", "photo-1600269452121-4f2416e55c28", "photo-1560343090-f0409e92791a",
    ],
    "Bags & Luggage": [
        "photo-1553062407-98eeb64c6a62", "photo-1584917865442-de89df76afd3", "photo-1548036328-c9fa89d128fa",
        "photo-1566150905458-1bf1fc113f0d", "photo-1591561954557-26941169b49e", "photo-1524498250077-390f9e378fc0",
    ],
    "Baby & Kids": [
        "photo-1503919545889-aef636e10ad4", "photo-1596461404969-9ae70f2830c1", "photo-1519689680058-324335c77eba",
        "photo-1602054631836-7a1a4e8c3f7a", "photo-1560393464-5c69a6c46a61", "photo-1587654780291-39c9404d746b",
    ],
    "Sports": [
        "photo-1517649763962-0c623066013b", "photo-1530549387789-4c1017266635", "photo-1519861531473-9200262188bf",
        "photo-1546519638-68e109498ffc", "photo-1571019613454-1cb2f99b2d8b", "photo-1461896836934-ffe607ba8211",
    ],
}

PRODUCTS = [
    # (name, category, price, mrp, vendor_idx, desc, attr)
    ("Women Floral Printed Kurti", "Fashion", 349, 1099, 0, "Floral printed straight kurti with 3/4 sleeves.", "Fabric: Rayon"),
    ("Men Cotton Slim Fit Shirt", "Fashion", 499, 1299, 1, "Slim fit cotton shirt, breathable and soft.", "Fabric: Cotton"),
    ("Women Anarkali Gown", "Fashion", 799, 2499, 0, "Elegant anarkali gown for festive wear.", "Fabric: Silk Blend"),
    ("Men Ethnic Kurta Pyjama Set", "Fashion", 699, 1999, 1, "Kurta pyjama set, ideal for celebrations.", "Fabric: Cotton Silk"),
    ("Wireless Bluetooth Earbuds", "Electronics", 899, 2999, 2, "True wireless earbuds with 24h playtime.", "Battery: 24h"),
    ("Smart Fitness Band", "Electronics", 1299, 3999, 2, "Fitness band with heart rate + step tracking.", "Strap: Silicone"),
    ("Portable Bluetooth Speaker", "Electronics", 1499, 3999, 2, "12W portable speaker, splash resistant.", "Power: 12W"),
    ("Fast Charging Power Bank 20000mAh", "Electronics", 999, 2499, 2, "20000mAh power bank with fast charging.", "Capacity: 20000mAh"),
    ("Cotton King Size Bedsheet Set", "Home & Living", 599, 1899, 3, "King size bedsheet with 2 pillow covers.", "Fabric: Cotton"),
    ("3 Seater Sofa Cover", "Home & Living", 749, 2299, 3, "Stretchable sofa cover, protects and refreshes.", "Material: Polyester"),
    ("Ceramic Dinner Set 18 Pcs", "Home & Living", 1299, 3999, 3, "18-piece ceramic dinner set for 6.", "Pieces: 18"),
    ("Wall Hanging Photo Frame Set", "Home & Living", 399, 999, 3, "Set of 6 wall photo frames.", "Pieces: 6"),
    ("Vitamin C Face Serum", "Beauty", 249, 799, 4, "Brightening vitamin C serum with hyaluronic acid.", "Size: 30ml"),
    ("Matte Liquid Lipstick Combo", "Beauty", 299, 899, 4, "Set of 4 matte liquid lipsticks.", "Shades: 4"),
    ("Herbal Face Wash", "Beauty", 199, 499, 4, "Gentle herbal face wash for all skin types.", "Size: 100ml"),
    ("Hair Oil Combo Pack", "Beauty", 349, 999, 4, "Combo of 2 nourishing hair oils.", "Pack: 2"),
    ("Men Running Sports Shoes", "Footwear", 899, 2999, 1, "Lightweight running shoes, breathable mesh.", "Size: UK 8"),
    ("Women Casual Sneakers", "Footwear", 749, 1999, 1, "Comfortable casual sneakers for daily wear.", "Size: UK 5"),
    ("Women Heel Sandals", "Footwear", 699, 1799, 0, "Elegant heel sandals for parties.", "Heel: 2.5 inch"),
    ("Men Formal Leather Shoes", "Footwear", 1199, 3499, 1, "Formal leather shoes, office ready.", "Size: UK 9"),
    ("Women Handbag - Tote", "Bags & Luggage", 649, 1999, 0, "Spacious tote handbag with zip closure.", "Material: PU"),
    ("Men Backpack - 30L", "Bags & Luggage", 799, 2499, 1, "30L laptop backpack with USB port.", "Capacity: 30L"),
    ("Travel Duffel Bag", "Bags & Luggage", 549, 1599, 1, "Lightweight duffel for travel and gym.", "Material: Nylon"),
    ("Sling Bag - Crossbody", "Bags & Luggage", 399, 1199, 0, "Trendy crossbody sling bag.", "Material: PU"),
    ("Baby Cotton Romper Set", "Baby & Kids", 449, 1299, 4, "Soft cotton romper set for infants.", "Age: 0-12m"),
    ("Kids Remote Control Car", "Baby & Kids", 699, 1999, 2, "Remote control racing car for kids.", "Age: 3+"),
    ("Baby Soft Toy - Teddy", "Baby & Kids", 299, 899, 4, "Soft plush teddy bear, cuddly and safe.", "Size: 30cm"),
    ("Kids T-Shirt Pack of 3", "Baby & Kids", 399, 1099, 1, "Pack of 3 kids cotton t-shirts.", "Pack: 3"),
    ("Cricket Bat - Full Size", "Sports", 599, 1499, 3, "Full size Kashmir willow cricket bat.", "Size: Full"),
    ("Yoga Mat - 6mm", "Sports", 499, 1299, 3, "Anti-slip 6mm yoga mat with carry strap.", "Thickness: 6mm"),
    ("Badminton Racket Set", "Sports", 899, 2499, 3, "Set of 2 badminton rackets with shuttlecocks.", "Set: 2 rackets"),
    ("Football - Size 5", "Sports", 449, 1199, 3, "Size 5 football, durable PU material.", "Size: 5"),
]


def _ensure_user(email, roles, full_name):
    if not frappe.db.exists("User", email):
        u = frappe.new_doc("User")
        u.email = email
        u.first_name = full_name
        u.enabled = 1
        u.send_welcome_email = 0
        u.user_type = "System User"
        for r in roles:
            u.append("roles", {"role": r})
        u.flags.ignore_permissions = True
        u.save(ignore_permissions=True)
    return email


def run():
    frappe.set_user("Administrator")
    results = {"categories": 0, "vendors": 0, "products": 0}

    # Categories
    cat_names = {}
    for c in CATEGORIES:
        if not frappe.db.exists("Vyapcart Product Category", c["name"]):
            cat = frappe.new_doc("Vyapcart Product Category")
            cat.category_name = c["name"]
            cat.is_active = 1
            cat.description = f"Shop {c['name']} on VyapKart"
            cat.flags.ignore_permissions = True
            cat.save(ignore_permissions=True)
        cat_names[c["name"]] = c["name"]
        results["categories"] += 1

    # Vendors
    vendor_ids = {}
    for v in VENDORS:
        _ensure_user(v["user"], ["Vendor"], v["business"].split()[0])
        if not frappe.db.exists("Vyapcart Vendor", {"email": v["user"]}):
            vdoc = frappe.new_doc("Vyapcart Vendor")
            vdoc.vendor_name = v["business"]
            vdoc.user = v["user"]
            vdoc.business_name = v["business"]
            vdoc.owner_name = v["business"].split()[0]
            vdoc.email = v["user"]
            vdoc.phone = "9876543210"
            vdoc.business_type = "Sole Proprietor"
            vdoc.business_address = "Demo Address, Surat, Gujarat"
            vdoc.status = "Active"
            vdoc.commission_rate = v["commission"]
            vdoc.flags.ignore_permissions = True
            vdoc.save(ignore_permissions=True)
        vendor_ids[v["business"]] = frappe.db.get_value("Vyapcart Vendor", {"email": v["user"]})
        results["vendors"] += 1

    # Products
    cat_counters = {}
    for (name, cat, price, mrp, v_idx, desc, attr) in PRODUCTS:
        if frappe.db.exists("Vyapcart Product", {"product_name": name}):
            continue
        vendor = vendor_ids[VENDORS[v_idx]["business"]]
        p = frappe.new_doc("Vyapcart Product")
        p.product_name = name
        p.vendor = vendor
        p.category = cat_names[cat]
        p.mrp = mrp
        p.price = price
        p.stock_qty = 50 + (price % 100)
        p.sku = f"VYK-{name.split()[0][:3].upper()}-{mrp}"
        p.description = desc
        p.status = "Approved"
        p.append("attributes", {"attr_name": "Detail", "attr_value": attr})
        # Images (2 per product for gallery) — deterministic per-category counter so
        # product N in a category maps to image N (aligned, not global-length seed).
        imgs = IMG[cat]
        n = cat_counters.get(cat, 0)
        cat_counters[cat] = n + 1
        p.append("images", {"image": f"https://images.unsplash.com/{imgs[n % len(imgs)]}?w=600&q=80", "is_primary": 1})
        p.append("images", {"image": f"https://images.unsplash.com/{imgs[(n + 1) % len(imgs)]}?w=600&q=80", "is_primary": 0})
        p.flags.ignore_permissions = True
        p.save(ignore_permissions=True)
        results["products"] += 1

    frappe.db.commit()
    return results
