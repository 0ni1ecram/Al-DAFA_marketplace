"""
Hosted card checkout through Stripe Checkout.

Card numbers and CVVs are only ever typed on Stripe's own HTTPS page: this app never receives or stores
them. The secret key is read server-side (environment / Streamlit secrets) and is never sent to the browser.
An order counts as paid only after the server re-reads the Checkout Session from Stripe and checks that it
is paid, for this order, for the exact amount and currency; the redirect back to the app alone proves nothing.
Without STRIPE_SECRET_KEY the app keeps its simulated checkout.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional

from database import AlDhafraDB

STRIPE_API = "https://api.stripe.com/v1"
STRIPE_PAYMENT_METHOD = "Card / Apple Pay / Google Pay (Stripe)"
_SESSION_ID_RE = re.compile(r"^cs_(test|live)_[A-Za-z0-9]{10,200}$")


class PaymentError(Exception):
    """User-facing payment error."""


def to_minor_units(amount: float) -> int:
    """AED has 2 decimals: 12.50 AED -> 1250 fils."""
    return int(round(amount * 100))


class StripeCheckoutProvider:
    name = "stripe"

    def __init__(self, secret_key: str, app_base_url: str, timeout: float = 15.0) -> None:
        self.secret_key = secret_key
        self.app_base_url = app_base_url.rstrip("/")
        self.timeout = timeout
        self.live = secret_key.startswith(("sk_live_", "rk_live_"))

    def _request(self, method: str, path: str, data: Optional[List[tuple]] = None, idempotency_key: str = "") -> dict:
        req = urllib.request.Request(
            f"{STRIPE_API}/{path}",
            data=urllib.parse.urlencode(data).encode() if data is not None else None,
            method=method,
        )
        req.add_header("Authorization", f"Bearer {self.secret_key}")
        if data is not None:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        if idempotency_key:
            req.add_header("Idempotency-Key", idempotency_key)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read().decode())["error"]["message"]
            except Exception:
                message = f"HTTP {exc.code}"
            raise PaymentError(f"Payment provider error: {message}") from exc
        except urllib.error.URLError as exc:
            raise PaymentError("The payment provider is unreachable. Try again shortly.") from exc

    def create_session(self, payment_id: str, currency: str, line_items: List[Dict[str, Any]]) -> Dict[str, str]:
        data: List[tuple] = [
            ("mode", "payment"),
            ("success_url", f"{self.app_base_url}/?stripe_session={{CHECKOUT_SESSION_ID}}"),
            ("cancel_url", f"{self.app_base_url}/?stripe_cancelled=1"),
            ("client_reference_id", payment_id),
            ("metadata[payment_id]", payment_id),
            ("payment_intent_data[metadata][payment_id]", payment_id),
        ]
        for i, item in enumerate(line_items):
            data += [
                (f"line_items[{i}][quantity]", str(int(item["qty"]))),
                (f"line_items[{i}][price_data][currency]", currency.lower()),
                (f"line_items[{i}][price_data][unit_amount]", str(to_minor_units(item["price"]))),
                (f"line_items[{i}][price_data][product_data][name]", item["name"]),
            ]
        session = self._request("POST", "checkout/sessions", data, idempotency_key=f"checkout-{payment_id}")
        return {"id": session["id"], "url": session["url"]}

    def retrieve_session(self, session_id: str) -> dict:
        if not _SESSION_ID_RE.match(session_id or ""):
            raise PaymentError("Unknown payment session.")
        return self._request("GET", f"checkout/sessions/{session_id}")


def provider_from_config(config: Mapping[str, str]) -> Optional[StripeCheckoutProvider]:
    """Stripe Checkout when STRIPE_SECRET_KEY is set, else None (simulated checkout). Misconfiguration raises."""
    key = config.get("STRIPE_SECRET_KEY")
    if not key:
        return None
    if key.startswith("pk_"):
        raise ValueError("STRIPE_SECRET_KEY holds a publishable key (pk_…); use the secret key (sk_…).")
    if not key.startswith(("sk_", "rk_")):
        raise ValueError("STRIPE_SECRET_KEY must be a Stripe secret key (sk_test_… or sk_live_…).")
    base = (config.get("APP_BASE_URL") or "").strip()
    if not base.startswith(("https://", "http://")):
        raise ValueError("APP_BASE_URL must be set to the app's public address, e.g. https://your-app.streamlit.app.")
    provider = StripeCheckoutProvider(key, base)
    if provider.live and not base.startswith("https://"):
        raise ValueError("Live Stripe keys require APP_BASE_URL to use https://.")
    return provider


def start_checkout(
    db: AlDhafraDB,
    provider: StripeCheckoutProvider,
    buyer_id: str,
    cart_items: List[Dict[str, Any]],
    delivery: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create the pending order (priced from the DB) and its Stripe Checkout Session."""
    pending = db.create_pending_payment(buyer_id, cart_items, STRIPE_PAYMENT_METHOD, delivery=delivery)
    session = provider.create_session(pending["payment_id"], pending["currency"], pending["line_items"])
    db.set_processor_ref(pending["payment_id"], session["id"])
    return {**pending, "session_id": session["id"], "checkout_url": session["url"]}


def confirm_checkout(db: AlDhafraDB, provider: StripeCheckoutProvider, session_id: str) -> Optional[Dict[str, Any]]:
    """
    Re-read the session from Stripe and complete the order if it is paid for the exact amount.
    Returns the completed order, or None while the session is still unpaid. Safe to call repeatedly.
    """
    session = provider.retrieve_session(session_id)
    payment_id = (session.get("metadata") or {}).get("payment_id") or session.get("client_reference_id")
    pay = db.get_payment(payment_id) if payment_id else None
    if not pay:
        raise PaymentError("This payment doesn't match any order.")
    if session.get("payment_status") != "paid":
        return None
    if session.get("amount_total") != to_minor_units(pay["total_amount"]) or (session.get("currency") or "").lower() != pay[
        "currency"
    ].lower():
        raise PaymentError("The amount paid doesn't match the order. Contact support with your order number.")
    return db.complete_payment(payment_id, session.get("payment_intent") or session["id"])


def sync_pending_payments(db: AlDhafraDB, provider: StripeCheckoutProvider) -> Dict[str, int]:
    """Ask Stripe about every pending hosted checkout and complete the paid ones (for buyers who never came back)."""
    counts = {"completed": 0, "pending": 0, "failed": 0}
    for pay in db.list_pending_hosted_payments():
        try:
            order = confirm_checkout(db, provider, pay["processor_txn_id"])
        except (PaymentError, ValueError):
            counts["failed"] += 1
        else:
            counts["completed" if order else "pending"] += 1
    return counts
