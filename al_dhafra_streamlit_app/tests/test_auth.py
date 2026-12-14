import secrets

import pytest

from database import normalize_phone, verify_password
from otp import OTP_MAX_ATTEMPTS, OTPError, OTPService
from seed_data import DEMO_PASSWORD


class RecordingProvider:
    """Stands in for real WhatsApp delivery: keeps the last code instead of showing it."""

    name = "test"

    def __init__(self):
        self.last_code = None

    def send(self, phone):
        self.last_code = f"{secrets.randbelow(10**6):06d}"
        return None, self.last_code


def _reset_service(db):
    provider = RecordingProvider()
    return OTPService(db, provider), provider


def _verified_challenge(db, phone="+971551234567"):
    otp = OTPService(db)
    started = otp.start(phone)
    assert otp.verify(started.challenge_id, started.demo_code)
    return started


def test_demo_accounts_sign_in_with_email_or_phone(db):
    assert db.authenticate("amna.visitor@liwa.ae", DEMO_PASSWORD)["role"] == "visitor"
    assert db.authenticate("0501112233", DEMO_PASSWORD)["email"] == "amna.visitor@liwa.ae"
    assert db.authenticate("ops@aldhafra-marketplace.ae", DEMO_PASSWORD)["role"] == "admin"
    assert db.authenticate("amna.visitor@liwa.ae", "wrong-password") is None


def test_passwords_are_hashed(db):
    user = db.find_user_by_login("amna.visitor@liwa.ae")
    assert DEMO_PASSWORD not in user["password_hash"]
    assert verify_password(DEMO_PASSWORD, user["password_hash"])


def test_phone_normalisation():
    assert normalize_phone("050 123 4567") == "+971501234567"
    assert normalize_phone("00971501234567") == "+971501234567"
    with pytest.raises(ValueError):
        normalize_phone("12345")


def test_signup_requires_verified_otp(db):
    otp = OTPService(db)
    started = otp.start("+971551234567")
    with pytest.raises(PermissionError):
        db.sign_up(started.challenge_id, "new@liwa.ae", "visitor", "New Visitor", "password123")
    otp.verify(started.challenge_id, started.demo_code)
    user = db.sign_up(started.challenge_id, "new@liwa.ae", "visitor", "New Visitor", "password123")
    assert user["phone"] == "+971551234567" and user["phone_verified_at"]
    assert db.authenticate("new@liwa.ae", "password123")["id"] == user["id"]


def test_verified_otp_cannot_be_reused(db):
    started = _verified_challenge(db)
    db.sign_up(started.challenge_id, "one@liwa.ae", "visitor", "One", "password123")
    with pytest.raises(PermissionError):
        db.sign_up(started.challenge_id, "two@liwa.ae", "visitor", "Two", "password123")


def test_admin_cannot_self_register(db):
    started = _verified_challenge(db)
    with pytest.raises(PermissionError):
        db.sign_up(started.challenge_id, "boss@liwa.ae", "admin", "Boss", "password123")


def test_vendor_signup_is_pending_kyc(db):
    started = _verified_challenge(db)
    user = db.sign_up(
        started.challenge_id, "dates@liwa.ae", "vendor", "Saeed", "password123", business_name="Liwa Oasis Dates"
    )
    assert db.get_vendor_by_user(user["id"])["status"] == "pending"


def test_duplicate_phone_and_email_rejected(db):
    with pytest.raises(OTPError):
        OTPService(db).start("+971501112233")
    started = _verified_challenge(db)
    with pytest.raises(ValueError):
        db.sign_up(started.challenge_id, "amna.visitor@liwa.ae", "visitor", "Dup", "password123")


def test_otp_attempt_limit_and_cooldown(db):
    otp = OTPService(db)
    started = otp.start("+971551234567")
    wrong = "000000" if started.demo_code != "000000" else "111111"
    for _ in range(OTP_MAX_ATTEMPTS):
        with pytest.raises(OTPError, match="Incorrect"):
            otp.verify(started.challenge_id, wrong)
    with pytest.raises(OTPError, match="Too many"):
        otp.verify(started.challenge_id, started.demo_code)
    with pytest.raises(OTPError, match="wait"):
        otp.start("+971551234567")


def test_otp_expires(db):
    otp = OTPService(db)
    started = otp.start("+971551234567")
    with db.connect() as conn:
        conn.execute(
            "UPDATE otp_challenges SET expires_at = '2000-01-01T00:00:00Z' WHERE id = ?", (started.challenge_id,)
        )
    with pytest.raises(OTPError, match="expired"):
        otp.verify(started.challenge_id, started.demo_code)


