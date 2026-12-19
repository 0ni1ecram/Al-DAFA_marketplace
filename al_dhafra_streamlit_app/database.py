"""
Al Dhafra Relational Database Layer (8 Core Tables with Strict Foreign Keys)

Tables implemented directly from the Al Dhafra Platform architecture:
1. users           (id, email, phone, role, auth_provider_id, display_name, created_at)
2. vendors         (id, user_id, business_name, trade_license_url, payout_account_id, status, auto_approve_threshold)
3. products        (id, vendor_id, name, category, price, description, official_image_b64, embedding_vector, status)
4. photos          (id, uploader_id, matched_product_id, matched_vendor_id, match_confidence, candidate_matches_json,
                    storage_b64, embedding_vector, festival_location, quality_score, status, created_at)
5. authorizations  (id, photo_id [ON DELETE CASCADE], user_id, consent_text, authorized_at, withdrawn_at, status)
6. payments        (id, buyer_id, total_amount, platform_fee, currency, payment_method, status, processor_txn_id,
                    line_items_json, created_at)
7. payouts         (id, vendor_id, payment_id, amount, status, processor_transfer_id, created_at)
8. audit_events    (id, user_id [ON DELETE SET NULL], event_type, entity_type, entity_id, timestamp, metadata)

Supporting table for sign-up verification:
   otp_challenges  (id, phone, purpose, channel, provider, code_hash, provider_ref, attempts, created_at,
                    expires_at, verified_at, consumed_at)

Defaults to zero-config local SQLite with `PRAGMA foreign_keys = ON` for instant
Streamlit Community Cloud deployment, and includes PostgreSQL DDL export for Supabase/RDS.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Generator, List, Optional, Tuple

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "al_dhafra_platform.db")
PLATFORM_FEE_RATE = 0.05  # 5% marketplace fee split at checkout

OFFICIAL_CONSENT_STATEMENT = (
    "I authorize this photo to be displayed on the Al Dhafra Marketplace platform and used "
    "by relevant vendors for product page display. I confirm I have consent from all persons "
    "appearing in this photo. I understand I can withdraw this authorization at any time."
)


SELF_SERVICE_ROLES = ("visitor", "vendor")
MIN_PASSWORD_LENGTH = 8
MAX_FAILED_SIGN_INS = 5
SIGN_IN_LOCKOUT_MINUTES = 15
PASSWORD_HASH_ITERATIONS = 200_000
_PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utc_now_iso(delta: Optional[timedelta] = None) -> str:
    return (datetime.now(timezone.utc) + (delta or timedelta())).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_phone(phone: str) -> str:
    """Normalise to E.164 (`+9715XXXXXXXX`); local UAE `05XXXXXXXX` numbers get the +971 prefix."""
    digits = re.sub(r"[\s\-().]", "", phone or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    elif digits.startswith("05") and len(digits) == 10:
        digits = "+971" + digits[1:]
    if not _PHONE_RE.match(digits):
        raise ValueError("Enter a valid WhatsApp number in international format, e.g. +971501234567.")
    return digits


def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise ValueError("Enter a valid email address.")
    return email


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PASSWORD_HASH_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_HASH_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        algo, iterations, salt, expected = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)


def new_uuid() -> str:
    return str(uuid.uuid4())


def order_number(payment_id: str) -> str:
    return "ADH-" + payment_id.replace("-", "")[:8].upper()


class AlDhafraDB:
    """Relational ACID database manager for the Al Dhafra Platform."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or os.getenv("AL_DHAFRA_DB_PATH") or DEFAULT_DB_PATH
        self.init_schema()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    phone TEXT,
                    role TEXT NOT NULL CHECK (role IN ('visitor', 'vendor', 'admin')),
                    auth_provider_id TEXT,
                    display_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vendors (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL UNIQUE,
                    business_name TEXT NOT NULL,
                    trade_license_url TEXT,
                    payout_account_id TEXT,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'suspended')),
                    auto_approve_threshold REAL DEFAULT 0.92,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS products (
                    id TEXT PRIMARY KEY,
                    vendor_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'Dates',
                    price REAL NOT NULL CHECK (price >= 0),
                    description TEXT,
                    official_image_b64 TEXT,
                    embedding_vector TEXT,
                    status TEXT NOT NULL CHECK (status IN ('active', 'draft', 'archived')),
                    FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS photos (
                    id TEXT PRIMARY KEY,
                    uploader_id TEXT NOT NULL,
                    matched_product_id TEXT,
                    matched_vendor_id TEXT,
                    match_confidence REAL DEFAULT 0.0,
                    candidate_matches_json TEXT,
                    storage_b64 TEXT NOT NULL,
                    embedding_vector TEXT,
                    festival_location TEXT DEFAULT 'Liwa Festival Village',
                    quality_score REAL DEFAULT 85.0,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn')),
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (uploader_id) REFERENCES users(id) ON DELETE RESTRICT,
                    FOREIGN KEY (matched_product_id) REFERENCES products(id) ON DELETE SET NULL,
                    FOREIGN KEY (matched_vendor_id) REFERENCES vendors(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS authorizations (
                    id TEXT PRIMARY KEY,
                    photo_id TEXT NOT NULL UNIQUE,
                    user_id TEXT NOT NULL,
                    consent_text TEXT NOT NULL,
                    authorized_at TEXT NOT NULL,
                    withdrawn_at TEXT,
                    status TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
                    FOREIGN KEY (photo_id) REFERENCES photos(id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS payments (
                    id TEXT PRIMARY KEY,
                    buyer_id TEXT NOT NULL,
                    total_amount REAL NOT NULL CHECK (total_amount >= 0),
                    platform_fee REAL NOT NULL DEFAULT 0.0,
                    currency TEXT NOT NULL DEFAULT 'AED',
                    payment_method TEXT NOT NULL DEFAULT 'Apple Pay',
                    status TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'failed')),
                    processor_txn_id TEXT,
                    line_items_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (buyer_id) REFERENCES users(id) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS payouts (
                    id TEXT PRIMARY KEY,
                    vendor_id TEXT NOT NULL,
                    payment_id TEXT NOT NULL,
                    amount REAL NOT NULL CHECK (amount >= 0),
                    status TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'failed')),
                    processor_transfer_id TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE RESTRICT,
                    FOREIGN KEY (payment_id) REFERENCES payments(id) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT,
                    event_type TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    metadata TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS otp_challenges (
                    id TEXT PRIMARY KEY,
                    phone TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'whatsapp',
                    provider TEXT NOT NULL,
                    code_hash TEXT,
                    provider_ref TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    verified_at TEXT,
                    consumed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_otp_phone ON otp_challenges(phone, created_at);
                """
            )
            self._add_missing_columns(
                conn,
                {
                    "users": {"password_hash": "TEXT", "phone_verified_at": "TEXT"},
                    "payments": {"delivery_json": "TEXT"},
                },
            )

    @staticmethod
    def _add_missing_columns(conn: sqlite3.Connection, columns: Dict[str, Dict[str, str]]) -> None:
        """Additive, backward-compatible migration for databases created before these columns existed."""
        for table, cols in columns.items():
            existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for name, sql_type in cols.items():
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")

    # ------------------------------------------------------------------
    # Append-only Audit Trail
    # ------------------------------------------------------------------
    def _log_event(
        self,
        conn: sqlite3.Connection,
        user_id: Optional[str],
        event_type: str,
        entity_type: str,
        entity_id: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO audit_events (user_id, event_type, entity_type, entity_id, timestamp, metadata)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                event_type,
                entity_type,
                entity_id,
                utc_now_iso(),
                json.dumps(metadata or {}),
            ),
        )

    def get_audit_events(
        self,
        entity_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if entity_type and entity_type != "all":
                rows = conn.execute(
                    """
                    SELECT a.*, u.display_name, u.role
                    FROM audit_events a
                    LEFT JOIN users u ON a.user_id = u.id
                    WHERE a.entity_type = ?
                    ORDER BY a.id DESC
                    LIMIT ?
                    """,
                    (entity_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT a.*, u.display_name, u.role
                    FROM audit_events a
                    LEFT JOIN users u ON a.user_id = u.id
                    ORDER BY a.id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["metadata"] = json.loads(d["metadata"] or "{}")
            result.append(d)
        return result

    # ------------------------------------------------------------------
    # Users & Authentication (Clerk/Supabase + WhatsApp OTP Model)
    # ------------------------------------------------------------------
    def list_users(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY role, display_name").fetchall()
        return [dict(r) for r in rows]

    def get_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def register_user(
        self,
        email: str,
        phone: str,
        role: str,
        display_name: str,
        business_name: Optional[str] = None,
        trade_license_url: Optional[str] = None,
        password: Optional[str] = None,
        phone_verified: bool = False,
    ) -> Dict[str, Any]:
        uid = new_uuid()
        auth_pid = f"auth_{'wa' if role == 'visitor' else 'email'}_{uid[:8]}"
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO users (
                    id, email, phone, role, auth_provider_id, display_name, created_at,
                    password_hash, phone_verified_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    email.strip().lower(),
                    phone.strip(),
                    role,
                    auth_pid,
                    display_name.strip(),
                    now,
                    hash_password(password) if password else None,
                    now if phone_verified else None,
                ),
            )
            self._log_event(
                conn,
                uid,
                "user_registered",
                "user",
                uid,
                {"role": role, "auth_method": "whatsapp_otp" if role == "visitor" else "email_kyc"},
            )
            if role == "vendor" and business_name:
                vid = new_uuid()
                conn.execute(
                    """
                    INSERT INTO vendors (id, user_id, business_name, trade_license_url, payout_account_id, status)
                    VALUES (?, ?, ?, ?, ?, 'pending')
                    """,
                    (
                        vid,
                        uid,
                        business_name.strip(),
                        trade_license_url or "uae-ded-license-pending.pdf",
                        f"acct_ae_{vid[:10]}",
                    ),
                )
                self._log_event(
                    conn,
                    uid,
                    "vendor_onboarded_pending_kyc",
                    "vendor",
                    vid,
                    {"business_name": business_name.strip()},
                )
        return self.get_user(uid)  # type: ignore

    def find_user_by_login(self, identifier: str) -> Optional[Dict[str, Any]]:
        identifier = (identifier or "").strip()
        with self.connect() as conn:
            if "@" in identifier:
                row = conn.execute("SELECT * FROM users WHERE email = ?", (identifier.lower(),)).fetchone()
            else:
                try:
                    phone = normalize_phone(identifier)
                except ValueError:
                    return None
                row = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        return dict(row) if row else None

    def authenticate(self, identifier: str, password: str) -> Optional[Dict[str, Any]]:
        """Return the user for a valid email/phone + password pair, else None. Every attempt is audited.

        Raises PermissionError while the account is locked after repeated failures."""
        user = self.find_user_by_login(identifier)
        if user:
            with self.connect() as conn:
                recent_failures = conn.execute(
                    """
                    SELECT COUNT(*) FROM audit_events
                    WHERE event_type = 'sign_in_failed' AND entity_id = ? AND timestamp >= ?
                      AND timestamp > COALESCE(
                          (SELECT MAX(timestamp) FROM audit_events
                           WHERE event_type IN ('user_signed_in', 'password_reset') AND entity_id = ?), '')
                    """,
                    (user["id"], utc_now_iso(timedelta(minutes=-SIGN_IN_LOCKOUT_MINUTES)), user["id"]),
                ).fetchone()[0]
            if recent_failures >= MAX_FAILED_SIGN_INS:
                raise PermissionError(
                    f"Too many failed sign-in attempts. Try again in {SIGN_IN_LOCKOUT_MINUTES} minutes."
                )
        ok = bool(user) and verify_password(password, user.get("password_hash"))
        with self.connect() as conn:
            self._log_event(
                conn,
                user["id"] if user else None,
                "user_signed_in" if ok else "sign_in_failed",
                "user",
                user["id"] if user else "unknown",
                {"method": "password"},
            )
        return user if ok else None

    def set_password(self, user_id: str, password: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))

    def find_users_by_phone(self, phone: str) -> List[Dict[str, Any]]:
        """Users whose stored number normalises to `phone` (older rows may hold unnormalised numbers)."""
        phone = normalize_phone(phone)
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users WHERE phone IS NOT NULL").fetchall()
        matches = []
        for row in rows:
            try:
                if normalize_phone(row["phone"]) == phone:
                    matches.append(dict(row))
            except ValueError:
                continue
        return matches

    def reset_password(self, challenge_id: str, password: str) -> Dict[str, Any]:
        """Set a new password for the account that owns a WhatsApp number verified by OTP."""
        if len(password or "") < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        challenge = self.get_otp_challenge(challenge_id)
        if not challenge or challenge["purpose"] != "password_reset" or not challenge["verified_at"]:
            raise PermissionError("Verify your WhatsApp number before setting a password.")
        if challenge["consumed_at"]:
            raise PermissionError("This verification was already used. Request a new code.")
        users = self.find_users_by_phone(challenge["phone"])
        if len(users) != 1:
            raise ValueError("This WhatsApp number isn't linked to exactly one account. Contact support.")
        user = users[0]
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE otp_challenges SET consumed_at = ? WHERE id = ? AND consumed_at IS NULL",
                (now, challenge_id),
            )
            if cur.rowcount != 1:
                raise PermissionError("This verification was already used. Request a new code.")
            conn.execute(
                """
                UPDATE users SET password_hash = ?, phone = ?, phone_verified_at = COALESCE(phone_verified_at, ?)
                WHERE id = ?
                """,
                (hash_password(password), challenge["phone"], now, user["id"]),
            )
            self._log_event(conn, user["id"], "password_reset", "user", user["id"], {"method": "whatsapp_otp"})
        return self.get_user(user["id"])  # type: ignore

    def sign_up(
        self,
        challenge_id: str,
        email: str,
        role: str,
        display_name: str,
        password: str,
        business_name: Optional[str] = None,
        trade_license_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Self-service registration, allowed only after the phone passed a WhatsApp OTP challenge."""
        if role not in SELF_SERVICE_ROLES:
            raise PermissionError("Only visitor and vendor accounts can be created by sign-up.")
        if not display_name or not display_name.strip():
            raise ValueError("Full name is required.")
        if len(password or "") < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        if role == "vendor" and not (business_name or "").strip():
            raise ValueError("Business name is required for vendor accounts.")
        email = normalize_email(email)

        challenge = self.get_otp_challenge(challenge_id)
        if not challenge or challenge["purpose"] != "signup" or not challenge["verified_at"]:
            raise PermissionError("Verify your WhatsApp number before creating the account.")
        if challenge["consumed_at"]:
            raise PermissionError("This verification was already used. Request a new code.")
        phone = challenge["phone"]
        if self.find_user_by_login(email):
            raise ValueError("An account with this email already exists. Sign in instead.")
        if self.find_user_by_login(phone):
            raise ValueError("An account with this WhatsApp number already exists. Sign in instead.")

        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE otp_challenges SET consumed_at = ? WHERE id = ? AND consumed_at IS NULL",
                (utc_now_iso(), challenge_id),
            )
            if cur.rowcount != 1:
                raise PermissionError("This verification was already used. Request a new code.")
        return self.register_user(
            email=email,
            phone=phone,
            role=role,
            display_name=display_name,
            business_name=business_name if role == "vendor" else None,
            trade_license_url=trade_license_url if role == "vendor" else None,
            password=password,
            phone_verified=True,
        )

    # ------------------------------------------------------------------
    # WhatsApp OTP challenges (see otp.py for delivery providers)
    # ------------------------------------------------------------------
    def create_otp_challenge(
        self,
        phone: str,
        purpose: str,
        provider: str,
        ttl_seconds: int,
        code_hash: Optional[str] = None,
        provider_ref: Optional[str] = None,
    ) -> Dict[str, Any]:
        cid = new_uuid()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO otp_challenges (
                    id, phone, purpose, provider, code_hash, provider_ref, created_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    phone,
                    purpose,
                    provider,
                    code_hash,
                    provider_ref,
                    utc_now_iso(),
                    utc_now_iso(timedelta(seconds=ttl_seconds)),
                ),
            )
            self._log_event(conn, None, "otp_sent", "otp", cid, {"channel": "whatsapp", "provider": provider})
        return self.get_otp_challenge(cid)  # type: ignore

    def get_otp_challenge(self, challenge_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM otp_challenges WHERE id = ?", (challenge_id,)).fetchone()
        return dict(row) if row else None

    def count_recent_otp_challenges(self, phone: str, since_seconds: int) -> Tuple[int, Optional[str]]:
        """Return (number of challenges for `phone` in the window, created_at of the latest one)."""
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS n, MAX(created_at) AS latest
                FROM otp_challenges WHERE phone = ? AND created_at >= ?
                """,
                (phone, utc_now_iso(timedelta(seconds=-since_seconds))),
            ).fetchone()
        return int(row["n"]), row["latest"]

    def record_otp_attempt(self, challenge_id: str, verified: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE otp_challenges
                SET attempts = attempts + 1, verified_at = CASE WHEN ? THEN ? ELSE verified_at END
                WHERE id = ?
                """,
                (1 if verified else 0, utc_now_iso(), challenge_id),
            )
            self._log_event(conn, None, "otp_verified" if verified else "otp_failed", "otp", challenge_id, {})

    # ------------------------------------------------------------------
    # Vendors & Products
    # ------------------------------------------------------------------
    def get_vendor_by_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM vendors WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def list_vendors(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT v.*, u.email, u.phone, u.display_name
                    FROM vendors v JOIN users u ON v.user_id = u.id
                    WHERE v.status = ?
                    ORDER BY v.business_name
                    """,
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT v.*, u.email, u.phone, u.display_name
                    FROM vendors v JOIN users u ON v.user_id = u.id
                    ORDER BY v.status, v.business_name
                    """
                ).fetchall()
        return [dict(r) for r in rows]

    def update_vendor_status(self, admin_user_id: str, vendor_id: str, new_status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE vendors SET status = ? WHERE id = ?", (new_status, vendor_id))
            self._log_event(
                conn,
                admin_user_id,
                f"vendor_status_{new_status}",
                "vendor",
                vendor_id,
                {"new_status": new_status},
            )

    def update_vendor_auto_approve(self, vendor_user_id: str, vendor_id: str, threshold: float) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE vendors SET auto_approve_threshold = ? WHERE id = ?",
                (threshold, vendor_id),
            )
            self._log_event(
                conn,
                vendor_user_id,
                "vendor_auto_approve_updated",
                "vendor",
                vendor_id,
                {"auto_approve_threshold": threshold},
            )

    def list_products(
        self,
        status: Optional[str] = "active",
        category: Optional[str] = None,
        vendor_id: Optional[str] = None,
        active_vendors_only: bool = False,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        for term in (search or "").split():
            like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            clauses.append(
                "(p.name LIKE ? ESCAPE '\\' OR p.description LIKE ? ESCAPE '\\' "
                "OR p.category LIKE ? ESCAPE '\\' OR v.business_name LIKE ? ESCAPE '\\')"
            )
            params.extend([like] * 4)
        if active_vendors_only:
            clauses.append("v.status = 'active'")
        if status:
            clauses.append("p.status = ?")
            params.append(status)
        if category and category != "All":
            clauses.append("p.category = ?")
            params.append(category)
        if vendor_id:
            clauses.append("p.vendor_id = ?")
            params.append(vendor_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT p.*, v.business_name AS vendor_name, v.status AS vendor_status,
                       v.auto_approve_threshold
                FROM products p
                JOIN vendors v ON p.vendor_id = v.id
                {where_sql}
                ORDER BY p.category, p.name
                """,
                params,
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["embedding_vector"] = json.loads(d["embedding_vector"]) if d["embedding_vector"] else None
            results.append(d)
        return results

    def create_product(
        self,
        vendor_user_id: str,
        vendor_id: str,
        name: str,
        category: str,
        price: float,
        description: str,
        official_image_b64: str,
        embedding_vector: List[float],
        status: str = "active",
    ) -> str:
        pid = new_uuid()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO products
                (id, vendor_id, name, category, price, description, official_image_b64, embedding_vector, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    vendor_id,
                    name.strip(),
                    category,
                    float(price),
                    description.strip(),
                    official_image_b64,
                    json.dumps(embedding_vector),
                    status,
                ),
            )
            self._log_event(
                conn,
                vendor_user_id,
                "product_created",
                "product",
                pid,
                {"name": name.strip(), "price": float(price), "category": category},
            )
        return pid

    # ------------------------------------------------------------------
    # Photos & Revocable Authorizations (4-Step Core Workflow)
    # ------------------------------------------------------------------
    def upload_photo_with_authorization(
        self,
        uploader_id: str,
        storage_b64: str,
        embedding_vector: List[float],
        matched_product_id: Optional[str],
        matched_vendor_id: Optional[str],
        match_confidence: float,
        candidate_matches: List[Dict[str, Any]],
        festival_location: str,
        quality_score: float,
        auto_approved: bool = False,
    ) -> Tuple[str, str]:
        """
        Atomically create a `photos` row, an active `authorizations` record,
        and append-only `audit_events` entries.
        """
        photo_id = new_uuid()
        auth_id = new_uuid()
        now = utc_now_iso()
        initial_status = "approved" if auto_approved else "pending"

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO photos (
                    id, uploader_id, matched_product_id, matched_vendor_id,
                    match_confidence, candidate_matches_json, storage_b64,
                    embedding_vector, festival_location, quality_score, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    photo_id,
                    uploader_id,
                    matched_product_id,
                    matched_vendor_id,
                    float(match_confidence),
                    json.dumps(candidate_matches),
                    storage_b64,
                    json.dumps(embedding_vector),
                    festival_location,
                    float(quality_score),
                    initial_status,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO authorizations (id, photo_id, user_id, consent_text, authorized_at, withdrawn_at, status)
                VALUES (?, ?, ?, ?, ?, NULL, 'active')
                """,
                (auth_id, photo_id, uploader_id, OFFICIAL_CONSENT_STATEMENT, now),
            )
            self._log_event(
                conn,
                uploader_id,
                "photo_uploaded_and_authorized",
                "photo",
                photo_id,
                {
                    "authorization_id": auth_id,
                    "matched_product_id": matched_product_id,
                    "match_confidence": round(float(match_confidence), 4),
                    "festival_location": festival_location,
                    "auto_approved": auto_approved,
                },
            )
        return photo_id, auth_id

    def list_approved_visitor_photos(self, product_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Returns ONLY photos where photos.status='approved' AND authorizations.status='active'.
        This enforces the UAE copyright / revocable consent governance layer at query time.
        """
        with self.connect() as conn:
            if product_id:
                rows = conn.execute(
                    """
                    SELECT ph.*, a.status AS auth_status, a.authorized_at,
                           u.display_name AS uploader_name, p.name AS product_name,
                           v.business_name AS vendor_name
                    FROM photos ph
                    JOIN authorizations a ON a.photo_id = ph.id
                    JOIN users u ON ph.uploader_id = u.id
                    LEFT JOIN products p ON ph.matched_product_id = p.id
                    LEFT JOIN vendors v ON ph.matched_vendor_id = v.id
                    WHERE ph.status = 'approved' AND a.status = 'active'
                      AND ph.matched_product_id = ?
                    ORDER BY ph.created_at DESC
                    """,
                    (product_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT ph.*, a.status AS auth_status, a.authorized_at,
                           u.display_name AS uploader_name, p.name AS product_name,
                           v.business_name AS vendor_name
                    FROM photos ph
                    JOIN authorizations a ON a.photo_id = ph.id
                    JOIN users u ON ph.uploader_id = u.id
                    LEFT JOIN products p ON ph.matched_product_id = p.id
                    LEFT JOIN vendors v ON ph.matched_vendor_id = v.id
                    WHERE ph.status = 'approved' AND a.status = 'active'
                    ORDER BY ph.created_at DESC
                    """
                ).fetchall()
        return [dict(r) for r in rows]

    def list_user_photos(self, user_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT ph.*, a.status AS auth_status, a.authorized_at, a.withdrawn_at,
                       p.name AS product_name, v.business_name AS vendor_name
                FROM photos ph
                JOIN authorizations a ON a.photo_id = ph.id
                LEFT JOIN products p ON ph.matched_product_id = p.id
                LEFT JOIN vendors v ON ph.matched_vendor_id = v.id
                WHERE ph.uploader_id = ?
                ORDER BY ph.created_at DESC
                """,
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_vendor_photos(self, vendor_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT ph.*, a.status AS auth_status, a.authorized_at,
                           u.display_name AS uploader_name, p.name AS product_name
                    FROM photos ph
                    JOIN authorizations a ON a.photo_id = ph.id
                    JOIN users u ON ph.uploader_id = u.id
                    LEFT JOIN products p ON ph.matched_product_id = p.id
                    WHERE ph.matched_vendor_id = ? AND ph.status = ?
                    ORDER BY ph.match_confidence DESC, ph.created_at DESC
                    """,
                    (vendor_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT ph.*, a.status AS auth_status, a.authorized_at,
                           u.display_name AS uploader_name, p.name AS product_name
                    FROM photos ph
                    JOIN authorizations a ON a.photo_id = ph.id
                    JOIN users u ON ph.uploader_id = u.id
                    LEFT JOIN products p ON ph.matched_product_id = p.id
                    WHERE ph.matched_vendor_id = ?
                    ORDER BY ph.created_at DESC
                    """,
                    (vendor_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def vendor_review_photo(
        self,
        vendor_user_id: str,
        photo_id: str,
        decision: str,  # 'approved' or 'rejected'
    ) -> None:
        if decision not in ("approved", "rejected"):
            raise ValueError("Decision must be 'approved' or 'rejected'")
        with self.connect() as conn:
            owner = conn.execute(
                """
                SELECT 1 FROM photos ph
                JOIN vendors v ON ph.matched_vendor_id = v.id
                WHERE ph.id = ? AND v.user_id = ?
                """,
                (photo_id, vendor_user_id),
            ).fetchone()
            if not owner:
                raise PermissionError("Only the matched vendor can review this photo.")
            # Verify authorization is still active before approving
            if decision == "approved":
                auth = conn.execute(
                    "SELECT status FROM authorizations WHERE photo_id = ?", (photo_id,)
                ).fetchone()
                if not auth or auth["status"] != "active":
                    raise ValueError("Cannot approve a photo whose visitor authorization was withdrawn.")
            conn.execute("UPDATE photos SET status = ? WHERE id = ?", (decision, photo_id))
            event_type = "vendor_confirm" if decision == "approved" else "vendor_reject"
            self._log_event(conn, vendor_user_id, event_type, "photo", photo_id, {"decision": decision})

    def withdraw_photo_authorization(self, user_id: str, photo_id: str) -> None:
        """
        One-click visitor withdrawal: marks authorization withdrawn, sets withdrawn_at,
        updates photo status to 'withdrawn', and logs an immutable audit event.
        """
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE authorizations
                SET status = 'withdrawn', withdrawn_at = ?
                WHERE photo_id = ? AND user_id = ?
                """,
                (now, photo_id, user_id),
            )
            conn.execute(
                "UPDATE photos SET status = 'withdrawn' WHERE id = ? AND uploader_id = ?",
                (photo_id, user_id),
            )
            self._log_event(
                conn,
                user_id,
                "authorization_withdrawn",
                "photo",
                photo_id,
                {"withdrawn_at": now, "sla": "removed_immediately_within_24h_policy"},
            )

    # ------------------------------------------------------------------
    # Payments & Marketplace Split Payouts (ACID Transactions)
    # ------------------------------------------------------------------
    def process_split_payment(
        self,
        buyer_id: str,
        cart_items: List[Dict[str, Any]],
        payment_method: str = "Apple Pay",
        currency: str = "AED",
        delivery: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Simulated instant checkout: a pending payment completed straight away with demo processor refs."""
        pending = self.create_pending_payment(buyer_id, cart_items, payment_method, currency, delivery)
        return self.complete_payment(pending["payment_id"], f"pi_ae_{pending['payment_id'][:12]}", simulated=True)

    def create_pending_payment(
        self,
        buyer_id: str,
        cart_items: List[Dict[str, Any]],
        payment_method: str,
        currency: str = "AED",
        delivery: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Record an order awaiting payment, priced from the catalog (client-side cart prices are never trusted).
        Never stores card numbers / CVV: the card is entered on the processor's hosted page.
        """
        if not cart_items:
            raise ValueError("Cart is empty.")

        payment_id = new_uuid()
        now = utc_now_iso()
        priced_items: List[Dict[str, Any]] = []
        with self.connect() as conn:
            for item in cart_items:
                qty = int(item["qty"])
                if qty < 1:
                    raise ValueError("Quantity must be at least 1.")
                prod = conn.execute(
                    """
                    SELECT p.id, p.name, p.price, p.vendor_id, v.business_name
                    FROM products p JOIN vendors v ON p.vendor_id = v.id
                    WHERE p.id = ? AND p.status = 'active' AND v.status = 'active'
                    """,
                    (item["product_id"],),
                ).fetchone()
                if not prod:
                    raise ValueError(f"Product '{item.get('name', item['product_id'])}' is no longer available.")
                priced_items.append(
                    {
                        "product_id": prod["id"],
                        "name": prod["name"],
                        "vendor_id": prod["vendor_id"],
                        "vendor_name": prod["business_name"],
                        # Whole fils, so the processor's per-unit charge and our total always agree.
                        "price": round(float(prod["price"]), 2),
                        "qty": qty,
                    }
                )

            gross_total = round(sum(round(i["price"] * i["qty"], 2) for i in priced_items), 2)
            platform_fee = round(gross_total * PLATFORM_FEE_RATE, 2)
            conn.execute(
                """
                INSERT INTO payments (
                    id, buyer_id, total_amount, platform_fee, currency,
                    payment_method, status, processor_txn_id, line_items_json, created_at, delivery_json
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?, ?)
                """,
                (
                    payment_id,
                    buyer_id,
                    gross_total,
                    platform_fee,
                    currency,
                    payment_method,
                    json.dumps(priced_items),
                    now,
                    json.dumps(delivery) if delivery else None,
                ),
            )
            self._log_event(
                conn,
                buyer_id,
                "payment_created",
                "payment",
                payment_id,
                {"total_amount": gross_total, "currency": currency, "payment_method": payment_method},
            )

        return {
            "payment_id": payment_id,
            "order_number": order_number(payment_id),
            "total_amount": gross_total,
            "platform_fee": platform_fee,
            "currency": currency,
            "line_items": priced_items,
        }

    def set_processor_ref(self, payment_id: str, processor_ref: str) -> None:
        """Remember the hosted checkout session for a pending payment, so it can be re-checked later."""
        with self.connect() as conn:
            conn.execute(
                "UPDATE payments SET processor_txn_id = ? WHERE id = ? AND status = 'pending'",
                (processor_ref, payment_id),
            )

    def get_payment(self, payment_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["line_items"] = json.loads(d["line_items_json"] or "[]")
            d["delivery"] = json.loads(d["delivery_json"]) if d.get("delivery_json") else None
            d["order_number"] = order_number(d["id"])
            d["payouts"] = [
                dict(r) for r in conn.execute("SELECT * FROM payouts WHERE payment_id = ?", (payment_id,)).fetchall()
            ]
        return d

    def list_pending_hosted_payments(self) -> List[Dict[str, Any]]:
        """Pending orders that have a hosted checkout session, so their status can be re-checked with the processor."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, processor_txn_id FROM payments WHERE status = 'pending' AND processor_txn_id LIKE 'cs\\_%' ESCAPE '\\'"
            ).fetchall()
        return [dict(r) for r in rows]

    def complete_payment(self, payment_id: str, processor_txn_id: str, simulated: bool = False) -> Dict[str, Any]:
        """
        Mark a pending payment as paid and split it: N vendor `payouts` rows (total minus 5% platform fee).
        Idempotent: a payment that is already completed is returned unchanged, without new payouts.
        Simulated payments get demo transfer refs and status 'sent'; real ones are recorded as 'pending'
        vendor balances until transfers to vendors are wired up.
        """
        now = utc_now_iso()
        with self.connect() as conn:
            claimed = conn.execute(
                "UPDATE payments SET status = 'completed', processor_txn_id = ? WHERE id = ? AND status = 'pending'",
                (processor_txn_id, payment_id),
            ).rowcount
            if claimed:
                pay = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
                buyer_id = pay["buyer_id"]
                gross_total = float(pay["total_amount"])
                platform_fee = float(pay["platform_fee"])
                self._log_event(
                    conn,
                    buyer_id,
                    "payment_completed",
                    "payment",
                    payment_id,
                    {
                        "total_amount": gross_total,
                        "platform_fee": platform_fee,
                        "currency": pay["currency"],
                        "payment_method": pay["payment_method"],
                        "processor_txn_id": processor_txn_id,
                    },
                )

                vendor_totals: Dict[str, float] = {}
                for item in json.loads(pay["line_items_json"] or "[]"):
                    vid = item["vendor_id"]
                    vendor_totals[vid] = round(vendor_totals.get(vid, 0.0) + round(item["price"] * item["qty"], 2), 2)

                # Split payouts across vendors at point of transaction
                allocated_vendor_sum = 0.0
                vendor_items = list(vendor_totals.items())
                for idx, (vid, v_gross) in enumerate(vendor_items):
                    if idx == len(vendor_items) - 1:
                        # Absorb any 0.01 rounding delta cleanly so reconciliation is exact
                        v_net = round((gross_total - platform_fee) - allocated_vendor_sum, 2)
                    else:
                        v_net = round(v_gross * (1.0 - PLATFORM_FEE_RATE), 2)
                        allocated_vendor_sum = round(allocated_vendor_sum + v_net, 2)

                    payout_id = new_uuid()
                    transfer_id = f"tr_ae_{payout_id[:12]}" if simulated else None
                    conn.execute(
                        """
                        INSERT INTO payouts (
                            id, vendor_id, payment_id, amount, status, processor_transfer_id, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (payout_id, vid, payment_id, v_net, "sent" if simulated else "pending", transfer_id, now),
                    )
                    self._log_event(
                        conn,
                        buyer_id,
                        "payout_sent" if simulated else "payout_owed",
                        "payout",
                        payout_id,
                        {
                            "vendor_id": vid,
                            "payment_id": payment_id,
                            "amount": v_net,
                            "processor_transfer_id": transfer_id,
                        },
                    )

        pay = self.get_payment(payment_id)
        if not pay or pay["status"] != "completed":
            raise ValueError("This order can no longer be paid.")
        return {
            "payment_id": payment_id,
            "buyer_id": pay["buyer_id"],
            "order_number": pay["order_number"],
            "processor_txn_id": pay["processor_txn_id"],
            "total_amount": pay["total_amount"],
            "platform_fee": pay["platform_fee"],
            "payment_method": pay["payment_method"],
            "delivery": pay["delivery"],
            "payouts": [
                {
                    "payout_id": po["id"],
                    "vendor_id": po["vendor_id"],
                    "amount": po["amount"],
                    "transfer_id": po["processor_transfer_id"],
                    "status": po["status"],
                }
                for po in pay["payouts"]
            ],
        }

    def list_buyer_payments(self, buyer_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM payments WHERE buyer_id = ? ORDER BY created_at DESC",
                (buyer_id,),
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["line_items"] = json.loads(d["line_items_json"] or "[]")
            d["delivery"] = json.loads(d["delivery_json"]) if d.get("delivery_json") else None
            d["order_number"] = order_number(d["id"])
            results.append(d)
        return results

    def list_vendor_payouts(self, vendor_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT po.*, pay.total_amount AS payment_total, pay.currency, pay.payment_method
                FROM payouts po
                JOIN payments pay ON po.payment_id = pay.id
                WHERE po.vendor_id = ?
                ORDER BY po.created_at DESC
                """,
                (vendor_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_reconciliation_summary(self) -> Dict[str, Any]:
        with self.connect() as conn:
            pay_row = conn.execute(
                """
                SELECT COUNT(*) AS txn_count,
                       COALESCE(SUM(total_amount), 0) AS total_collected,
                       COALESCE(SUM(platform_fee), 0) AS total_fees
                FROM payments
                WHERE status = 'completed'
                """
            ).fetchone()
            po_row = conn.execute(
                """
                SELECT COUNT(*) AS payout_count,
                       COALESCE(SUM(amount), 0) AS total_disbursed
                FROM payouts
                WHERE status IN ('sent', 'pending')
                """
            ).fetchone()
            per_payment = conn.execute(
                """
                SELECT pay.id AS payment_id, pay.created_at, pay.total_amount,
                       pay.platform_fee, pay.payment_method,
                       COALESCE(SUM(po.amount), 0) AS vendor_payouts_sum
                FROM payments pay
                LEFT JOIN payouts po ON po.payment_id = pay.id
                WHERE pay.status = 'completed'
                GROUP BY pay.id
                ORDER BY pay.created_at DESC
                """
            ).fetchall()

        total_collected = round(float(pay_row["total_collected"]), 2)
        total_fees = round(float(pay_row["total_fees"]), 2)
        total_disbursed = round(float(po_row["total_disbursed"]), 2)
        discrepancy = round(total_collected - (total_fees + total_disbursed), 2)

        return {
            "txn_count": int(pay_row["txn_count"]),
            "payout_count": int(po_row["payout_count"]),
            "total_collected": total_collected,
            "total_fees": total_fees,
            "total_disbursed": total_disbursed,
            "discrepancy": discrepancy,
            "balanced": abs(discrepancy) < 0.01,
            "rows": [dict(r) for r in per_payment],
        }
