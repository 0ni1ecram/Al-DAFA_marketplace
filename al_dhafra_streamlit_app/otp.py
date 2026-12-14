"""
WhatsApp one-time-passcode verification for sign-up.

Providers:
- `TwilioVerifyProvider`: sends a real WhatsApp code through Twilio Verify (channel=whatsapp).
  Enabled when TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_VERIFY_SERVICE_SID are configured.
- `DemoProvider`: generates the code locally and returns it so the UI can display it. Used when
  Twilio is not configured, so the sign-up flow still works in demos and tests.

Challenge state (expiry, attempts, resend cooldown, consumption) is stored in `otp_challenges`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Optional

from database import AlDhafraDB, normalize_phone

OTP_TTL_SECONDS = 600
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 30
OTP_MAX_SENDS_PER_HOUR = 5
OTP_LENGTH = 6


class OTPError(Exception):
    """User-facing verification error."""


@dataclass
class OTPStart:
    challenge_id: str
    phone: str
    provider: str
    demo_code: Optional[str] = None


def _hash_code(challenge_salt: str, code: str) -> str:
    return hashlib.sha256(f"{challenge_salt}:{code}".encode()).hexdigest()


class DemoProvider:
    name = "demo"

    def send(self, phone: str) -> tuple[Optional[str], str]:
        code = f"{secrets.randbelow(10**OTP_LENGTH):0{OTP_LENGTH}d}"
        return None, code

    def check(self, phone: str, code: str, provider_ref: Optional[str]) -> bool:  # pragma: no cover
        raise NotImplementedError("Demo codes are checked locally against code_hash.")


class TwilioVerifyProvider:
    name = "twilio_verify"
    base_url = "https://verify.twilio.com/v2/Services"

    def __init__(self, username: str, password: str, service_sid: str, timeout: float = 10.0) -> None:
        # Basic auth: an API key SID + secret, or an Account SID + Auth Token.
        self.username = username
        self.password = password
        self.service_sid = service_sid
        self.timeout = timeout

    def _post(self, path: str, data: Mapping[str, str]) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}/{self.service_sid}/{path}",
            data=urllib.parse.urlencode(data).encode(),
            method="POST",
        )
        token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and path == "VerificationCheck":
                # Twilio returns 404 once a verification expired, was approved, or hit max attempts.
                return {"status": "expired"}
            raise OTPError(f"WhatsApp verification service error ({exc.code}).") from exc
        except urllib.error.URLError as exc:
            raise OTPError("WhatsApp verification service is unreachable. Try again shortly.") from exc

    def send(self, phone: str) -> tuple[Optional[str], Optional[str]]:
        result = self._post("Verifications", {"To": phone, "Channel": "whatsapp"})
        return result.get("sid"), None

    def check(self, phone: str, code: str, provider_ref: Optional[str]) -> bool:
        result = self._post("VerificationCheck", {"To": phone, "Code": code})
        return result.get("status") == "approved"


def provider_from_config(config: Mapping[str, str]):
    """Twilio Verify when a service SID and credentials are set (API key preferred), else on-screen demo codes."""
    service = config.get("TWILIO_VERIFY_SERVICE_SID")
    credential_pairs = [
        (config.get("TWILIO_API_KEY"), config.get("TWILIO_API_SECRET")),
        (config.get("TWILIO_ACCOUNT_SID"), config.get("TWILIO_AUTH_TOKEN")),
    ]
    for username, password in credential_pairs:
        if service and username and password:
            return TwilioVerifyProvider(username, password, service)
    return DemoProvider()


def _parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class OTPService:
    def __init__(self, db: AlDhafraDB, provider=None) -> None:
        self.db = db
        self.provider = provider or DemoProvider()

    @property
    def is_demo(self) -> bool:
        return isinstance(self.provider, DemoProvider)

    def start(self, phone: str, purpose: str = "signup") -> OTPStart:
        phone = normalize_phone(phone)
        if purpose == "signup" and self.db.find_user_by_login(phone):
            raise OTPError("An account with this WhatsApp number already exists. Sign in instead.")
        if purpose == "password_reset" and self.is_demo:
            raise OTPError("Password reset needs real WhatsApp delivery. Ask the platform admin to connect Twilio.")
        if purpose == "password_reset" and len(self.db.find_users_by_phone(phone)) != 1:
            raise OTPError("No single account uses this WhatsApp number. Check the number or create an account.")

        sent_last_hour, latest = self.db.count_recent_otp_challenges(phone, 3600)
        if latest:
            wait = OTP_RESEND_COOLDOWN_SECONDS - (datetime.now(timezone.utc) - _parse_ts(latest)).total_seconds()
            if wait > 0:
                raise OTPError(f"Please wait {int(wait) + 1}s before requesting another code.")
        if sent_last_hour >= OTP_MAX_SENDS_PER_HOUR:
            raise OTPError("Too many codes requested for this number. Try again in an hour.")

        provider_ref, code = self.provider.send(phone)
        salt = secrets.token_hex(8)
        challenge = self.db.create_otp_challenge(
            phone=phone,
            purpose=purpose,
            provider=self.provider.name,
            ttl_seconds=OTP_TTL_SECONDS,
            code_hash=f"{salt}${_hash_code(salt, code)}" if code else None,
            provider_ref=provider_ref,
        )
        return OTPStart(challenge["id"], phone, self.provider.name, demo_code=code if self.is_demo else None)

    def verify(self, challenge_id: str, code: str) -> bool:
        challenge = self.db.get_otp_challenge(challenge_id)
        if not challenge:
            raise OTPError("Verification not found. Request a new code.")
        if challenge["verified_at"]:
            return True
        if _parse_ts(challenge["expires_at"]) < datetime.now(timezone.utc):
            raise OTPError("This code has expired. Request a new one.")
        if challenge["attempts"] >= OTP_MAX_ATTEMPTS:
            raise OTPError("Too many incorrect attempts. Request a new code.")

        code = (code or "").strip()
        if not (code.isdigit() and len(code) == OTP_LENGTH):
            raise OTPError(f"Enter the {OTP_LENGTH}-digit code sent to your WhatsApp.")

        if challenge["code_hash"]:
            salt, expected = challenge["code_hash"].split("$")
            ok = hmac.compare_digest(_hash_code(salt, code), expected)
        else:
            ok = self.provider.check(challenge["phone"], code, challenge["provider_ref"])
        self.db.record_otp_attempt(challenge_id, ok)
        if not ok:
            left = OTP_MAX_ATTEMPTS - challenge["attempts"] - 1
            raise OTPError(f"Incorrect code. {left} attempt{'s' if left != 1 else ''} left.")
        return True
