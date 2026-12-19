"""
Al Dhafra Visitor-Contributed Photo Library & Marketplace (#liwafest)
Mobile-First (Web Desktop Optional) Streamlit Application

Deployable directly to Streamlit Community Cloud or Docker/AWS ECS (Blue-Green).
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import os
import re
from pathlib import Path

import pandas as pd
import streamlit as st
from PIL import Image

from database import (
    MIN_PASSWORD_LENGTH,
    OFFICIAL_CONSENT_STATEMENT,
    PLATFORM_FEE_RATE,
    AlDhafraDB,
    normalize_email,
    normalize_phone,
)
from otp import OTPError, OTPService, provider_from_config
from payments import STRIPE_PAYMENT_METHOD, PaymentError, confirm_checkout, start_checkout, sync_pending_payments
from payments import provider_from_config as payment_provider_from_config
from seed_data import DEMO_ACCOUNT_EMAILS, DEMO_PASSWORD, seed_if_empty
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


def read_config(*names: str) -> dict:
    """Read settings from environment variables, falling back to Streamlit secrets."""
    config = {}
    for name in names:
        value = os.getenv(name)
        if not value:
            try:
                value = st.secrets.get(name)
            except Exception:
                value = None
        if value:
            config[name] = str(value)
    return config


@st.cache_resource
def get_services():
    db = AlDhafraDB()
    matcher = VisualMatcher()
    seed_if_empty(db, matcher)
    otp_provider = provider_from_config(
        read_config(
            "TWILIO_API_KEY",
            "TWILIO_API_SECRET",
            "TWILIO_ACCOUNT_SID",
            "TWILIO_AUTH_TOKEN",
            "TWILIO_VERIFY_SERVICE_SID",
        )
    )
    # Fail closed: a half-configured Stripe setup disables checkout instead of falling back to demo payments.
    try:
        payment_provider = payment_provider_from_config(read_config("STRIPE_SECRET_KEY", "APP_BASE_URL"))
        payment_config_error = None
    except ValueError as exc:
        payment_provider, payment_config_error = None, str(exc)
    return db, matcher, OTPService(db, otp_provider), payment_provider, payment_config_error


db, matcher, otp_service, payment_provider, payment_config_error = get_services()
SHOW_DEMO_ACCOUNTS = os.getenv("AL_DHAFRA_DEMO_ACCOUNTS", "1") != "0"
FESTIVAL_LOCATIONS = [
    "Liwa Date Souq",
    "Liwa Honey Pavilion",
    "Al-Sadu Artisan Tent",
    "Al Dhafra Main Stage",
    "Desert Camp Market",
]
EMIRATES = ["Abu Dhabi", "Dubai", "Sharjah", "Ajman", "Umm Al Quwain", "Ras Al Khaimah", "Fujairah"]
PAYMENT_METHODS = ["Apple Pay (UAE)", "Google Pay", "nol Pay", "Hosted Card Field (Stripe Connect / Primer)"]
MARKET_VIEW, ACCOUNT_VIEW, CART_VIEW = "🛍️ Market", "👤 Account", "🛒 Cart"
COUNTRY_CODES = {
    "🇦🇪 +971": "+971",
    "🇸🇦 +966": "+966",
    "🇴🇲 +968": "+968",
    "🇶🇦 +974": "+974",
    "🇧🇭 +973": "+973",
    "🇰🇼 +965": "+965",
    "🇮🇳 +91": "+91",
    "🇵🇰 +92": "+92",
    "🇬🇧 +44": "+44",
    "🇺🇸 +1": "+1",
}


def compose_phone(country_code: str, local: str) -> str:
    """Join the picked country code with a local number; a full +/00 number typed in wins."""
    local = re.sub(r"[\s\-().]", "", local or "")
    if local.startswith(("+", "00")):
        return local
    return country_code + local.lstrip("0") if local else ""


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
    st.session_state.current_user_id = None
if "checkout_step" not in st.session_state:
    st.session_state.checkout_step = None

# Signed-out visitors browse as guests; sharing, photo management and checkout need an account.
current_user = db.get_user(st.session_state.current_user_id) if st.session_state.current_user_id else None
if st.session_state.current_user_id and not current_user:
    st.session_state.current_user_id = None


def password_stamp(user: dict) -> str:
    """Fingerprint of the stored password hash; it changes whenever the password is reset."""
    return hashlib.sha256((user.get("password_hash") or "").encode()).hexdigest()[:16]


def start_session(user: dict) -> None:
    st.session_state.current_user_id = user["id"]
    st.session_state.auth_stamp = password_stamp(user)


# A password reset signs out every other session of that account on its next rerun.
if current_user:
    if "auth_stamp" not in st.session_state:
        st.session_state.auth_stamp = password_stamp(current_user)
    elif st.session_state.auth_stamp != password_stamp(current_user):
        for key in ("current_user_id", "auth_stamp", "checkout", "last_order"):
            st.session_state.pop(key, None)
        st.session_state.current_user_id = None
        st.session_state.checkout_step = None
        current_user = None
        flash("Your password was changed, so you've been signed out. Please sign in again.")


def go_to(view: str) -> None:
    st.session_state.active_view = view


def finalize_hosted_payment(session_id: str) -> bool:
    """Complete an order only after Stripe itself confirms the session is paid for the exact amount."""
    try:
        order = confirm_checkout(db, payment_provider, session_id)
    except (PaymentError, ValueError) as exc:
        st.session_state.payment_error = str(exc)
        return False
    if order is None:
        st.session_state.payment_error = "Stripe hasn't confirmed this payment yet. Finish paying on Stripe's page, then check again."
        return False
    owner = bool(current_user) and current_user["id"] == order["buyer_id"]
    st.session_state.last_order = {**order, "delivery": order["delivery"] if owner else None}
    pending = st.session_state.get("stripe_checkout")
    if pending and pending["session_id"] == session_id:
        st.session_state.cart = []
        st.session_state.checkout_step = None
        st.session_state.pop("stripe_checkout", None)
    return True


# Return from Stripe's hosted page. The query string is only a hint: the server re-checks the session with Stripe.
if st.query_params.get("stripe_cancelled"):
    st.query_params.clear()
    st.session_state.active_view = CART_VIEW
    flash("Payment cancelled. Nothing was charged.")
elif st.query_params.get("stripe_session"):
    returned_session = st.query_params.get("stripe_session")
    st.query_params.clear()
    st.session_state.active_view = CART_VIEW
    if payment_provider:
        finalize_hosted_payment(returned_session)


def open_auth(mode: str) -> None:
    st.session_state.auth_mode = mode
    st.session_state.active_view = ACCOUNT_VIEW


def sign_in_prompt(action: str) -> None:
    st.info(f"Sign in or create an account to {action}.")
    st.button(
        "Sign in / Create account",
        type="primary",
        width="stretch",
        on_click=go_to,
        args=(ACCOUNT_VIEW,),
        key=f"prompt_{action}",
    )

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

    /* Top bar: logo + search field + cart bubble */
    .st-key-tm_topbar {{
        background: var(--tm-blush);
        margin: 0 {'-1rem' if is_mobile else '-2rem'} 0;
        padding: {'0.9rem 1rem' if is_mobile else '1rem 2rem'};
        border-bottom: 1px solid var(--tm-line);
        border-radius: {'27px 27px 0 0' if is_mobile else '0'};
        width: calc(100% + {'2rem' if is_mobile else '4rem'}) !important;
        max-width: none !important;
        flex-wrap: nowrap;
    }}
    .st-key-search_query {{ flex: 1 1 auto; min-width: 0; }}
    .st-key-search_query [data-baseweb="input"] {{
        border-radius: 999px;
        background: #FFFFFF;
        border: none;
        box-shadow: 0 2px 8px rgba(47,47,47,0.08);
    }}
    .st-key-search_query input {{ background: #FFFFFF; font-size: 0.9rem; }}

    .st-key-tm_signin .stButton button[kind], .st-key-tm_account .stButton button[kind] {{
        min-height: 42px;
        height: 42px;
        padding: 0 1.1rem;
        border-radius: 999px;
        border: none;
        background: var(--tm-teal);
        color: #FFFFFF;
        white-space: nowrap;
        box-shadow: 0 2px 8px rgba(47,47,47,0.08);
    }}
    .st-key-tm_signin .stButton button[kind]:hover, .st-key-tm_account .stButton button[kind]:hover {{
        background: var(--tm-teal-dark);
        color: #FFFFFF;
    }}
    .st-key-tm_account .stButton button[kind] {{
        width: 42px;
        padding: 0;
        border-radius: 50%;
        font-size: 0.8rem;
        letter-spacing: 0.04em;
    }}

    /* Sign-in sheet */
    .st-key-auth_card {{
        background: #FFFFFF;
        border: 1px solid var(--tm-line);
        border-radius: 28px;
        box-shadow: 0 18px 40px rgba(47,47,47,0.08);
        padding: 1.3rem 1.3rem 1.1rem;
        margin: 0.6rem auto 1rem;
        max-width: 480px;
    }}
    .st-key-auth_top {{ justify-content: space-between; }}
    .tm-chip {{
        display: inline-block;
        background: var(--tm-salmon);
        color: var(--tm-ink);
        font-family: var(--tm-serif);
        font-size: 0.85rem;
        letter-spacing: 0.12em;
        padding: 0.4rem 0.85rem;
    }}
    .st-key-auth_close .stButton button[kind] {{
        width: 48px;
        height: 48px;
        min-height: 48px;
        padding: 0;
        border: none;
        border-radius: 50%;
        background: #FFFFFF;
        color: var(--tm-muted);
        font-size: 1.1rem;
        box-shadow: 0 6px 18px rgba(47,47,47,0.14);
    }}
    .st-key-auth_close .stButton button[kind]:hover {{ background: var(--tm-blush); color: var(--tm-ink); }}
    .tm-auth-title {{
        font-family: var(--tm-serif);
        font-size: 2.6rem;
        line-height: 1.05;
        color: var(--tm-ink);
        margin: 0.7rem 0 0.35rem;
    }}
    .tm-auth-sub {{ color: #3F3B39; font-size: 1rem; margin: 0 0 0.6rem; }}
    .st-key-auth_card [data-testid="stForm"] {{ border: none; padding: 0; }}
    .st-key-auth_card [data-baseweb="input"], .st-key-auth_card [data-baseweb="select"] > div {{
        min-height: 54px;
        border-radius: 14px;
        border: 1px solid #DCD3CE;
        background: #FFFFFF;
    }}
    .st-key-auth_card input {{ background: #FFFFFF; font-size: 1rem; }}
    .st-key-auth_card [data-testid="stTextInputRootElement"] {{ background: #FFFFFF; }}
    .st-key-auth_card .stSelectbox div {{ background-color: transparent; }}
    [class*="_phone_row"] {{ flex-wrap: nowrap; }}
    [class*="_phone_row"] > div:first-child {{ flex: 0 0 122px; min-width: 122px; }}
    .st-key-auth_card .stFormSubmitButton > button {{
        min-height: 56px;
        margin-top: 0.3rem;
        border-radius: 999px;
        font-size: 1.05rem;
    }}
    .st-key-auth_card .stButton > button[kind="tertiary"] {{
        min-height: 36px;
        padding: 0;
        color: var(--tm-teal);
        font-weight: 600;
    }}
    .st-key-auth_card .stButton > button[kind="tertiary"]:hover {{ color: var(--tm-teal-dark); text-decoration: underline; }}
    .st-key-auth_links {{ justify-content: space-between; flex-wrap: wrap; }}
    .tm-fine {{ font-style: italic; color: var(--tm-muted); font-size: 0.8rem; margin: 0.4rem 0 0; }}

    /* Checkout stepper */
    .tm-steps {{ display: flex; gap: 0.5rem; margin: 0.2rem 0 1rem; }}
    .tm-steps span {{
        flex: 1;
        display: flex;
        align-items: center;
        gap: 0.4rem;
        padding-bottom: 0.45rem;
        border-bottom: 3px solid var(--tm-line);
        color: var(--tm-muted);
        font-size: 0.85rem;
        font-weight: 600;
    }}
    .tm-steps b {{
        width: 22px; height: 22px; border-radius: 50%;
        display: grid; place-items: center;
        background: var(--tm-line); color: var(--tm-ink); font-size: 0.75rem;
    }}
    .tm-steps span.active {{ color: var(--tm-ink); border-bottom-color: var(--tm-coral); }}
    .tm-steps span.active b {{ background: var(--tm-coral); color: #FFFFFF; }}
    .tm-steps span.done {{ color: var(--tm-teal); border-bottom-color: var(--tm-teal); }}
    .tm-steps span.done b {{ background: var(--tm-teal); color: #FFFFFF; }}
    .tm-logo {{
        font-family: var(--tm-serif);
        line-height: 1;
        text-align: center;
        color: var(--tm-ink);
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

    /* Role navigation as an underlined category row */
    .st-key-active_view {{ width: 100% !important; border-bottom: 1px solid var(--tm-line); margin-bottom: 0.4rem; }}
    .st-key-active_view [role="radiogroup"] {{
        flex-wrap: wrap;
        gap: 0 1.2rem;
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

    if current_user:
        st.markdown(f"### 👤 {current_user['display_name']}")
        st.caption(f"{current_user['role'].title()} • {current_user['email']}")
    else:
        st.markdown("### 👤 Guest")
        st.button("Sign in / Create account", on_click=go_to, args=(ACCOUNT_VIEW,), key="sidebar_signin")

    st.caption(f"WhatsApp OTP: **{'Demo (on-screen code)' if otp_service.is_demo else 'Twilio Verify'}**")
    st.caption(f"Visual Engine: **{matcher.backend_name}**")
    st.caption(f"Active Deployment: **{st.session_state.active_env}**")

# ---------------------------------------------------------------------------
# Compact Mobile-First Header + Role-Based Navigation Bar
# ---------------------------------------------------------------------------
cart_count = sum(item["qty"] for item in st.session_state.cart)
cart_total = sum(item["price"] * item["qty"] for item in st.session_state.cart)
with st.container(horizontal=True, vertical_alignment="center", gap="small", key="tm_topbar"):
    st.markdown(
        '<div class="tm-logo"><b>AL DHAFRA</b><small>HARVEST</small></div>',
        unsafe_allow_html=True,
        width="content",
    )
    search_query = st.text_input(
        "Search",
        placeholder="Search dates, honey, Sadu, producers…",
        label_visibility="collapsed",
        icon="🔍",
        key="search_query",
        on_change=go_to,
        args=(MARKET_VIEW,),
    ).strip()
    st.markdown(f'<div class="tm-cart">🛒<span>{cart_count}</span></div>', unsafe_allow_html=True, width="content")
    if current_user:
        initials = "".join(w[0] for w in current_user["display_name"].split()[:2]).upper()
        st.button(initials, key="tm_account", help="My account", on_click=go_to, args=(ACCOUNT_VIEW,))
    else:
        st.button("Sign in", key="tm_signin", on_click=open_auth, args=("signin",))

signed_in_line = (
    f"<p>Signed in as <b>{html.escape(current_user['display_name'])}</b> ({current_user['role'].upper()}).</p>"
    if current_user
    else ""
)
st.markdown(
    f"""
    <div class="dhafra-header">
        <div>
            <div class="brand">🌴 Al Dhafra Harvest • #liwafest</div>
            <h2>From the dunes to your door.</h2>{signed_in_line}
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
nav_options = [MARKET_VIEW, "📸 Share", "🖼️ My Photos", CART_VIEW]
user_role = current_user["role"] if current_user else "guest"
if user_role == "vendor":
    nav_options.insert(1, "🏪 Vendor Hub")
