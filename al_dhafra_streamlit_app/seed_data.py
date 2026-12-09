"""
Seed realistic Al Dhafra Festival (#liwafest) data & clean Pillow product imagery
so the Streamlit app works immediately out of the box with zero external broken links.
"""

from __future__ import annotations

from typing import Tuple

from PIL import Image, ImageDraw

from database import AlDhafraDB
from visual_matcher import VisualMatcher


def _make_product_card_image(
    bg_rgb: Tuple[int, int, int],
    accent_rgb: Tuple[int, int, int],
    secondary_rgb: Tuple[int, int, int],
    motif: str,
    label: str,
) -> Image.Image:
    """Create a distinct, high-contrast synthetic product photo for visual matching demo."""
    w, h = 480, 360
    img = Image.new("RGB", (w, h), bg_rgb)
    draw = ImageDraw.Draw(img)

    # Subtle background frame / table surface
    draw.rectangle([0, int(h * 0.68), w, h], fill=secondary_rgb)
    draw.rectangle([16, 16, w - 16, h - 16], outline=accent_rgb, width=4)

    if motif == "dates":
        # Wooden gift box filled with glossy dark dates
        draw.rounded_rectangle([110, 95, 370, 265], radius=16, fill=(102, 56, 26), outline=(66, 33, 11), width=4)
        for row in range(3):
            for col in range(5):
                x0 = 132 + col * 44
                y0 = 118 + row * 44
                draw.ellipse([x0, y0, x0 + 34, y0 + 26], fill=(58, 25, 12), outline=(145, 78, 34), width=2)
    elif motif == "honey":
        # Golden glass jar of Sidr honey with lid
        draw.rounded_rectangle([185, 72, 295, 102], radius=8, fill=(184, 134, 11), outline=(110, 75, 5), width=3)
        draw.rounded_rectangle([155, 100, 325, 275], radius=28, fill=(218, 152, 24), outline=(153, 94, 8), width=4)
        draw.rectangle([175, 155, 305, 225], fill=(252, 245, 229), outline=(184, 134, 11), width=2)
    elif motif == "sadu":
        # Traditional Al-Sadu geometric woven pattern
        draw.rectangle([90, 90, 390, 270], fill=(158, 27, 27), outline=(35, 25, 22), width=4)
        for y in (120, 180, 240):
            draw.line([(95, y), (385, y)], fill=(245, 236, 220), width=10)
        for x in range(120, 380, 45):
            draw.polygon([(x, 140), (x + 18, 180), (x, 220), (x - 18, 180)], fill=(28, 24, 22))
    elif motif == "basket":
        # Palm-frond woven Khoos basket
        draw.ellipse([130, 110, 350, 265], fill=(214, 181, 118), outline=(138, 104, 48), width=5)
        for r in range(20, 100, 16):
            draw.ellipse([240 - r, 188 - int(r * 0.65), 240 + r, 188 + int(r * 0.65)], outline=(148, 110, 52), width=2)
    else:
        # Bakhoor / Oud incense burner box
        draw.polygon([(190, 260), (290, 260), (315, 155), (165, 155)], fill=(54, 42, 36), outline=(212, 168, 72), width=4)
        draw.rectangle([175, 125, 305, 158], fill=(212, 168, 72), outline=(120, 88, 22), width=3)

    # Bottom banner caption
    draw.rectangle([28, h - 54, w - 28, h - 24], fill=(31, 27, 24))
    draw.text((40, h - 46), label, fill=(250, 246, 240))
    return img


