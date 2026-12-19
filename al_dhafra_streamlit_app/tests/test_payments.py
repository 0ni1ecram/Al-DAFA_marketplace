import io
import json
import sqlite3
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import payments
from payments import (
    PaymentError,
    StripeCheckoutProvider,
    confirm_checkout,
    provider_from_config,
    start_checkout,
    sync_pending_payments,
)

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")
SESSION_ID = "cs_test_a1B2c3D4e5F6g7H8"


class FakeStripe:
    """Stands in for Stripe's API: records created sessions and serves them back."""

    def __init__(self):
        self.sessions = {}
        self.created = []

    def __call__(self, provider, method, path, data=None, idempotency_key=""):
        if method == "POST":
            form = dict(data)
            self.created.append((form, idempotency_key))
            n = sum(1 for k in form if k.endswith("[quantity]"))
            amount = sum(
                int(form[f"line_items[{i}][price_data][unit_amount]"]) * int(form[f"line_items[{i}][quantity]"])
                for i in range(n)
            )
            self.sessions[SESSION_ID] = {
                "id": SESSION_ID,
                "url": f"https://checkout.stripe.com/c/pay/{SESSION_ID}",
                "payment_status": "unpaid",
                "amount_total": amount,
                "currency": form["line_items[0][price_data][currency]"],
                "metadata": {"payment_id": form["metadata[payment_id]"]},
                "client_reference_id": form["client_reference_id"],
                "payment_intent": None,
            }
            return self.sessions[SESSION_ID]
        return self.sessions[path.rsplit("/", 1)[1]]

    def pay(self):
        self.sessions[SESSION_ID].update(payment_status="paid", payment_intent="pi_test_123")