if user_role == "admin":
    nav_options.insert(1, "🛡️ Admin Ops")
nav_options += ["📘 Guide", ACCOUNT_VIEW]
if st.session_state.get("active_view") not in nav_options:
    st.session_state.active_view = MARKET_VIEW


def nav_label(opt: str) -> str:
    if opt == CART_VIEW:
        return f"{opt} ({cart_count})"
    if opt == ACCOUNT_VIEW and not current_user:
        return "👤 Sign in"
    return opt


active_tab = st.radio(
    "Navigation",
    nav_options,
    format_func=nav_label,
    horizontal=True,
    label_visibility="collapsed",
    key="active_view",
)

if st.session_state.get("flash_message"):
    st.toast(st.session_state.pop("flash_message"))


# ===========================================================================
# VIEW 1: MARKETPLACE
# ===========================================================================
if active_tab == "🛍️ Market":
    st.markdown("<div class='section-title'>🧺 Explore local producers</div>", unsafe_allow_html=True)
    category_filter = st.segmented_control(
        "Category",
        ["All", "Dates", "Honey", "Handicrafts"],
        default="All",
        label_visibility="collapsed",
    ) or "All"

    products = db.list_products(
        status="active",
        category=category_filter,
        active_vendors_only=True,
        search=search_query,
    )
    visitor_photos_by_product = {p["id"]: db.list_approved_visitor_photos(product_id=p["id"]) for p in products}
    products.sort(key=lambda p: -len(visitor_photos_by_product[p["id"]]))
    if search_query:
        st.caption(
            f"{len(products)} result{'s' if len(products) != 1 else ''} for “{search_query}”"
            + (f" in {category_filter}" if category_filter != "All" else "")
        )
    if not products:
        st.warning(
            f"No products match “{search_query}”. Try another word or clear the search."
            if search_query
            else "No active products found in this category."
        )
    else:
        grid_cols_count = 1 if is_mobile else 3
        for start in range(0, len(products), grid_cols_count):
            row_products = products[start : start + grid_cols_count]
            cols = st.columns(grid_cols_count)
            for col, prod in zip(cols, row_products):
                with col:
                    with st.container(border=True, key=f"card_{prod['id']}"):
                        prod_visitor_photos = visitor_photos_by_product[prod["id"]]

                        # Visitor photos join the product's images only after the vendor approves them.
                        images = [prod["official_image_b64"]] if prod["official_image_b64"] else []
                        images += [vph["storage_b64"] for vph in prod_visitor_photos]
                        if len(images) > 1:
                            for tab, img in zip(st.tabs([f"Photo {i + 1}" for i in range(len(images))]), images):
                                with tab:
                                    st.image(matcher.base64_to_image(img), width="stretch")
                        elif images:
                            st.image(matcher.base64_to_image(images[0]), width="stretch")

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
# GUEST GATE: SHARING AND PHOTO MANAGEMENT NEED A VERIFIED ACCOUNT
# ===========================================================================
elif active_tab == "📸 Share" and not current_user:
    st.markdown("#### Share Your Liwa Moment (`#liwafest`)")
    sign_in_prompt("share festival photos")