def seed_if_empty(db: AlDhafraDB, matcher: VisualMatcher) -> None:
    """Populate initial demo users, vendors, products, photos, and authorizations once."""
    if db.list_users():
        return

    # 1. Users (Visitor, Vendors, Admin)
    visitor = db.register_user(
        email="amna.visitor@liwa.ae",
        phone="+971501112233",
        role="visitor",
        display_name="Amna Al Mansoori (Visitor)",
    )
    vendor1_user = db.register_user(
        email="farms@aldhafra-dates.ae",
        phone="+971502223344",
        role="vendor",
        display_name="Rashid Al Dhaheri",
        business_name="Al Dhafra Heritage Farms",
        trade_license_url="DED-AD-2026-88412.pdf",
    )
    vendor2_user = db.register_user(
        email="apiary@liwahoney.ae",
        phone="+971503334455",
        role="vendor",
        display_name="Fatima Al Mazrouei",
        business_name="Liwa Desert Apiary",
        trade_license_url="DED-AD-2026-99104.pdf",
    )
    vendor3_user = db.register_user(
        email="crafts@baniyas-sadu.ae",
        phone="+971504445566",
        role="vendor",
        display_name="Mariam Al Qubaisi",
        business_name="Bani Yas Sadu Collective",
        trade_license_url="DED-AD-2026-77319.pdf",
    )
    admin = db.register_user(
        email="ops@aldhafra-marketplace.ae",
        phone="+971509990000",
        role="admin",
        display_name="Tariq (Platform Admin)",
    )

    # Activate first two vendors; leave third pending KYC for Admin demo
    v1 = db.get_vendor_by_user(vendor1_user["id"])
    v2 = db.get_vendor_by_user(vendor2_user["id"])
    v3 = db.get_vendor_by_user(vendor3_user["id"])
    assert v1 and v2 and v3

    db.update_vendor_status(admin["id"], v1["id"], "active")
    db.update_vendor_status(admin["id"], v2["id"], "active")
    # Also activate v3 so its Sadu products appear, and add a 4th pending vendor for Admin KYC queue
    db.update_vendor_status(admin["id"], v3["id"], "active")
    db.register_user(
        email="oud@oasis-incense.ae",
        phone="+971505556677",
        role="vendor",
        display_name="Khalid Al Suwaidi",
        business_name="Oasis Spice & Oud House",
        trade_license_url="DED-AD-2026-PENDING-409.pdf",
    )

    # 2. Products with 512-D visual embeddings
    product_specs = [
        (
            vendor1_user["id"],
            v1["id"],
            "Khalas Premium Liwa Dates (1 kg)",
            "Dates",
            85.0,
            "Sun-ripened Khalas dates harvested from family palm groves in Liwa Oasis.",
            _make_product_card_image((246, 232, 212), (138, 75, 28), (218, 193, 158), "dates", "Khalas Dates • Al Dhafra Farms"),
        ),
        (
            vendor1_user["id"],
            v1["id"],
            "Dabbas Organic Date Syrup (500 ml)",
            "Dates",
            55.0,
            "Slow-pressed traditional date dibs with rich caramel notes.",
            _make_product_card_image((238, 224, 206), (112, 54, 18), (196, 172, 144), "dates", "Date Syrup • Al Dhafra Farms"),
        ),
        (
            vendor2_user["id"],
            v2["id"],
            "Sidr Mountain Raw Honey (500 g)",
            "Honey",
            180.0,
            "Unfiltered single-origin Sidr honey harvested near desert wadis.",
            _make_product_card_image((253, 243, 214), (204, 138, 16), (235, 211, 154), "honey", "Sidr Raw Honey • Liwa Apiary"),
        ),
        (
            vendor3_user["id"],
            v3["id"],
            "Handwoven Al-Sadu Table Runner",
            "Handicrafts",
            260.0,
            "Authentic camel-wool geometric weaving crafted by Al Dhafra artisans.",
            _make_product_card_image((244, 228, 224), (158, 27, 27), (214, 194, 184), "sadu", "Al-Sadu Runner • Bani Yas Collective"),
        ),
        (
            vendor3_user["id"],
            v3["id"],
            "Palm-Frond Khoos Woven Basket",
            "Handicrafts",
            95.0,
            "Hand-braided dried date-palm frond serving basket from Liwa Festival.",
            _make_product_card_image((245, 240, 222), (146, 112, 52), (222, 210, 178), "basket", "Khoos Basket • Bani Yas Collective"),
        ),
    ]

    created_products = []
    for uid, vid, name, cat, price, desc, pil_img in product_specs:
        b64 = matcher.image_to_base64(pil_img)
        emb = matcher.embed_image(pil_img)
        pid = db.create_product(uid, vid, name, cat, price, desc, b64, emb, status="active")
        created_products.append((pid, vid, name, pil_img, emb))

    # 3. Seed 1 approved visitor photo + 1 pending match for Vendor Dashboard demo
    dates_pid, dates_vid, dates_name, dates_img, dates_emb = created_products[0]
    visitor_dates_img = _make_product_card_image(
        (242, 224, 198), (148, 82, 32), (208, 184, 148), "dates", "#liwafest Visitor Shot • Held at Date Souq"
    )
    vis_emb = matcher.embed_image(visitor_dates_img)
    vis_b64 = matcher.image_to_base64(visitor_dates_img)
    photo_id_1, _ = db.upload_photo_with_authorization(
        uploader_id=visitor["id"],
        storage_b64=vis_b64,
        embedding_vector=vis_emb,
        matched_product_id=dates_pid,
        matched_vendor_id=dates_vid,
        match_confidence=matcher.cosine_similarity(vis_emb, dates_emb),
        candidate_matches=[{"product_id": dates_pid, "product_name": dates_name, "confidence": 0.96}],
        festival_location="Liwa Date Souq Booth #14",
        quality_score=91.2,
        auto_approved=False,
    )
    db.vendor_review_photo(vendor1_user["id"], photo_id_1, "approved")

    honey_pid, honey_vid, honey_name, _, honey_emb = created_products[2]
    visitor_honey_img = _make_product_card_image(
        (250, 238, 204), (196, 130, 18), (228, 202, 148), "honey", "#liwafest Visitor Shot • Honey Tasting Tent"
    )
    h_emb = matcher.embed_image(visitor_honey_img)
    h_b64 = matcher.image_to_base64(visitor_honey_img)
    db.upload_photo_with_authorization(
        uploader_id=visitor["id"],
        storage_b64=h_b64,
        embedding_vector=h_emb,
        matched_product_id=honey_pid,
        matched_vendor_id=honey_vid,
        match_confidence=matcher.cosine_similarity(h_emb, honey_emb),
        candidate_matches=[{"product_id": honey_pid, "product_name": honey_name, "confidence": 0.94}],
        festival_location="Liwa Honey Pavilion",
        quality_score=88.5,
        auto_approved=False,
    )