@pytest.fixture
def fake_stripe(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(StripeCheckoutProvider, "_request", lambda self, *a, **kw: fake(self, *a, **kw))
    return fake


@pytest.fixture
def provider():
    return StripeCheckoutProvider("sk_test_dummy", "https://al-dhafra.streamlit.app")


def _cart(db):
    dates = next(p for p in db.list_products(status="active") if "Khalas" in p["name"])
    honey = next(p for p in db.list_products(status="active") if "Sidr" in p["name"])
    return [{"product_id": dates["id"], "qty": 2, "price": 0.01}, {"product_id": honey["id"], "qty": 1}]


def _visitor(db):
    return db.find_user_by_login("amna.visitor@liwa.ae")


def test_config_requires_backend_secret_key_and_https_for_live():
    assert provider_from_config({}) is None
    with pytest.raises(ValueError, match="publishable"):
        provider_from_config({"STRIPE_SECRET_KEY": "pk_live_x", "APP_BASE_URL": "https://a.app"})
    with pytest.raises(ValueError, match="APP_BASE_URL"):
        provider_from_config({"STRIPE_SECRET_KEY": "sk_test_x"})
    with pytest.raises(ValueError, match="https"):
        provider_from_config({"STRIPE_SECRET_KEY": "sk_live_x", "APP_BASE_URL": "http://a.app"})
    assert provider_from_config({"STRIPE_SECRET_KEY": "sk_live_x", "APP_BASE_URL": "https://a.app/"}).live
    assert provider_from_config({"STRIPE_SECRET_KEY": "sk_test_x", "APP_BASE_URL": "http://localhost:8501"})


def test_create_session_request_sends_key_only_in_auth_header(monkeypatch, provider):
    captured = {}

    def fake_urlopen(req, timeout):
        captured["req"] = req
        return io.BytesIO(json.dumps({"id": SESSION_ID, "url": "https://checkout.stripe.com/x"}).encode())

    monkeypatch.setattr(payments.urllib.request, "urlopen", fake_urlopen)
    provider.create_session("pay-1", "AED", [{"name": "Dates", "price": 85.5, "qty": 2}])
    req = captured["req"]
    body = dict(payments.urllib.parse.parse_qsl(req.data.decode()))
    assert req.full_url == "https://api.stripe.com/v1/checkout/sessions"
    assert req.get_header("Authorization") == "Bearer sk_test_dummy"
    assert req.get_header("Idempotency-key") == "checkout-pay-1"
    assert "sk_test_dummy" not in req.data.decode()
    assert body["line_items[0][price_data][unit_amount]"] == "8550"
    assert body["line_items[0][price_data][currency]"] == "aed"
    assert body["success_url"] == "https://al-dhafra.streamlit.app/?stripe_session={CHECKOUT_SESSION_ID}"


def test_retrieve_rejects_malformed_session_ids(provider, fake_stripe):
    for bad in ("", "pi_123", "cs_test_../../charges", "cs_test_abc?expand=x"):
        with pytest.raises(PaymentError):
            provider.retrieve_session(bad)


def test_hosted_checkout_completes_only_after_stripe_confirms(db, provider, fake_stripe):
    buyer = _visitor(db)
    started = start_checkout(db, provider, buyer["id"], _cart(db), {"method": "pickup", "pickup_point": "Liwa Date Souq"})
    form, idem = fake_stripe.created[0]
    assert idem == f"checkout-{started['payment_id']}"
    # Catalog prices are charged, not the tampered cart price.
    assert form["line_items[0][price_data][unit_amount]"] != "1"
    assert db.get_payment(started["payment_id"])["status"] == "pending"
    recon = db.get_reconciliation_summary()
    assert recon["balanced"] and started["payment_id"] not in {r["payment_id"] for r in recon["rows"]}

    assert confirm_checkout(db, provider, SESSION_ID) is None
    assert db.get_payment(started["payment_id"])["payouts"] == []

    fake_stripe.pay()
    order = confirm_checkout(db, provider, SESSION_ID)
    assert order["processor_txn_id"] == "pi_test_123"
    assert {po["status"] for po in order["payouts"]} == {"pending"}
    assert round(sum(po["amount"] for po in order["payouts"]) + order["platform_fee"], 2) == order["total_amount"]

    again = confirm_checkout(db, provider, SESSION_ID)
    assert len(again["payouts"]) == len(order["payouts"]) == 2
    assert db.get_reconciliation_summary()["balanced"]


def test_sub_fils_prices_charge_what_the_order_records(db, provider, fake_stripe):
    honey = next(p for p in db.list_products(status="active") if "Sidr" in p["name"])
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE products SET price = 5.125 WHERE id = ?", (honey["id"],))
    start_checkout(db, provider, _visitor(db)["id"], [{"product_id": honey["id"], "qty": 2}])
    fake_stripe.pay()
    order = confirm_checkout(db, provider, SESSION_ID)
    assert order["total_amount"] * 100 == fake_stripe.sessions[SESSION_ID]["amount_total"]


def test_sync_completes_paid_orders_whose_buyer_never_returned(db, provider, fake_stripe):
    started = start_checkout(db, provider, _visitor(db)["id"], _cart(db))
    assert sync_pending_payments(db, provider) == {"completed": 0, "pending": 1, "failed": 0}
    fake_stripe.pay()
    assert sync_pending_payments(db, provider) == {"completed": 1, "pending": 0, "failed": 0}
    assert db.get_payment(started["payment_id"])["status"] == "completed"
    assert sync_pending_payments(db, provider) == {"completed": 0, "pending": 0, "failed": 0}


def test_amount_mismatch_is_rejected(db, provider, fake_stripe):
    started = start_checkout(db, provider, _visitor(db)["id"], _cart(db))
    fake_stripe.pay()
    fake_stripe.sessions[SESSION_ID]["amount_total"] = 100
    with pytest.raises(PaymentError, match="amount"):
        confirm_checkout(db, provider, SESSION_ID)
    assert db.get_payment(started["payment_id"])["status"] == "pending"


def test_session_for_unknown_order_is_rejected(db, provider, fake_stripe):
    start_checkout(db, provider, _visitor(db)["id"], _cart(db))
    fake_stripe.pay()
    fake_stripe.sessions[SESSION_ID]["metadata"] = {"payment_id": "forged"}
    fake_stripe.sessions[SESSION_ID]["client_reference_id"] = None
    with pytest.raises(PaymentError):
        confirm_checkout(db, provider, SESSION_ID)


def test_no_card_columns_in_schema(db):
    with sqlite3.connect(db.db_path) as conn:
        cols = {
            c[1].lower()
            for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            for c in conn.execute(f"PRAGMA table_info({t})").fetchall()
        }
    assert not any(word in col for col in cols for word in ("card", "pan", "cvv", "cvc", "expiry"))


@pytest.fixture
def stripe_app(tmp_path, monkeypatch, fake_stripe):
    monkeypatch.setenv("AL_DHAFRA_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_dummy")
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:8501")
    st.cache_resource.clear()
    at = AppTest.from_file(APP_PATH, default_timeout=60)
    at.run()
    assert not at.exception
    yield at
    st.cache_resource.clear()


def _btn(at, label):
    return next(b for b in at.button if b.label == label and b.key != "tm_signin")


def test_app_hosted_checkout_flow(stripe_app, fake_stripe):
    at = stripe_app
    nav = lambda: next(r for r in at.radio if r.label == "Navigation")  # noqa: E731
    _btn(at, "Add to Cart").click().run()
    nav().set_value("👤 Account").run()
    at.segmented_control(key="auth_login_method").set_value("Email").run()
    next(t for t in at.text_input if t.label == "Email").input("amna.visitor@liwa.ae")
    next(t for t in at.text_input if t.label == "Password").input("liwafest2026")
    _btn(at, "Sign in").click().run()
    nav().set_value("🛒 Cart").run()
    _btn(at, "Proceed to checkout").click().run()
    next(r for r in at.radio if r.label.startswith("How would")).set_value("pickup").run()
    _btn(at, "Continue to payment").click().run()
    assert not any(r.label == "Payment method" for r in at.radio)
    assert not any("card number" in t.label.lower() for t in at.text_input)
    _btn(at, "Review order").click().run()
    next(b for b in at.button if b.label.startswith("Pay ")).click().run()
    assert not at.exception
    assert len(fake_stripe.created) == 1

    _btn(at, "I've paid — confirm my order").click().run()
    assert any("hasn't confirmed" in e.value for e in at.error)
    assert not any("Payment completed" in s.value for s in at.success)

    fake_stripe.pay()
    at.query_params["stripe_session"] = SESSION_ID
    at.run()
    assert not at.exception
    assert any("Payment completed" in s.value and "recorded for payout" in s.value for s in at.success)
    assert "🛒 Cart (0)" in nav().options