elif active_tab == "🖼️ My Photos" and not current_user:
    st.markdown("#### My Contributed Photos & Consent Controls")
    sign_in_prompt("manage your photos")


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

    festival_loc = st.selectbox("Festival Location Tag", FESTIVAL_LOCATIONS)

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
elif active_tab == CART_VIEW:

    def change_qty(idx: int, delta: int) -> None:
        item = st.session_state.cart[idx]
        item["qty"] += delta
        if item["qty"] < 1:
            st.session_state.cart.pop(idx)
        if not st.session_state.cart:
            st.session_state.checkout_step = None
        st.session_state.pop("stripe_checkout", None)

    def set_checkout_step(step) -> None:
        st.session_state.checkout_step = step
        st.session_state.pop("stripe_checkout", None)

    def cart_fingerprint() -> list:
        return [(i["product_id"], i["qty"]) for i in st.session_state.cart]

    def finish_order() -> None:
        st.session_state.pop("last_order", None)
        go_to(MARKET_VIEW)

    def cart_split_preview(items) -> tuple[float, float, dict]:
        subtotal = sum(i["price"] * i["qty"] for i in items)
        per_vendor: dict = {}
        for i in items:
            per_vendor[i["vendor_name"]] = per_vendor.get(i["vendor_name"], 0.0) + i["price"] * i["qty"]
        return subtotal, round(subtotal * PLATFORM_FEE_RATE, 2), per_vendor

    def render_order_summary(items) -> float:
        subtotal, fee, per_vendor = cart_split_preview(items)
        with st.container(border=True, key="order_summary"):
            st.markdown("**Order summary**")
            for i in items:
                l_col, r_col = st.columns([3, 1])
                l_col.caption(f"{i['qty']} × {i['name']}")
                r_col.caption(f"AED {i['price'] * i['qty']:,.2f}")
            st.divider()
            l_col, r_col = st.columns([3, 1])
            l_col.markdown("**Total**")
            r_col.markdown(f"**AED {subtotal:,.2f}**")
            st.caption(f"Split at payment: platform fee 5% = AED {fee:,.2f}")
            for vname, vgross in per_vendor.items():
                st.caption(f"• {vname}: AED {vgross * (1 - PLATFORM_FEE_RATE):,.2f} (direct transfer)")
        return subtotal

    step = st.session_state.checkout_step
    if st.session_state.cart:
        st.session_state.pop("last_order", None)
    last_order = st.session_state.get("last_order")
    if st.session_state.get("payment_error"):
        st.error(st.session_state.pop("payment_error"))

    if last_order:
        st.markdown("#### Order confirmed")
        n_payouts = len(last_order["payouts"])
        split_note = (
            f"{n_payouts} vendor split transfer(s) dispatched."
            if all(po["status"] == "sent" for po in last_order["payouts"])
            else f"{n_payouts} vendor share(s) recorded for payout."
        )
        st.success(f"Payment completed! Order **{last_order['order_number']}** • {split_note}")
        with st.container(border=True):
            st.markdown(f"**AED {last_order['total_amount']:,.2f}** paid with {last_order['payment_method']}")
            st.caption(f"Processor ref: `{last_order['processor_txn_id']}`")
            d = last_order.get("delivery")
            if not d:
                st.caption("Sign in to see delivery details in your order history.")
            elif d["method"] == "pickup":
                st.caption(f"📍 Pickup at **{d['pickup_point']}** • We'll WhatsApp {d['phone']} when it's ready.")
            else:
                st.caption(f"🚚 Delivery to {d['address']}, {d['area']}, {d['emirate']} • Updates on WhatsApp {d['phone']}.")
        st.button("Continue shopping", type="primary", width="stretch", on_click=finish_order)

    elif not st.session_state.cart:
        st.markdown("#### Your Cart")
        st.info("Your cart is empty. Browse **🛍️ Market** to add local Al Dhafra products.")

    elif step is None:
        st.markdown("#### Your Cart")
        for idx, item in enumerate(st.session_state.cart):
            with st.container(border=True, key=f"cart_line_{item['product_id']}"):
                c1, c2 = st.columns([3, 2], vertical_alignment="center")
                c1.markdown(f"**{item['name']}**  \n*{item['vendor_name']}* • AED {item['price']:.0f}")
                with c2:
                    q1, q2, q3 = st.columns([1, 1, 1], vertical_alignment="center")
                    q1.button("−", key=f"dec_{idx}", on_click=change_qty, args=(idx, -1), width="stretch")
                    q2.markdown(f"<div style='text-align:center;font-weight:600'>{item['qty']}</div>", unsafe_allow_html=True)
                    q3.button("+", key=f"inc_{idx}", on_click=change_qty, args=(idx, 1), width="stretch")
        render_order_summary(st.session_state.cart)
        if current_user:
            st.button(
                "Proceed to checkout",
                type="primary",
                width="stretch",
                on_click=set_checkout_step,
                args=("delivery",),
            )
        else:
            sign_in_prompt("check out")

    elif not current_user:
        st.session_state.checkout_step = None
        sign_in_prompt("check out")

    else:
        steps = [("delivery", "Delivery"), ("payment", "Payment"), ("review", "Review")]
        current_idx = [k for k, _ in steps].index(step)
        st.markdown("#### Checkout")
        st.markdown(
            "<div class='tm-steps'>"
            + "".join(
                f"<span class='{'done' if i < current_idx else 'active' if i == current_idx else ''}'>"
                f"<b>{i + 1}</b>{label}</span>"
                for i, (_, label) in enumerate(steps)
            )
            + "</div>",
            unsafe_allow_html=True,
        )
        checkout = st.session_state.setdefault("checkout", {})

        if step == "delivery":
            name = st.text_input("Full name", value=checkout.get("name", current_user["display_name"]))
            phone = st.text_input("WhatsApp number for order updates", value=checkout.get("phone", current_user["phone"] or ""))
            method = st.radio(
                "How would you like to receive your order?",
                ["delivery", "pickup"],
                format_func=lambda m: "🚚 Home delivery (UAE)" if m == "delivery" else "📍 Pick up at the festival",
                index=0 if checkout.get("method", "delivery") == "delivery" else 1,
                horizontal=True,
            )
            if method == "delivery":
                emirate = st.selectbox(
                    "Emirate", EMIRATES, index=EMIRATES.index(checkout.get("emirate", "Abu Dhabi"))
                )
                area = st.text_input("City / area", value=checkout.get("area", ""), placeholder="e.g., Madinat Zayed")
                address = st.text_input(
                    "Street, building & villa/flat",
                    value=checkout.get("address", ""),
                    placeholder="e.g., Villa 12, Street 4, Al Dhafra",
                )
            else:
                pickup_point = st.selectbox(
                    "Pickup point",
                    FESTIVAL_LOCATIONS,
                    index=FESTIVAL_LOCATIONS.index(checkout.get("pickup_point", FESTIVAL_LOCATIONS[0])),
                )
            notes = st.text_area("Notes for the producer (optional)", value=checkout.get("notes", ""), max_chars=300)

            b1, b2 = st.columns(2)
            b1.button("← Back to cart", width="stretch", on_click=set_checkout_step, args=(None,))
            if b2.button("Continue to payment", type="primary", width="stretch"):
                errors = []
                if not name.strip():
                    errors.append("Full name is required.")
                try:
                    phone = normalize_phone(phone)
                except ValueError as exc:
                    errors.append(str(exc))
                if method == "delivery" and (not area.strip() or not address.strip()):
                    errors.append("City/area and street address are required for home delivery.")
                if errors:
                    for e in errors:
                        st.error(e)
                else:
                    checkout.update({"name": name.strip(), "phone": phone, "method": method, "notes": notes.strip()})
                    if method == "delivery":
                        checkout.update({"emirate": emirate, "area": area.strip(), "address": address.strip()})
                    else:
                        checkout["pickup_point"] = pickup_point
                    st.session_state.checkout_step = "payment"
                    st.rerun()

        elif step == "payment":
            if payment_config_error:
                st.error(f"Online payment is unavailable: {payment_config_error}")
                pay_method = None
            elif payment_provider:
                pay_method = STRIPE_PAYMENT_METHOD
                st.markdown("**Payment method**")
                st.info("💳 Pay by card, Apple Pay or Google Pay on Stripe's secure page.")
                st.caption("🔒 Card details are entered only on Stripe's HTTPS page and are never seen or stored by this site.")
            else:
                pay_method = st.radio(
                    "Payment method",
                    PAYMENT_METHODS,
                    index=PAYMENT_METHODS.index(checkout.get("payment_method", PAYMENT_METHODS[0]))
                    if checkout.get("payment_method") in PAYMENT_METHODS
                    else 0,
                )
                st.caption("Demo mode: no real charge is made.")
            b1, b2 = st.columns(2)
            b1.button("← Back", width="stretch", on_click=set_checkout_step, args=("delivery",))
            if b2.button("Review order", type="primary", width="stretch", disabled=pay_method is None):
                checkout["payment_method"] = pay_method
                st.session_state.checkout_step = "review"
                st.rerun()

        else:
            with st.container(border=True):
                st.markdown("**Delivery**")
                if checkout["method"] == "pickup":
                    st.caption(f"📍 Pickup at {checkout['pickup_point']} • {checkout['name']} • {checkout['phone']}")
                else:
                    st.caption(
                        f"🚚 {checkout['name']} • {checkout['phone']}  \n"
                        f"{checkout['address']}, {checkout['area']}, {checkout['emirate']}"
                    )
                if checkout.get("notes"):
                    st.caption(f"Notes: {checkout['notes']}")
                st.markdown("**Payment**")
                st.caption(checkout["payment_method"])
            total = render_order_summary(st.session_state.cart)
            hosted = st.session_state.get("stripe_checkout")
            if hosted and hosted["cart"] != cart_fingerprint():
                st.session_state.pop("stripe_checkout", None)
                hosted = None
            b1, b2 = st.columns(2)
            b1.button("← Back", width="stretch", on_click=set_checkout_step, args=("payment",))
            if hosted:
                b2.link_button("Continue to secure payment →", hosted["url"], type="primary", width="stretch")
                st.caption("Stripe's page opens in a new tab. After paying, you'll see your confirmation there, or check it here.")
                if st.button("I've paid — confirm my order", width="stretch"):
                    if finalize_hosted_payment(hosted["session_id"]):
                        st.rerun()
                    st.error(st.session_state.pop("payment_error"))
            elif b2.button(f"Pay {total:,.2f} AED", type="primary", width="stretch", disabled=payment_config_error is not None):
                delivery = {k: checkout[k] for k in ("name", "phone", "method", "notes") if k in checkout}
                if checkout["method"] == "pickup":
                    delivery["pickup_point"] = checkout["pickup_point"]
                else:
                    delivery.update({k: checkout[k] for k in ("emirate", "area", "address")})
                if payment_provider:
                    try:
                        started = start_checkout(db, payment_provider, current_user["id"], st.session_state.cart, delivery)
                    except ValueError as exc:
                        st.error(f"Checkout failed: {exc} Please remove it from your cart and try again.")
                    except PaymentError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state.stripe_checkout = {
                            "session_id": started["session_id"],
                            "url": started["checkout_url"],
                            "cart": cart_fingerprint(),
                        }
                        st.rerun()
                else:
                    try:
                        result = db.process_split_payment(
                            buyer_id=current_user["id"],
                            cart_items=st.session_state.cart,
                            payment_method=checkout["payment_method"],
                            delivery=delivery,
                        )
                    except ValueError as exc:
                        st.error(f"Checkout failed: {exc} Please remove it from your cart and try again.")
                    else:
                        st.session_state.last_order = {
                            **result,
                            "payment_method": checkout["payment_method"],
                            "delivery": delivery,
                        }
                        st.session_state.cart = []
                        st.session_state.checkout_step = None
                        st.rerun()

    if current_user and step is None:
        st.markdown("#### My Order History")
        orders = db.list_buyer_payments(current_user["id"])
        if orders:
            for o in orders:
                with st.container(border=True):
                    st.markdown(
                        f"**{o['order_number']}** • {o['total_amount']:,.2f} {o['currency']} • "
                        f"`{o['status'].upper()}` • {o['payment_method']}"
                    )
                    items_line = ", ".join(f"{i['qty']} × {i['name']}" for i in o["line_items"])
                    st.caption(f"{items_line}  \n{o['created_at']} • Ref: `{o['processor_txn_id']}`")
                    if (
                        o["status"] == "pending"
                        and payment_provider
                        and (o["processor_txn_id"] or "").startswith("cs_")
                        and st.button("Check payment status", key=f"check_pay_{o['id']}")
                    ):
                        if finalize_hosted_payment(o["processor_txn_id"]):
                            st.rerun()
                        st.error(st.session_state.pop("payment_error"))
                    if o["delivery"]:
                        d = o["delivery"]
                        st.caption(
                            f"📍 Pickup: {d['pickup_point']}"
                            if d["method"] == "pickup"
                            else f"🚚 {d['area']}, {d['emirate']}"
                        )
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
        if payment_provider and st.button("Sync pending payments", help="Ask Stripe about unfinished checkouts"):
            synced = sync_pending_payments(db, payment_provider)
            st.info(
                f"{synced['completed']} paid order(s) completed • {synced['pending']} still unpaid • "
                f"{synced['failed']} couldn't be checked."
            )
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
# VIEW 8: ACCOUNT — SIGN IN / SIGN UP WITH WHATSAPP OTP
# ===========================================================================
elif active_tab == ACCOUNT_VIEW:

    def sign_out() -> None:
        st.session_state.current_user_id = None
        st.session_state.pop("auth_stamp", None)
        st.session_state.checkout_step = None
        st.session_state.pop("checkout", None)
        st.session_state.pop("last_order", None)
        st.session_state.active_view = MARKET_VIEW
        flash("Signed out.")

    def cancel_signup() -> None:
        st.session_state.pop("pending_signup", None)

    def cancel_reset() -> None:
        st.session_state.pop("pending_reset", None)

    if current_user:
        st.markdown("#### My Account")
        with st.container(border=True):
            st.markdown(f"**{current_user['display_name']}** • {current_user['role'].title()}")
            st.caption(f"✉️ {current_user['email']}")
            verified = (
                "<span class='badge-auth'>✓ WhatsApp verified</span>"
                if current_user.get("phone_verified_at")
                else "<span class='badge-withdrawn'>WhatsApp not verified</span>"
            )
            st.markdown(f"📱 {html.escape(current_user['phone'] or '—')} {verified}", unsafe_allow_html=True)
            if current_user["role"] == "vendor":
                vendor = db.get_vendor_by_user(current_user["id"])
                if vendor:
                    status_note = {
                        "pending": "Pending admin KYC review — your products go live once approved.",
                        "active": "Active — your products are live in the market.",
                        "suspended": "Suspended — contact the platform admin.",
                    }[vendor["status"]]
                    st.caption(f"🏪 {vendor['business_name']} • {status_note}")
        st.button("Sign out", width="stretch", on_click=sign_out)

    else:
        auth_mode = st.session_state.setdefault("auth_mode", "signin")

        def set_auth_mode(mode: str) -> None:
            st.session_state.auth_mode = mode

        def auth_heading(title: str, subtitle: str) -> None:
            with st.container(horizontal=True, vertical_alignment="center", key="auth_top"):
                st.markdown('<span class="tm-chip">AL DHAFRA HARVEST</span>', unsafe_allow_html=True, width="content")
                st.button("✕", key="auth_close", help="Back to the market", on_click=go_to, args=(MARKET_VIEW,))
            st.markdown(
                f'<div class="tm-auth-title">{title}</div><p class="tm-auth-sub">{subtitle}</p>',
                unsafe_allow_html=True,
            )

        def phone_row(prefix: str, label: str = "WhatsApp number") -> str:
            with st.container(horizontal=True, gap="small", key=f"{prefix}_phone_row"):
                code = st.selectbox(
                    "Country code", list(COUNTRY_CODES), key=f"{prefix}_cc", label_visibility="collapsed"
                )
                local = st.text_input(label, placeholder="50 123 4567", key=f"{prefix}_phone", label_visibility="collapsed")
            return compose_phone(COUNTRY_CODES[code], local)

        def auth_links(*links: tuple[str, str]) -> None:
            with st.container(horizontal=True, key="auth_links"):
                for label, mode in links:
                    st.button(label, type="tertiary", on_click=set_auth_mode, args=(mode,))

        def fine_print() -> None:
            st.markdown(
                '<p class="tm-fine">By continuing you agree to the Al Dhafra Harvest Terms &amp; Privacy Policy '
                "and to receive verification codes on WhatsApp.</p>",
                unsafe_allow_html=True,
            )

        with st.container(key="auth_card"):
            if auth_mode == "signin":
                auth_heading("Sign In", "Welcome back. Use your WhatsApp number or email to share photos and check out.")
                method = (
                    st.segmented_control(
                        "Sign in with",
                        ["WhatsApp", "Email"],
                        default="WhatsApp",
                        key="auth_login_method",
                        label_visibility="collapsed",
                    )
                    or "WhatsApp"
                )
                with st.form("signin_form", border=False):
                    if method == "WhatsApp":
                        login_id = phone_row("signin")
                    else:
                        login_id = st.text_input("Email", placeholder="you@example.ae", label_visibility="collapsed")
                    login_pw = st.text_input("Password", type="password", placeholder="Password", label_visibility="collapsed")
                    submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
                if submitted:
                    try:
                        user = db.authenticate(login_id, login_pw)
                    except PermissionError as exc:
                        st.error(str(exc))
                    else:
                        if user:
                            start_session(user)
                            flash(f"Welcome back, {user['display_name']}!")
                            st.rerun()
                        else:
                            st.error("Email/number or password is incorrect.")
                auth_links(("Forgot password?", "reset"), ("New here? Create an account", "signup"))
                fine_print()
                if SHOW_DEMO_ACCOUNTS:
                    with st.expander("Demo accounts"):
                        st.caption(f"Password for every demo account: `{DEMO_PASSWORD}`")
                        for u in db.list_users():
                            if u["email"] in DEMO_ACCOUNT_EMAILS:
                                st.caption(f"{u['role'].title()} — `{u['email']}` • `{u['phone']}`")

            elif auth_mode == "signup":
                pending = st.session_state.get("pending_signup")
                if not pending:
                    auth_heading("Create Account", "We'll send a 6-digit code to your WhatsApp to get started.")
                    su_role = (
                        st.segmented_control(
                            "Account type",
                            ["visitor", "vendor"],
                            format_func=lambda r: "Visitor / shopper" if r == "visitor" else "Vendor / producer",
                            default="visitor",
                            key="auth_signup_role",
                            label_visibility="collapsed",
                        )
                        or "visitor"
                    )
                    with st.form("signup_form", border=False):
                        su_name = st.text_input("Full name", placeholder="Full name", label_visibility="collapsed")
                        su_phone = phone_row("signup")
                        su_email = st.text_input("Email", placeholder="Email", label_visibility="collapsed")
                        su_biz = su_lic = ""
                        if su_role == "vendor":
                            su_biz = st.text_input(
                                "Business name", placeholder="Business name, e.g. Liwa Oasis Dates", label_visibility="collapsed"
                            )
                            su_lic = st.text_input(
                                "UAE trade licence ref",
                                placeholder="UAE trade licence ref (optional)",
                                label_visibility="collapsed",
                            )
                        su_pw = st.text_input(
                            f"Password (min {MIN_PASSWORD_LENGTH} characters)",
                            type="password",
                            placeholder=f"Password (min {MIN_PASSWORD_LENGTH} characters)",
                            label_visibility="collapsed",
                        )
                        su_pw2 = st.text_input(
                            "Confirm password", type="password", placeholder="Confirm password", label_visibility="collapsed"
                        )
                        send_code = st.form_submit_button("Send WhatsApp code", type="primary", width="stretch")
                    if send_code:
                        errors = []
                        if not su_name.strip():
                            errors.append("Full name is required.")
                        try:
                            su_email = normalize_email(su_email)
                            if db.find_user_by_login(su_email):
                                errors.append("An account with this email already exists. Sign in instead.")
                        except ValueError as exc:
                            errors.append(str(exc))
                        if su_role == "vendor" and not su_biz.strip():
                            errors.append("Business name is required for vendor accounts.")
                        if len(su_pw) < MIN_PASSWORD_LENGTH:
                            errors.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
                        elif su_pw != su_pw2:
                            errors.append("Passwords don't match.")
                        if not errors:
                            try:
                                started = otp_service.start(su_phone, purpose="signup")
                            except (ValueError, OTPError) as exc:
                                errors.append(str(exc))
                        if errors:
                            for e in errors:
                                st.error(e)
                        else:
                            st.session_state.pending_signup = {
                                "challenge_id": started.challenge_id,
                                "phone": started.phone,
                                "demo_code": started.demo_code,
                                "name": su_name.strip(),
                                "email": su_email,
                                "role": su_role,
                                "business_name": su_biz.strip(),
                                "trade_license": su_lic.strip(),
                                "password": su_pw,
                            }
                            st.rerun()
                    auth_links(("Already have an account? Sign in", "signin"))
                    fine_print()
                else:
                    auth_heading(
                        "Enter Code", f"We sent a 6-digit code on WhatsApp to <b>{html.escape(pending['phone'])}</b>."
                    )
                    if pending.get("demo_code"):
                        st.info(
                            f"Demo mode — WhatsApp delivery isn't configured, so your code is **{pending['demo_code']}**."
                        )
                    with st.form("otp_form", border=False):
                        code = st.text_input(
                            "Verification code", max_chars=6, placeholder="6-digit code", label_visibility="collapsed"
                        )
                        verify = st.form_submit_button("Verify & create account", type="primary", width="stretch")
                    if verify:
                        try:
                            otp_service.verify(pending["challenge_id"], code)
                            new_user = db.sign_up(
                                challenge_id=pending["challenge_id"],
                                email=pending["email"],
                                role=pending["role"],
                                display_name=pending["name"],
                                password=pending["password"],
                                business_name=pending["business_name"] or None,
                                trade_license_url=pending["trade_license"] or None,
                            )
                        except (OTPError, ValueError, PermissionError) as exc:
                            st.error(str(exc))
                        else:
                            st.session_state.pop("pending_signup")
                            start_session(new_user)
                            flash(
                                "WhatsApp verified — account created."
                                + (" Your vendor profile is pending admin KYC review." if new_user["role"] == "vendor" else "")
                            )
                            st.rerun()
                    with st.container(horizontal=True, key="auth_links"):
                        if st.button("Resend code", type="tertiary"):
                            try:
                                started = otp_service.start(pending["phone"], purpose="signup")
                            except (ValueError, OTPError) as exc:
                                st.error(str(exc))
                            else:
                                pending.update({"challenge_id": started.challenge_id, "demo_code": started.demo_code})
                                st.toast("New code sent on WhatsApp.")
                                st.rerun()
                        st.button("Change details", type="tertiary", on_click=cancel_signup)

            else:
                pending_reset = st.session_state.get("pending_reset")
                if otp_service.is_demo:
                    auth_heading("Reset Password", "Forgot your password, or never set one?")
                    st.info(
                        "Password reset is turned off in demo mode: on-screen codes would let anyone take over an "
                        "account. It works once WhatsApp delivery (Twilio Verify) is configured."
                    )
                    auth_links(("Back to sign in", "signin"))
                elif not pending_reset:
                    auth_heading(
                        "Reset Password",
                        "Forgot your password, or never set one? We'll send a code to your WhatsApp to confirm it's you.",
                    )
                    with st.form("reset_form", border=False):
                        rs_phone = phone_row("reset", "Account WhatsApp number")
                        rs_pw = st.text_input(
                            f"New password (min {MIN_PASSWORD_LENGTH} characters)",
                            type="password",
                            placeholder=f"New password (min {MIN_PASSWORD_LENGTH} characters)",
                            label_visibility="collapsed",
                        )
                        rs_pw2 = st.text_input(
                            "Confirm new password", type="password", placeholder="Confirm new password", label_visibility="collapsed"
                        )
                        send_reset = st.form_submit_button("Send reset code", type="primary", width="stretch")
                    if send_reset:
                        started = None
                        if len(rs_pw) < MIN_PASSWORD_LENGTH:
                            st.error(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
                        elif rs_pw != rs_pw2:
                            st.error("Passwords don't match.")
                        else:
                            try:
                                started = otp_service.start(rs_phone, purpose="password_reset")
                            except (ValueError, OTPError) as exc:
                                st.error(str(exc))
                        if started:
                            st.session_state.pending_reset = {
                                "challenge_id": started.challenge_id,
                                "phone": started.phone,
                                "demo_code": started.demo_code,
                                "password": rs_pw,
                            }
                            st.rerun()
                    auth_links(("Back to sign in", "signin"))
                    fine_print()
                else:
                    auth_heading(
                        "Enter Code",
                        f"We sent a 6-digit code on WhatsApp to <b>{html.escape(pending_reset['phone'])}</b>.",
                    )
                    if pending_reset.get("demo_code"):
                        st.info(
                            f"Demo mode — WhatsApp delivery isn't configured, so your code is **{pending_reset['demo_code']}**."
                        )
                    with st.form("reset_otp_form", border=False):
                        rs_code = st.text_input(
                            "WhatsApp code", max_chars=6, placeholder="6-digit code", label_visibility="collapsed"
                        )
                        confirm_reset = st.form_submit_button("Verify & set password", type="primary", width="stretch")
                    if confirm_reset:
                        try:
                            otp_service.verify(pending_reset["challenge_id"], rs_code)
                            user = db.reset_password(pending_reset["challenge_id"], pending_reset["password"])
                        except (OTPError, ValueError, PermissionError) as exc:
                            st.error(str(exc))
                        else:
                            st.session_state.pop("pending_reset")
                            start_session(user)
                            flash(f"Password set — welcome back, {user['display_name']}!")
                            st.rerun()
                    with st.container(horizontal=True, key="auth_links"):
                        if st.button("Send a new code", type="tertiary"):
                            try:
                                started = otp_service.start(pending_reset["phone"], purpose="password_reset")
                            except (ValueError, OTPError) as exc:
                                st.error(str(exc))
                            else:
                                pending_reset.update({"challenge_id": started.challenge_id, "demo_code": started.demo_code})
                                st.toast("New code sent on WhatsApp.")
                                st.rerun()
                        st.button("Use a different number", type="tertiary", on_click=cancel_reset)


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
               - **Auth**: Managed RBAC (`Clerk` / `Supabase Auth` + `Twilio Verify` WhatsApp OTP at sign-up, UAE trade license / `uqudo` KYC for vendors).
               - **Payments**: Stripe Checkout hosted payment page (card data never reaches the app), with vendor/platform splits recorded once Stripe confirms payment.
               - **Deployment**: Blue-Green zero-downtime routing + `pgroll` backward-compatible schema migrations.
            """
        )