def test_search_filters_products(db):
    names = lambda q: {p["name"] for p in db.list_products(search=q, active_vendors_only=True)}  # noqa: E731
    assert any("Honey" in n for n in names("honey"))
    assert all("Honey" not in n for n in names("dates"))
    assert names("Bani Yas") and names("Bani Yas") == names("sadu")
    assert names("zzz-nothing") == set()
    assert names("100%") == set()


def test_delivery_details_saved_with_order(db):
    buyer = db.find_user_by_login("amna.visitor@liwa.ae")
    product = db.list_products(active_vendors_only=True)[0]
    delivery = {"name": "Amna", "phone": "+971501112233", "method": "pickup", "pickup_point": "Liwa Date Souq"}
    db.process_split_payment(
        buyer["id"], [{"product_id": product["id"], "qty": 2}], "Apple Pay (UAE)", delivery=delivery
    )
    order = db.list_buyer_payments(buyer["id"])[0]
    assert order["delivery"] == delivery
    assert order["order_number"].startswith("ADH-")


def test_sign_in_locks_after_repeated_failures(db):
    from database import MAX_FAILED_SIGN_INS

    for _ in range(MAX_FAILED_SIGN_INS):
        assert db.authenticate("amna.visitor@liwa.ae", "wrong-password") is None
    with pytest.raises(PermissionError):
        db.authenticate("amna.visitor@liwa.ae", DEMO_PASSWORD)
    assert db.authenticate("apiary@liwahoney.ae", DEMO_PASSWORD)


def test_password_reset_via_whatsapp_otp(db):
    legacy = db.register_user(
        email="legacy@liwa.ae", phone="050 777 8899", role="visitor", display_name="Legacy Visitor"
    )
    assert not legacy.get("password_hash")
    otp, provider = _reset_service(db)
    started = otp.start("0507778899", purpose="password_reset")
    assert started.demo_code is None
    with pytest.raises(PermissionError):
        db.reset_password(started.challenge_id, "newpass123")
    otp.verify(started.challenge_id, provider.last_code)
    user = db.reset_password(started.challenge_id, "newpass123")
    assert user["id"] == legacy["id"] and user["phone"] == "+971507778899" and user["phone_verified_at"]
    assert db.authenticate("legacy@liwa.ae", "newpass123")
    assert db.authenticate("0507778899", "newpass123")
    with pytest.raises(PermissionError):
        db.reset_password(started.challenge_id, "another123")


def test_password_reset_disabled_with_demo_codes(db):
    with pytest.raises(OTPError):
        OTPService(db).start("0501112233", purpose="password_reset")


def test_password_reset_rejects_unknown_or_shared_numbers(db):
    otp, _ = _reset_service(db)
    with pytest.raises(OTPError):
        otp.start("+971559998877", purpose="password_reset")
    for i in range(2):
        db.register_user(email=f"dup{i}@liwa.ae", phone="+971500000000", role="visitor", display_name="Dup")
    with pytest.raises(OTPError):
        otp.start("+971500000000", purpose="password_reset")


def test_password_reset_clears_sign_in_lockout(db):
    from database import MAX_FAILED_SIGN_INS

    for _ in range(MAX_FAILED_SIGN_INS):
        db.authenticate("amna.visitor@liwa.ae", "wrong-password")
    otp, provider = _reset_service(db)
    started = otp.start("0501112233", purpose="password_reset")
    otp.verify(started.challenge_id, provider.last_code)
    db.reset_password(started.challenge_id, "freshpass123")
    assert db.authenticate("amna.visitor@liwa.ae", "freshpass123")


def test_provider_from_config_prefers_api_key():
    from otp import DemoProvider, TwilioVerifyProvider, provider_from_config

    assert isinstance(provider_from_config({}), DemoProvider)
    assert isinstance(provider_from_config({"TWILIO_API_KEY": "SKx", "TWILIO_API_SECRET": "s"}), DemoProvider)
    p = provider_from_config(
        {"TWILIO_API_KEY": "SKx", "TWILIO_API_SECRET": "s", "TWILIO_VERIFY_SERVICE_SID": "VAx",
         "TWILIO_ACCOUNT_SID": "ACx", "TWILIO_AUTH_TOKEN": "t"}
    )
    assert isinstance(p, TwilioVerifyProvider) and p.username == "SKx"
    p = provider_from_config({"TWILIO_ACCOUNT_SID": "ACx", "TWILIO_AUTH_TOKEN": "t", "TWILIO_VERIFY_SERVICE_SID": "VAx"})
    assert isinstance(p, TwilioVerifyProvider) and p.username == "ACx"
