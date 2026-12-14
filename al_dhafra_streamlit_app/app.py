"""
Al Dhafra Visitor-Contributed Photo Library & Marketplace (#liwafest)
Mobile-First (Web Desktop Optional) Streamlit Application

Deployable directly to Streamlit Community Cloud or Docker/AWS ECS (Blue-Green).
"""

from __future__ import annotations

import base64
import html
import io
from pathlib import Path

import pandas as pd
import streamlit as st
from PIL import Image

from database import OFFICIAL_CONSENT_STATEMENT, PLATFORM_FEE_RATE, AlDhafraDB
from seed_data import seed_if_empty
from visual_matcher import VisualMatcher

# ---------------------------------------------------------------------------
# Page Configuration (Mobile-First Default; Wide Container Controlled via CSS)
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Al Dhafra • #liwafest Photo Library & Market",
    page_icon="🌴",
    layout="wide",
    initial_sidebar_state="collapsed",
)


@st.cache_resource
def get_services():
    db = AlDhafraDB()
    matcher = VisualMatcher()
    seed_if_empty(db, matcher)
    return db, matcher


db, matcher = get_services()


def flash(message: str) -> None:
    """Queue a toast that survives the st.rerun() that follows most actions."""
    st.session_state.flash_message = message


APP_DIR = Path(__file__).resolve().parent
GUIDES_DIR = APP_DIR / "guides"
# The interactive tutorial lives at the repo root so GitHub Pages keeps serving it as the site index.
TUTORIAL_HTML = APP_DIR.parent / "index.html"

# ---------------------------------------------------------------------------
# Session State Initialization
# ---------------------------------------------------------------------------
if "layout_mode" not in st.session_state:
    st.session_state.layout_mode = "Mobile-First"
if "cart" not in st.session_state:
    st.session_state.cart = []
if "active_env" not in st.session_state:
    st.session_state.active_env = "BLUE (v1.0.0 - Stable)"
if "current_user_id" not in st.session_state:
    users_list = db.list_users()
    # Default to the visitor persona for immediate mobile-first experience
    visitor_default = next((u for u in users_list if u["role"] == "visitor"), users_list[0])
    st.session_state.current_user_id = visitor_default["id"]

current_user = db.get_user(st.session_state.current_user_id)
if not current_user:
    users_list = db.list_users()
    current_user = users_list[0]
    st.session_state.current_user_id = current_user["id"]

# ---------------------------------------------------------------------------
# Mobile-First & Optional Web Desktop Responsive CSS
# ---------------------------------------------------------------------------
is_mobile = st.session_state.layout_mode == "Mobile-First"
max_width_css = "460px" if is_mobile else "1180px"
frame_css = (
    "border: 1px solid #EEE7E3; border-radius: 28px; box-shadow: 0 18px 40px rgba(47,47,47,0.08); "
    "background: #FDFBFC; margin: 0.75rem auto; padding: 0 1rem 3rem 1rem;"
    if is_mobile
    else "margin: 3.25rem auto 0 auto; padding: 0 2rem 3rem 2rem;"
)


@st.cache_data(show_spinner=False)
def hero_image_data_uri() -> str:
    image = Image.open(APP_DIR / "assets" / "products" / "khalas_dates.jpg").convert("RGB")
    image.thumbnail((520, 520))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


