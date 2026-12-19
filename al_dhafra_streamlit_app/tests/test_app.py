from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from seed_data import DEMO_ACCOUNT_EMAILS, DEMO_PASSWORD

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("AL_DHAFRA_DB_PATH", str(tmp_path / "app.db"))
    st.cache_resource.clear()
    at = AppTest.from_file(APP_PATH, default_timeout=60)
    at.run()
    assert not at.exception
    return at


def _nav(at):
    return next(r for r in at.radio if r.label == "Navigation")


def _button(at, label):
    return next(b for b in at.button if b.label == label and b.key != "tm_signin")


def _input(at, label):
    return next(t for t in at.text_input if t.label == label)


def _sign_in(at, login, password=DEMO_PASSWORD):
    _nav(at).set_value("👤 Account").run()
    at.segmented_control(key="auth_login_method").set_value("Email").run()
    _input(at, "Email").input(login)
    _input(at, "Password").input(password)
    _button(at, "Sign in").click().run()
    assert not at.exception


def test_guest_sees_every_view_and_sign_in_prompts(app):
    for view in _nav(app).options:
        _nav(app).set_value(view).run()
        assert not app.exception, (view, app.exception)
    _nav(app).set_value("📸 Share").run()
    assert any("Sign in" in i.value for i in app.info)


def test_every_view_renders_for_every_account(app):
    for email in DEMO_ACCOUNT_EMAILS:
        _sign_in(app, email)
        assert any(s.value.startswith("### 👤") and "Guest" not in s.value for s in app.sidebar.markdown)
        for view in _nav(app).options:
            _nav(app).set_value(view).run()
            assert not app.exception, (email, view, app.exception)
        _nav(app).set_value("👤 Account").run()
        _button(app, "Sign out").click().run()


def test_wrong_password_rejected(app):
    _sign_in(app, "amna.visitor@liwa.ae", "nope-nope")
    assert any("incorrect" in e.value for e in app.error)


def test_search_filters_market(app):
    app.text_input(key="search_query").input("honey").run()
    assert any("1 result" in c.value for c in app.caption)
    app.text_input(key="search_query").input("zzz").run()
    assert any("No products match" in w.value for w in app.warning)


def test_header_sign_in_button_and_whatsapp_login(app):
    next(b for b in app.button if b.key == "tm_signin").click().run()
    assert _nav(app).value == "👤 Account"
    app.selectbox(key="signin_cc").set_value("🇦🇪 +971")
    app.text_input(key="signin_phone").input("050 111 2233")
    _input(app, "Password").input(DEMO_PASSWORD)
    _button(app, "Sign in").click().run()
    assert not app.exception
    assert any("Amna" in s.value for s in app.sidebar.markdown)
    assert any(b.key == "tm_account" and b.label == "AA" for b in app.button)
    assert not any(b.key == "tm_signin" for b in app.button)


def test_signup_with_whatsapp_otp(app):
    _nav(app).set_value("👤 Account").run()
    _button(app, "New here? Create an account").click().run()
    _input(app, "Full name").input("Saeed Al Nuaimi")
    _input(app, "Email").input("saeed@example.ae")
    _input(app, "WhatsApp number").input("0551234567")
    _input(app, "Password (min 8 characters)").input("password123")
    _input(app, "Confirm password").input("password123")
    _button(app, "Send WhatsApp code").click().run()
    assert not app.error, [e.value for e in app.error]
    demo = next(i.value for i in app.info if "Demo mode" in i.value)
    code = demo.split("**")[1]
    _input(app, "Verification code").input(code)
    _button(app, "Verify & create account").click().run()
    assert not app.exception
    assert any("Saeed Al Nuaimi" in s.value for s in app.sidebar.markdown)


def test_forgot_password_disabled_in_demo_mode(app):
    _nav(app).set_value("👤 Account").run()
    _button(app, "Forgot password?").click().run()
    assert any("Password reset is turned off in demo mode" in i.value for i in app.info)
    assert not any(t.label == "Account WhatsApp number" for t in app.text_input)


def test_password_reset_signs_out_other_sessions(app):
    from database import AlDhafraDB

    _sign_in(app, "amna.visitor@liwa.ae")
    assert any("Amna" in s.value for s in app.sidebar.markdown)
    db = AlDhafraDB()
    db.set_password(db.find_user_by_login("amna.visitor@liwa.ae")["id"], "changed-elsewhere")
    app.run()
    assert not app.exception
    assert not any("Amna" in s.value for s in app.sidebar.markdown)
    assert any(b.label == "Sign in / Create account" for b in app.sidebar.button)


def test_add_to_cart_and_checkout(app):
    _button(app, "Add to Cart").click().run()
    _nav(app).set_value("🛒 Cart").run()
    _button(app, "+").click().run()
    assert "🛒 Cart (2)" in _nav(app).options
    assert not any(b.label == "Proceed to checkout" for b in app.button)

    _sign_in(app, "amna.visitor@liwa.ae")
    _nav(app).set_value("🛒 Cart").run()
    _button(app, "Proceed to checkout").click().run()
    next(r for r in app.radio if r.label.startswith("How would")).set_value("pickup").run()
    _button(app, "Continue to payment").click().run()
    _button(app, "Review order").click().run()
    next(b for b in app.button if b.label.startswith("Pay ")).click().run()
    assert not app.exception
    assert any("Payment completed" in s.value and "ADH-" in s.value for s in app.success)
    assert _nav(app).value == "🛒 Cart"
    assert "🛒 Cart (0)" in _nav(app).options

    _nav(app).set_value("🛍️ Market").run()
    _button(app, "Add to Cart").click().run()
    _nav(app).set_value("🛒 Cart").run()
    assert not any("Payment completed" in s.value for s in app.success)
    assert any(b.label == "Proceed to checkout" for b in app.button)


def test_approved_visitor_photos_join_product_images(app):
    assert not any("Visitor snapshots" in m.value for m in app.markdown)
    assert not any("Browsing as a guest" in m.value for m in app.markdown)
    assert "Photo 2" in [t.label for t in app.tabs]
    _sign_in(app, DEMO_ACCOUNT_EMAILS[0])
    assert any("Signed in as" in m.value for m in app.markdown)