st.markdown(
    f"""
    <style>
    :root {{
        --tm-ink: #2F2F2F;
        --tm-muted: #6E6A68;
        --tm-teal: #087371;
        --tm-teal-dark: #065C5A;
        --tm-mint: #A1CDC7;
        --tm-coral: #FE624C;
        --tm-blush: #FBF4F0;
        --tm-salmon: #F3C4BF;
        --tm-line: #EEE7E3;
        --tm-serif: "DM Serif Display", Georgia, serif;
    }}
    .block-container {{
        max-width: {max_width_css} !important;
        {frame_css}
    }}
    [data-testid="stHeader"] {{ background: transparent; }}

    /* Top bar: logo + signed-in search pill + cart bubble */
    .tm-topbar {{
        display: flex;
        align-items: center;
        gap: 0.6rem;
        background: var(--tm-blush);
        margin: 0 {'-1rem' if is_mobile else '-2rem'} 0;
        padding: {'0.9rem 1rem' if is_mobile else '1rem 2rem'};
        border-bottom: 1px solid var(--tm-line);
        border-radius: {'27px 27px 0 0' if is_mobile else '0'};
    }}
    .tm-search {{
        flex: 1;
        display: flex;
        align-items: center;
        gap: 0.6rem;
        min-width: 0;
        background: #FFFFFF;
        border-radius: 999px;
        padding: 0.45rem 0.9rem 0.45rem 0.55rem;
        box-shadow: 0 2px 8px rgba(47,47,47,0.08);
        font-size: 0.82rem;
        color: var(--tm-muted);
    }}
    .tm-search .tm-user {{ flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .tm-logo {{
        font-family: var(--tm-serif);
        line-height: 1;
        text-align: center;
        color: var(--tm-ink);
        border-right: 1px solid var(--tm-line);
        padding-right: 0.6rem;
        white-space: nowrap;
    }}
    .tm-logo b {{ display: block; font-size: 0.78rem; letter-spacing: 0.14em; font-weight: 400; }}
    .tm-logo small {{ display: block; font-size: 0.5rem; letter-spacing: 0.3em; margin-top: 2px; }}
    .tm-cart {{
        position: relative;
        width: 42px;
        height: 42px;
        flex: none;
        border-radius: 50%;
        background: #FFFFFF;
        box-shadow: 0 2px 8px rgba(47,47,47,0.08);
        display: grid;
        place-items: center;
        font-size: 1.05rem;
    }}
    .tm-cart span {{
        position: absolute;
        top: -6px;
        right: -6px;
        min-width: 20px;
        height: 20px;
        padding: 0 5px;
        border-radius: 999px;
        background: #2E5B57;
        color: #FFFFFF;
        font-size: 0.68rem;
        font-weight: 700;
        display: grid;
        place-items: center;
        border: 2px solid var(--tm-blush);
    }}

    /* Hero banner */
    .dhafra-header {{
        position: relative;
        overflow: hidden;
        background: var(--tm-mint);
        margin: 0 {'-1rem' if is_mobile else '-2rem'} 0.4rem;
        padding: {'1.3rem 1rem 1.4rem' if is_mobile else '2.4rem 2rem'};
        min-height: {'210px' if is_mobile else '250px'};
        color: var(--tm-ink);
    }}
    .dhafra-header::after {{
        content: "";
        position: absolute;
        right: {'-2.5rem' if is_mobile else '2rem'};
        bottom: {'-2.5rem' if is_mobile else '-3rem'};
        width: {'190px' if is_mobile else '320px'};
        height: {'190px' if is_mobile else '320px'};
        border-radius: 50%;
        background: url("{hero_image_data_uri()}") center / cover no-repeat;
        box-shadow: 0 18px 40px rgba(6,92,90,0.25);
    }}
    .dhafra-header > div:first-child {{ position: relative; z-index: 1; max-width: {'62%' if is_mobile else '560px'}; }}
    .dhafra-header .brand {{ font-size: 0.82rem; color: #2E5B57; margin-bottom: 0.35rem; }}
    .dhafra-header h2 {{
        font-family: var(--tm-serif);
        font-weight: 400;
        font-size: {'1.6rem' if is_mobile else '2.4rem'};
        line-height: 1.15;
        margin: 0;
        padding: 0;
        color: var(--tm-ink);
    }}
    .dhafra-header p {{ margin: 0.5rem 0 0; font-size: 0.86rem; color: #31413F; }}
    .hero-badge {{
        position: relative;
        z-index: 1;
        display: inline-block;
        margin-top: 0.9rem;
        background: var(--tm-coral);
        color: #FFFFFF;
        padding: 0.5rem 1.1rem;
        border-radius: 999px;
        font-weight: 600;
        font-size: 0.82rem;
        box-shadow: 0 8px 18px -6px rgba(254,98,76,0.6);
    }}

    /* Role navigation as an underlined category row */
    .st-key-active_view {{ width: 100% !important; border-bottom: 1px solid var(--tm-line); margin-bottom: 0.4rem; }}
    .st-key-active_view [role="radiogroup"] {{
        flex-wrap: nowrap;
        overflow-x: auto;
        gap: 0 1.2rem;
        scrollbar-width: none;
    }}
    .st-key-active_view [role="radiogroup"] > div {{ flex: none; margin: 0; }}
    .st-key-active_view label[data-testid="stRadioOption"] {{
        margin: 0;
        padding: 0.55rem 0.1rem 0.45rem;
        border-bottom: 2px solid transparent;
        white-space: nowrap;
    }}
    .st-key-active_view label[data-testid="stRadioOption"] > div > div:first-child {{ display: none; }}
    .st-key-active_view label[data-testid="stRadioOption"] p {{
        font-family: var(--tm-serif);
        font-size: 1.08rem;
        color: var(--tm-muted);
        white-space: nowrap;
    }}
    .st-key-active_view label[data-selected="true"] {{ border-bottom-color: var(--tm-teal); }}
    .st-key-active_view label[data-selected="true"] p {{ color: var(--tm-ink); }}

    /* Headings */
    h1, h2, h3, h4, h5 {{ font-family: var(--tm-serif) !important; font-weight: 400 !important; letter-spacing: 0; }}
    .section-title {{
        font-family: var(--tm-serif);
        color: var(--tm-ink);
        font-size: {'1.45rem' if is_mobile else '1.7rem'};
        margin: 1.4rem 0 0.6rem;
    }}

    /* Cards, images and product details */
    [class*="st-key-card_"] {{
        border-radius: 16px !important;
        border-color: var(--tm-line) !important;
        background: #FFFFFF;
        box-shadow: 0 4px 14px rgba(47,47,47,0.06);
    }}
    [data-testid="stImage"] img {{ border-radius: 12px; }}
    .vendor-label {{
        font-size: 0.7rem;
        color: var(--tm-muted);
        text-transform: uppercase;
        letter-spacing: 0.06em;
        font-weight: 600;
    }}
    .price-tag {{
        font-weight: 700;
        color: var(--tm-ink);
        font-size: 1.25rem;
        line-height: 2.6rem;
    }}
    [data-testid="stTab"] p {{ font-weight: 600; }}

    /* Badges */
    .badge-auth, .badge-verified, .badge-withdrawn {{
        display: inline-block;
        padding: 0.18rem 0.6rem;
        border-radius: 6px;
        font-size: 0.7rem;
        font-weight: 600;
    }}
    .badge-auth {{ background: #E3F1EE; color: var(--tm-teal-dark); }}
    .badge-verified {{ background: var(--tm-salmon); color: #6B2A21; }}
    .badge-withdrawn {{ background: #FDE3DF; color: #B42318; }}

    /* Buttons: coral primary CTA, teal "Add" pills, outlined secondary */
    .stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {{
        min-height: 44px;
        font-weight: 600;
        transition: transform 0.08s ease, box-shadow 0.15s ease, background 0.15s ease;
    }}
    .stButton > button:active {{ transform: scale(0.98); }}
    .stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primaryFormSubmit"] {{
        background: var(--tm-coral);
        border-color: var(--tm-coral);
        color: #FFFFFF;
        box-shadow: 0 8px 18px -8px rgba(254,98,76,0.7);
    }}
    .stButton > button[kind="primary"]:hover {{ background: #F24E37; border-color: #F24E37; }}
    .stButton > button[kind="secondary"] {{ border-color: var(--tm-teal); color: var(--tm-teal); background: #FFFFFF; }}
    .stButton > button[kind="secondary"]:hover {{ background: #E3F1EE; }}
    [class*="st-key-add_"] .stButton > button {{ background: var(--tm-teal); border-color: var(--tm-teal); color: #FFFFFF; }}
    [class*="st-key-add_"] .stButton > button:hover {{ background: var(--tm-teal-dark); }}

    /* Category pills */
    [data-testid="stButtonGroup"] button {{ border-radius: 999px !important; padding: 0.3rem 1rem; }}
    [data-testid="stButtonGroup"] button[aria-checked="true"] {{
        background: var(--tm-teal) !important;
        border-color: var(--tm-teal) !important;
        color: #FFFFFF !important;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Sidebar: Role Switcher, Layout Toggle & Registration (Clerk/WhatsApp OTP Model)
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### 📱 Viewport Mode")
    selected_mode = st.radio(
        "Layout",
        ["Mobile-First", "Web Desktop"],
        index=0 if is_mobile else 1,
        horizontal=True,
        label_visibility="collapsed",
    )
    if selected_mode != st.session_state.layout_mode:
        st.session_state.layout_mode = selected_mode
        st.rerun()

    st.markdown("### 👤 Switch Persona (RBAC)")
    all_users = db.list_users()
    user_labels = {u["id"]: f"{u['display_name']} [{u['role'].upper()}]" for u in all_users}
    chosen_uid = st.selectbox(
        "Active User",
        options=[u["id"] for u in all_users],
        format_func=lambda uid: user_labels[uid],
        index=[u["id"] for u in all_users].index(st.session_state.current_user_id),
    )
    if chosen_uid != st.session_state.current_user_id:
        st.session_state.current_user_id = chosen_uid
        st.rerun()

    with st.expander("➕ Register New Account (WhatsApp OTP / KYC)"):
        with st.form("register_form", clear_on_submit=True):
            reg_name = st.text_input("Full Name", placeholder="e.g., Saeed Al Nuaimi")
            reg_email = st.text_input("Email", placeholder="saeed@example.ae")
            reg_phone = st.text_input("UAE WhatsApp Phone", placeholder="+971501234567")
            reg_role = st.selectbox("Role", ["visitor", "vendor"])
            reg_biz = st.text_input("Business Name (Vendors only)", placeholder="Liwa Oasis Dates")
            reg_lic = st.text_input("UAE Trade License Ref (Vendors)", placeholder="DED-AD-2026-XXXXX.pdf")
            submitted_reg = st.form_submit_button("Verify & Create Account", width="stretch")
            if submitted_reg:
                if not reg_name or not reg_email:
                    st.error("Name and email are required.")
                else:
                    try:
                        new_u = db.register_user(
                            email=reg_email,
                            phone=reg_phone or "+971500000000",
                            role=reg_role,
                            display_name=reg_name,
                            business_name=reg_biz if reg_role == "vendor" else None,
                            trade_license_url=reg_lic if reg_role == "vendor" else None,
                        )
                        st.session_state.current_user_id = new_u["id"]
                        flash(f"Account created via {'WhatsApp OTP' if reg_role == 'visitor' else 'Email + KYC'}.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Registration failed: {exc}")

    st.caption(f"Visual Engine: **{matcher.backend_name}**")
    st.caption(f"Active Deployment: **{st.session_state.active_env}**")

# ---------------------------------------------------------------------------
# Compact Mobile-First Header + Role-Based Navigation Bar
# ---------------------------------------------------------------------------
cart_count = sum(item["qty"] for item in st.session_state.cart)
cart_total = sum(item["price"] * item["qty"] for item in st.session_state.cart)
live_photo_count = len(db.list_approved_visitor_photos())
st.markdown(
    f"""
    <div class="tm-topbar">
        <div class="tm-search">
            <div class="tm-logo"><b>AL DHAFRA</b><small>HARVEST</small></div>
            <div class="tm-user">#liwafest · {html.escape(current_user['display_name'])}</div>
            <span>🔍</span>
        </div>
        <div class="tm-cart">🛒<span>{cart_count}</span></div>
    </div>
    <div class="dhafra-header">
        <div>
            <div class="brand">🌴 Al Dhafra Harvest • #liwafest</div>
            <h2>From the dunes to your door.</h2>
            <p>Real photos from Liwa Festival. Real producers from Al Dhafra.
            Signed in as <b>{html.escape(current_user['display_name'])}</b> ({current_user['role'].upper()}).</p>
            <div class="hero-badge">📷 {live_photo_count} visitor photo{'s' if live_photo_count != 1 else ''}</div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# Quick mobile-accessible viewport & role controls inline (no need to hunt for sidebar on phone)
ctrl_col1, ctrl_col2 = st.columns([1, 1])
with ctrl_col1:
    quick_mode = st.toggle("Desktop Wide View", value=not is_mobile)
    target_mode = "Web Desktop" if quick_mode else "Mobile-First"
    if target_mode != st.session_state.layout_mode:
        st.session_state.layout_mode = target_mode
        st.rerun()
with ctrl_col2:
    st.caption(f"🛒 Cart: **{cart_count}** item(s) • AED {cart_total:,.2f}")

# Role-based navigation tabs
# Option values stay stable (count shown via format_func) so the active view survives cart changes.
nav_options = ["🛍️ Market", "📸 Share", "🖼️ My Photos", "🛒 Cart"]
if current_user["role"] == "vendor":
    nav_options.insert(1, "🏪 Vendor Hub")
if current_user["role"] == "admin":
    nav_options.insert(1, "🛡️ Admin Ops")
nav_options.append("📘 Guide")

active_tab = st.radio(
    "Navigation",
    nav_options,
    format_func=lambda opt: f"{opt} ({cart_count})" if opt == "🛒 Cart" else opt,
    horizontal=True,
    label_visibility="collapsed",
    key="active_view",
)

if st.session_state.get("flash_message"):
    st.toast(st.session_state.pop("flash_message"))


# ===========================================================================
# VIEW 1: MARKETPLACE & APPROVED VISITOR PHOTO STRIP
# ===========================================================================
if active_tab == "🛍️ Market":
    approved_photos = db.list_approved_visitor_photos()

    st.markdown("<div class='section-title'>📷 Visitor snapshots from #liwafest</div>", unsafe_allow_html=True)
    if approved_photos:
        strip_cols = st.columns(2 if is_mobile else min(4, len(approved_photos)))
        for idx, ph in enumerate(approved_photos[:4]):
            with strip_cols[idx % len(strip_cols)]:
                st.image(matcher.base64_to_image(ph["storage_b64"]), width="stretch")
                st.markdown(
                    f"<span class='badge-auth'>✓ Authorized & Revocable</span>",
                    unsafe_allow_html=True,
                )
                st.caption(f"**{ph['product_name'] or 'Festival Item'}** • {ph['festival_location']}")
    else:
        st.info("No active visitor photos right now. Be the first to share a Liwa Festival moment!")

    st.markdown("<div class='section-title'>🧺 Explore local producers</div>", unsafe_allow_html=True)
    category_filter = st.segmented_control(
        "Category",
        ["All", "Dates", "Honey", "Handicrafts"],
        default="All",
        label_visibility="collapsed",
    ) or "All"

    products = db.list_products(status="active", category=category_filter, active_vendors_only=True)
    visitor_photos_by_product = {p["id"]: db.list_approved_visitor_photos(product_id=p["id"]) for p in products}
    products.sort(key=lambda p: -len(visitor_photos_by_product[p["id"]]))
    if not products:
        st.warning("No active products found in this category.")
    else:
        grid_cols_count = 1 if is_mobile else 3
        for start in range(0, len(products), grid_cols_count):
            row_products = products[start : start + grid_cols_count]
            cols = st.columns(grid_cols_count)
            for col, prod in zip(cols, row_products):
                with col:
                    with st.container(border=True, key=f"card_{prod['id']}"):
                        prod_visitor_photos = visitor_photos_by_product[prod["id"]]

                        tab_labels = ["Official Photo"]
                        if prod_visitor_photos:
                            tab_labels.append(f"Visitor Photos ({len(prod_visitor_photos)})")
                        img_tabs = st.tabs(tab_labels)

                        with img_tabs[0]:
                            if prod["official_image_b64"]:
                                st.image(
                                    matcher.base64_to_image(prod["official_image_b64"]),
                                    width="stretch",
                                )
                        if prod_visitor_photos:
                            with img_tabs[1]:
                                vph = prod_visitor_photos[0]
                                st.image(matcher.base64_to_image(vph["storage_b64"]), width="stretch")
                                st.markdown(
                                    "<span class='badge-auth'>From a Liwa Festival visitor</span>",
                                    unsafe_allow_html=True,
                                )
                                st.caption(f"Shared by {vph['uploader_name']} • Match {vph['match_confidence']*100:.0f}%")

                        verified_badge = (
                            "<span class='badge-verified'>✓ Verified Producer</span>"
                            if prod["vendor_status"] == "active"
                            else ""
                        )
                        st.markdown(
                            f"<div class='vendor-label'>🌿 {html.escape(prod['vendor_name'])}</div>",
                            unsafe_allow_html=True,
                        )
                        st.markdown(f"**{prod['name']}** {verified_badge}", unsafe_allow_html=True)
                        st.caption(prod["description"])
                        p_col, btn_col = st.columns([1, 1])
                        with p_col:
                            st.markdown(f"<div class='price-tag'>AED {prod['price']:.0f}</div>", unsafe_allow_html=True)
                        with btn_col:
                            if st.button("Add to Cart", key=f"add_{prod['id']}", width="stretch"):
                                existing = next(
                                    (c for c in st.session_state.cart if c["product_id"] == prod["id"]),
                                    None,
                                )
                                if existing:
                                    existing["qty"] += 1
                                else:
                                    st.session_state.cart.append(
                                        {
                                            "product_id": prod["id"],
                                            "name": prod["name"],
                                            "vendor_id": prod["vendor_id"],
                                            "vendor_name": prod["vendor_name"],
                                            "price": prod["price"],
                                            "qty": 1,
                                        }
                                    )
                                flash(f"Added {prod['name']} to cart")
                                st.rerun()


# ===========================================================================
# VIEW 2: SHARE YOUR LIWA MOMENT (STEP 1 CONSENT + STEP 2 VISUAL MATCH)
# ===========================================================================
elif active_tab == "📸 Share":
    st.markdown("#### Share Your Liwa Moment (`#liwafest`)")
    st.caption(
        "Compliant with UAE Federal Decree-Law No. 38 of 2021: your photo is never scraped. "
        "You explicitly authorize display and can withdraw it in one tap at any time."
    )

    input_mode = st.radio(
        "Photo Source",
        ["Upload from Gallery", "Take Photo (Mobile Camera)"],
        horizontal=True,
    )
    uploaded = (
        st.file_uploader("Choose a product or booth photo", type=["jpg", "jpeg", "png", "webp"])
        if input_mode == "Upload from Gallery"
        else st.camera_input("Capture product photo at the festival")
    )

    festival_loc = st.selectbox(
        "Festival Location Tag",
        [
            "Liwa Date Souq",
            "Liwa Honey Pavilion",
            "Al-Sadu Artisan Tent",
            "Al Dhafra Main Stage",
            "Desert Camp Market",
        ],
    )

    if uploaded is not None:
        pil_img = matcher.decode_image(uploaded.getvalue())
        st.image(pil_img, caption="Preview", width="stretch")

        # Quality Pre-Filter + 512-D Visual Matching
        quality = matcher.assess_quality(pil_img)
        query_vec = matcher.embed_image(pil_img)
        active_catalog = db.list_products(status="active", active_vendors_only=True)
        candidates, latency_ms = matcher.match_against_catalog(query_vec, active_catalog, top_k=5)

        q_col1, q_col2 = st.columns(2)
        q_col1.metric("Clarity Score", f"{quality.clarity_score:.0f}/100")
        q_col2.metric("Match Latency", f"{latency_ms:.1f} ms")

        if not quality.passed:
            st.warning(f"Quality pre-filter alert: {quality.reason} (You may still submit, or retake a sharper shot.)")

        st.markdown("##### Top Visual Matches (512-D Cosine Similarity)")
        if candidates:
            candidate_options = {
                c.product_id: f"{c.product_name} — {c.vendor_name} ({c.confidence*100:.1f}%)"
                for c in candidates
            }
            for c in candidates[:3]:
                st.progress(min(max(c.confidence, 0.0), 1.0), text=f"{c.product_name} ({c.confidence*100:.1f}%)")

            selected_prod_id = st.selectbox(
                "Confirm product to route this photo to:",
                options=[c.product_id for c in candidates],
                format_func=lambda pid: candidate_options[pid],
            )
            chosen_candidate = next(c for c in candidates if c.product_id == selected_prod_id)
        else:
            st.info("No active catalog products available to match.")
            chosen_candidate = None

        st.markdown("##### Explicit Revocable Authorization")
        consent_checked = st.checkbox(OFFICIAL_CONSENT_STATEMENT, value=False)

        if st.button(
            "Authorize & Submit Photo",
            type="primary",
            disabled=(not consent_checked or chosen_candidate is None),
            width="stretch",
        ):
            assert chosen_candidate is not None
            # Check vendor auto-approve threshold (>90% policy)
            matched_prod_record = next(p for p in active_catalog if p["id"] == chosen_candidate.product_id)
            auto_threshold = float(matched_prod_record.get("auto_approve_threshold") or 0.92)
            is_auto = chosen_candidate.confidence >= auto_threshold and quality.passed

            b64_img = matcher.image_to_base64(pil_img)
            photo_id, auth_id = db.upload_photo_with_authorization(
                uploader_id=current_user["id"],
                storage_b64=b64_img,
                embedding_vector=query_vec,
                matched_product_id=chosen_candidate.product_id,
                matched_vendor_id=chosen_candidate.vendor_id,
                match_confidence=chosen_candidate.confidence,
                candidate_matches=[c.__dict__ for c in candidates],
                festival_location=festival_loc,
                quality_score=quality.clarity_score,
                auto_approved=is_auto,
            )
            if is_auto:
                st.success(
                    f"Photo authorized & auto-approved ({chosen_candidate.confidence*100:.1f}% match ≥ "
                    f"{auto_threshold*100:.0f}% vendor threshold)! Reward unlocked: 5% off next order (Code: LIWA5)."
                )
            else:
                st.success(
                    f"Photo authorized & routed to **{chosen_candidate.vendor_name}** for confirmation! "
                    "Reward unlocked: 5% off next order (Code: LIWA5)."
                )
            st.caption(f"Recorded in `photos`, `authorizations`, and `audit_events`.")


# ===========================================================================
# VIEW 3: MY PHOTOS & ONE-CLICK WITHDRAWAL (STEP 4 LIFECYCLE)
# ===========================================================================
elif active_tab == "🖼️ My Photos":
    st.markdown("#### My Contributed Photos & Consent Controls")
    st.caption("You retain full rights over your photography. Withdrawing removes the photo from all product pages.")

    my_photos = db.list_user_photos(current_user["id"])
    if not my_photos:
        st.info("You haven't shared any Liwa Festival photos yet. Tap **📸 Share** to contribute.")
    else:
        for ph in my_photos:
            with st.container(border=True):
                c1, c2 = st.columns([1, 2])
                with c1:
                    st.image(matcher.base64_to_image(ph["storage_b64"]), width="stretch")
                with c2:
                    st.markdown(f"**{ph['product_name'] or 'Unmatched Product'}**")
                    st.caption(f"Vendor: {ph['vendor_name'] or 'N/A'} • {ph['festival_location']}")
                    st.caption(f"Photo status: `{ph['status']}` • Match: {ph['match_confidence']*100:.1f}%")
                    if ph["auth_status"] == "active":
                        st.markdown("<span class='badge-auth'>Authorization Active</span>", unsafe_allow_html=True)
                        if st.button("Withdraw Authorization & Remove", key=f"withdraw_{ph['id']}", width="stretch"):
                            db.withdraw_photo_authorization(current_user["id"], ph["id"])
                            flash("Authorization withdrawn. Photo removed from public display and logged.")
                            st.rerun()
                    else:
                        st.markdown("<span class='badge-withdrawn'>Authorization Withdrawn</span>", unsafe_allow_html=True)
                        st.caption(f"Withdrawn at: {ph['withdrawn_at']}")


# ===========================================================================
# VIEW 4: VENDOR HUB (STEP 3 CONFIRMATION, BULK REVIEW, CATALOG, PAYOUTS)
# ===========================================================================
elif active_tab == "🏪 Vendor Hub":
    vendor = db.get_vendor_by_user(current_user["id"])
    if not vendor:
        st.error("No vendor profile linked to this account.")
    else:
        st.markdown(f"#### 🏪 {vendor['business_name']}")
        st.caption(f"KYC Status: `{vendor['status'].upper()}` • Payout Account: `{vendor['payout_account_id']}`")

        v_tab1, v_tab2, v_tab3, v_tab4 = st.tabs(["Pending Matches", "Live Photos", "Products", "Payouts"])

        with v_tab1:
            # Auto-approve threshold setting
            new_thresh = st.slider(
                "Auto-Approve High-Confidence Matches (%)",
                min_value=80,
                max_value=100,
                value=int(round((vendor.get("auto_approve_threshold") or 0.92) * 100)),
                help="Matches above this similarity score auto-publish with post-hoc removal rights.",
            )
            if abs(new_thresh / 100.0 - float(vendor.get("auto_approve_threshold") or 0.92)) > 0.001:
                db.update_vendor_auto_approve(current_user["id"], vendor["id"], new_thresh / 100.0)
                st.toast(f"Auto-approve threshold updated to {new_thresh}%")

            pending = db.list_vendor_photos(vendor["id"], status="pending")
            if not pending:
                st.success("All caught up! No pending visitor photos waiting for review.")
            else:
                b1, b2 = st.columns(2)
                if b1.button(f"✓ Bulk Approve All ({len(pending)})", type="primary", width="stretch"):
                    for ph in pending:
                        if ph["auth_status"] == "active":
                            db.vendor_review_photo(current_user["id"], ph["id"], "approved")
                    flash("Approved all pending matches!")
                    st.rerun()
                if b2.button("✕ Bulk Reject All", width="stretch"):
                    for ph in pending:
                        db.vendor_review_photo(current_user["id"], ph["id"], "rejected")
                    flash("Rejected all pending matches.")
                    st.rerun()

                for ph in pending:
                    with st.container(border=True):
                        st.image(matcher.base64_to_image(ph["storage_b64"]), width="stretch")
                        st.markdown(
                            f"**Candidate for:** {ph['product_name']}  \n"
                            f"Confidence: **{ph['match_confidence']*100:.1f}%** • Clarity: {ph['quality_score']:.0f}/100  \n"
                            f"Uploaded by {ph['uploader_name']} at {ph['festival_location']}"
                        )
                        a_col, r_col = st.columns(2)
                        if a_col.button("✓ Confirm & Display", key=f"app_{ph['id']}", type="primary", width="stretch"):
                            db.vendor_review_photo(current_user["id"], ph["id"], "approved")
                            flash("Photo published to product page!")
                            st.rerun()
                        if r_col.button("✕ Reject Match", key=f"rej_{ph['id']}", width="stretch"):
                            db.vendor_review_photo(current_user["id"], ph["id"], "rejected")
                            flash("Photo rejected.")
                            st.rerun()

        with v_tab2:
            live_photos = db.list_vendor_photos(vendor["id"], status="approved")
            if not live_photos:
                st.info("No live visitor photos displayed yet.")
            for ph in live_photos:
                with st.container(border=True):
                    st.image(matcher.base64_to_image(ph["storage_b64"]), width="stretch")
                    st.caption(f"{ph['product_name']} • Authorized by {ph['uploader_name']}")
                    if st.button("Remove from Product Page", key=f"rem_{ph['id']}", width="stretch"):
                        db.vendor_review_photo(current_user["id"], ph["id"], "rejected")
                        flash("Photo removed from display.")
                        st.rerun()

        with v_tab3:
            v_products = db.list_products(status=None, vendor_id=vendor["id"])
            for p in v_products:
                st.markdown(f"- **{p['name']}** ({p['category']}) — **{p['price']:.0f} AED** `{p['status']}`")

            with st.expander("➕ Add New Product"):
                with st.form("add_product_form", clear_on_submit=True):
                    p_name = st.text_input("Product Name")
                    p_cat = st.selectbox("Category", ["Dates", "Honey", "Handicrafts"])
                    p_price = st.number_input("Price (AED)", min_value=5.0, value=90.0, step=5.0)
                    p_desc = st.text_area("Description")
                    p_img = st.file_uploader("Official Product Photo", type=["jpg", "jpeg", "png"])
                    if st.form_submit_button("Create Product", width="stretch"):
                        if not p_name or not p_img:
                            st.error("Product name and an official photo are required for visual matching.")
                        else:
                            pil = matcher.decode_image(p_img.getvalue())
                            emb = matcher.embed_image(pil)
                            b64 = matcher.image_to_base64(pil)
                            db.create_product(
                                current_user["id"], vendor["id"], p_name, p_cat, p_price, p_desc, b64, emb
                            )
                            flash(f"Created '{p_name}' with 512-D visual embedding!")
                            st.rerun()

        with v_tab4:
            payouts = db.list_vendor_payouts(vendor["id"])
            total_earned = sum(p["amount"] for p in payouts)
            st.metric("Total Vendor Payouts", f"{total_earned:,.2f} AED")
            if payouts:
                df_po = pd.DataFrame(payouts)[
                    ["created_at", "amount", "currency", "payment_method", "status", "processor_transfer_id"]
                ]
                st.dataframe(df_po, width="stretch", hide_index=True)
            else:
                st.info("No payouts yet. Purchases of your products will automatically split here.")


# ===========================================================================
# VIEW 5: CART & HOSTED-FIELD SPLIT CHECKOUT (PAYMENTS -> PAYOUTS)
# ===========================================================================
elif active_tab == "🛒 Cart":
    st.markdown("#### Cart & Marketplace Split Checkout")
    if not st.session_state.cart:
        st.info("Your cart is empty. Browse **🛍️ Market** to add local Al Dhafra products.")
    else:
        subtotal = 0.0
        vendor_preview = {}
        for idx, item in enumerate(st.session_state.cart):
            line = item["price"] * item["qty"]
            subtotal += line
            vendor_preview[item["vendor_name"]] = vendor_preview.get(item["vendor_name"], 0.0) + line
            c1, c2, c3 = st.columns([3, 1, 1])
            c1.markdown(f"**{item['name']}**  \n*{item['vendor_name']}*")
            c2.markdown(f"{item['qty']} × {item['price']:.0f} AED")
            if c3.button("✕", key=f"rm_cart_{idx}"):
                st.session_state.cart.pop(idx)
                st.rerun()

        fee = round(subtotal * PLATFORM_FEE_RATE, 2)
        st.divider()
        st.markdown(f"**Total to Pay:** `{subtotal:,.2f} AED`")
        st.caption(f"Automatic Split at Checkout: Platform Fee (5%) = {fee:.2f} AED • Producer Payouts:")
        for vname, vgross in vendor_preview.items():
            st.caption(f"• {vname}: **{vgross * (1 - PLATFORM_FEE_RATE):,.2f} AED** (direct transfer)")

        pay_method = st.selectbox(
            "Hosted Payment Method (PCI DSS Level 4 — card data never touches platform servers)",
            ["Apple Pay (UAE)", "Google Pay", "nol Pay", "Hosted Card Field (Stripe Connect / Primer)"],
        )

        if st.button(f"Pay {subtotal:,.2f} AED Securely", type="primary", width="stretch"):
            try:
                result = db.process_split_payment(
                    buyer_id=current_user["id"],
                    cart_items=st.session_state.cart,
                    payment_method=pay_method,
                )
            except ValueError as exc:
                st.error(f"Checkout failed: {exc} Please remove it from your cart and try again.")
            else:
                st.session_state.cart = []
                st.session_state.last_order_msg = (
                    f"Payment completed! Processor Txn: `{result['processor_txn_id']}` • "
                    f"{len(result['payouts'])} vendor split transfer(s) dispatched."
                )
                st.rerun()

    if st.session_state.get("last_order_msg"):
        st.success(st.session_state.pop("last_order_msg"))

    st.markdown("#### My Order History")
    orders = db.list_buyer_payments(current_user["id"])
    if orders:
        for o in orders:
            with st.container(border=True):
                st.markdown(f"**{o['total_amount']:,.2f} {o['currency']}** • `{o['status'].upper()}` • {o['payment_method']}")
                st.caption(f"Ref: `{o['processor_txn_id']}` • {o['created_at']}")
    else:
        st.caption("No completed orders yet.")


# ===========================================================================
# VIEW 6: ADMIN OPS (KYC, RECONCILIATION, AUDIT FEED, BLUE-GREEN)
# ===========================================================================
elif active_tab == "🛡️ Admin Ops":
    st.markdown("#### 🛡️ Platform Admin Operations")
    a_tab1, a_tab2, a_tab3, a_tab4 = st.tabs(["Vendor KYC", "Reconciliation", "Audit Trail", "Blue-Green"])

    with a_tab1:
        vendors = db.list_vendors()
        for v in vendors:
            with st.container(border=True):
                st.markdown(f"**{v['business_name']}** (`{v['status'].upper()}`)")
                st.caption(f"Owner: {v['display_name']} • License: `{v['trade_license_url']}`")
                k1, k2 = st.columns(2)
                if v["status"] != "active":
                    if k1.button("✓ Approve KYC", key=f"kyc_ok_{v['id']}", type="primary", width="stretch"):
                        db.update_vendor_status(current_user["id"], v["id"], "active")
                        st.rerun()
                if v["status"] != "suspended":
                    if k2.button("Suspend", key=f"kyc_sus_{v['id']}", width="stretch"):
                        db.update_vendor_status(current_user["id"], v["id"], "suspended")
                        st.rerun()

    with a_tab2:
        rec = db.get_reconciliation_summary()
        m1, m2, m3 = st.columns(3)
        m1.metric("Collected", f"{rec['total_collected']:,.2f} AED")
        m2.metric("Disbursed", f"{rec['total_disbursed']:,.2f} AED")
        m3.metric("Platform Fees", f"{rec['total_fees']:,.2f} AED")
        if rec["balanced"]:
            st.success("Reconciliation Balanced: SUM(payments) == SUM(payouts) + SUM(platform_fees) (0.00 AED variance).")
        else:
            st.error(f"Discrepancy detected: {rec['discrepancy']:.2f} AED")
        if rec["rows"]:
            st.dataframe(pd.DataFrame(rec["rows"]), width="stretch", hide_index=True)

    with a_tab3:
        etype = st.selectbox("Filter Entity Type", ["all", "photo", "payment", "payout", "vendor", "product", "user"])
        events = db.get_audit_events(entity_type=etype, limit=50)
        if events:
            df_ev = pd.DataFrame(
                [
                    {
                        "id": e["id"],
                        "timestamp": e["timestamp"],
                        "actor": e["display_name"] or "System",
                        "event": e["event_type"],
                        "entity": e["entity_type"],
                    }
                    for e in events
                ]
            )
            st.dataframe(df_ev, width="stretch", hide_index=True)

    with a_tab4:
        st.markdown("##### Zero-Downtime Blue-Green Deployment Control")
        st.info(f"Live Production Router Target: **{st.session_state.active_env}**")
        bg1, bg2 = st.columns(2)
        if bg1.button("Switch Traffic → GREEN (v1.1.0)", type="primary", width="stretch"):
            st.session_state.active_env = "GREEN (v1.1.0 - Validated)"
            flash("Load balancer cutover complete in <1s with zero dropped requests.")
            st.rerun()
        if bg2.button("Instant Rollback → BLUE (v1.0.0)", width="stretch"):
            st.session_state.active_env = "BLUE (v1.0.0 - Stable)"
            flash("Instant rollback executed to untouched BLUE environment.")
            st.rerun()


# ===========================================================================
# VIEW 7: STEP-BY-STEP ARCHITECTURE & MODELS OF CHOICE
# ===========================================================================
elif active_tab == "📘 Guide":
    st.markdown("#### Platform Guide, Design Mockups & Architecture")
    g_tab1, g_tab2, g_tab3, g_tab4, g_tab5 = st.tabs(
        ["Interactive Tutorial", "Storefront Mockup", "DB Wireframe", "24h Activity Loop", "Architecture"]
    )
    guide_height = 900 if is_mobile else 1100
    with g_tab1:
        st.caption("Guided role simulation: Visitor → Vendor → Admin with a live 8-table database view.")
        if TUTORIAL_HTML.exists():
            st.iframe(TUTORIAL_HTML, height=guide_height)
        else:
            st.info("Interactive tutorial (index.html) is not bundled with this deployment.")
    with g_tab2:
        st.caption("Original \"Al Dhafra Harvest\" storefront design this app's styling is based on.")
        st.iframe(GUIDES_DIR / "local_harvest_storefront.html", height=guide_height)
    with g_tab3:
        st.caption("Relational schema wireframe for the 8 core tables and their foreign keys.")
        st.iframe(GUIDES_DIR / "relational_db_wireframe.html", height=guide_height)
    with g_tab4:
        st.caption("24-hour loop: visitor upload → vendor confirmation → buyer purchase → payout.")
        st.iframe(GUIDES_DIR / "activity_loop_24h.html", height=guide_height)
    with g_tab5:
        st.markdown("#### Step-by-Step Functions & Models of Choice")
        st.markdown(
            """
            1. **Step 1 — Visitor Upload + Explicit Revocable Consent (`photos` + `authorizations`)**
               - Replaces illegal Instagram scraping with UAE Federal Decree-Law No. 38 of 2021 compliant opt-in consent.
               - Mobile camera (`st.camera_input`) or gallery upload + mandatory authorization checkbox + 1-tap withdrawal.
            2. **Step 2 — 512-D Visual Recognition Matching (`visual_matcher.py`)**
               - **Production Model**: OpenAI **CLIP ViT-B/32** (`512-D` L2-normalized vectors, `<100ms` cosine similarity).
               - **Streamlit Cloud Default**: Deterministic **512-D Multi-Scale Visual Descriptor** (Pillow + NumPy spatial RGB/HSV + edge orientation histograms) with identical cosine-similarity contract and zero GPU requirement.
               - Includes automatic **image clarity pre-filter** (Laplacian sharpness + resolution floor).
            3. **Step 3 — Vendor Confirmation & Curation (`Vendor Hub`)**
               - Top 3–5 matches route to the vendor with confidence scores, individual/bulk approve & reject, and optional **Auto-Approve (>90%)** with post-hoc removal rights.
            4. **Step 4 — Relational ACID Core, Split Payments & Zero-Downtime Ops (`database.py`)**
               - **Database**: 8-table relational schema (`users`, `vendors`, `products`, `photos`, `authorizations`, `payments`, `payouts`, `audit_events`) with strict foreign keys (`SQLite` locally, drop-in `PostgreSQL/Supabase` in production).
               - **Auth**: Managed RBAC (`Clerk` / `Supabase Auth` + `Telesign` WhatsApp OTP for visitors, UAE trade license / `uqudo` KYC for vendors).
               - **Payments**: Hosted-field PCI DSS Level 4 checkout (`Stripe Connect` / `Primer`) splitting vendor payouts at transaction time.
               - **Deployment**: Blue-Green zero-downtime routing + `pgroll` backward-compatible schema migrations.
            """
        )
