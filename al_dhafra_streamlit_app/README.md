# Al Dhafra Visitor-Contributed Photo Library & Marketplace (`#liwafest`)

A **mobile-first (web desktop optional)** Streamlit application implementing the full compliant visitor-contributed photo library, 512-D visual matching pipeline, vendor curation hub, marketplace split-payment checkout, and append-only audit trail.

## Quick Start (Local)

```bash
pip install -r requirements.txt
streamlit run app.py
```

A fresh SQLite database is created and seeded next to `database.py` on first run (delete `al_dhafra_platform.db` to reset the demo).

### Accounts & demo sign-in

Guests can browse **Market**, **Cart** and **Guide** and use search. Sharing photos, **My Photos** and checkout need an account (**👤 Sign in** tab). Sign in with email or WhatsApp number + password; passwords are stored as salted PBKDF2-SHA256 hashes.

| Role | Email | Password |
|---|---|---|
| Visitor | `amna.visitor@liwa.ae` | `liwafest2026` |
| Vendor | `farms@aldhafra-dates.ae`, `apiary@liwahoney.ae`, `crafts@baniyas-sadu.ae` | `liwafest2026` |
| Admin | `ops@aldhafra-marketplace.ae` | `liwafest2026` |

Set `AL_DHAFRA_DEMO_ACCOUNTS=0` to hide the demo-account list on the sign-in screen (change or remove these accounts before going live).

**Sign-up** is open to visitors and vendors only (admins can't self-register). The WhatsApp number must be verified with a 6-digit OTP before the account is created: codes expire after 10 minutes, allow 5 attempts, can be resent after 30 seconds, and at most 5 codes per number per hour. New vendor accounts stay **pending** until an admin approves their KYC in **Admin Ops**.

**Forgot password** (Account tab): enter the account's WhatsApp number and a new password, then the OTP code. This also lets accounts created before passwords existed set one. It only works with real WhatsApp delivery (Twilio Verify); in demo mode it is turned off, because on-screen codes would let anyone take over an account. A password change signs out the account's other open sessions on their next page load. After 5 wrong passwords an account is locked for 15 minutes; a password reset unlocks it.

### WhatsApp OTP (Twilio Verify)

Set these as environment variables or in `.streamlit/secrets.toml` / Streamlit Cloud **Secrets** to send real WhatsApp codes via [Twilio Verify](https://www.twilio.com/docs/verify/whatsapp):

```toml
TWILIO_VERIFY_SERVICE_SID = "VA..."
# Recommended: an API key (Console → Account → API keys & tokens)
TWILIO_API_KEY = "SK..."
TWILIO_API_SECRET = "..."
# Or, instead of the API key: your Account SID + Auth Token
# TWILIO_ACCOUNT_SID = "AC..."
# TWILIO_AUTH_TOKEN = "..."
```

The Verify service must have the WhatsApp channel enabled.

Without them the app runs in **demo mode**: the code is shown on screen instead of being sent. The sidebar shows which mode is active.

### Checkout

Cart → **Proceed to checkout** → 1. Delivery (home delivery in the UAE or pickup at a festival booth) → 2. Payment method → 3. Review → confirmation with an order number (`ADH-XXXXXXXX`). Prices are re-read from the database at payment time and delivery details are saved with the order. Without Stripe configured, **payment is simulated** and no real charge is made.

### Payments (Stripe Checkout)

Set these as Streamlit secrets (or server environment variables) to take real payments:

```toml
STRIPE_SECRET_KEY = "sk_test_..."   # sk_live_... in production; server-side only, never in HTML/JS
APP_BASE_URL = "https://your-app.streamlit.app"   # where Stripe sends buyers back; must be https for live keys
```

- **Pay** creates a pending order priced from the database and a Stripe Checkout Session, then sends the buyer to Stripe's hosted HTTPS page (card, Apple Pay, Google Pay). Card numbers and CVVs are never entered on, sent to, or stored by this app.
- When the buyer returns (`?stripe_session=cs_...`), the server re-reads the session from Stripe with the secret key and completes the order only if it is `paid` for the exact amount and currency. A forged return link does nothing, and repeating it never creates a second set of payouts. Buyers can also press **I've paid — confirm my order** or **Check payment status** in their order history. If a buyer pays and closes the tab, an admin can press **Sync pending payments** (Admin Ops → Reconciliation) to complete every paid order.
- Vendor shares (total minus the 5% platform fee) are recorded as `pending` payouts, ready to be sent with Stripe Connect transfers.
- A half-configured setup (missing `APP_BASE_URL`, a `pk_` key, or a live key with an http address) disables checkout instead of falling back to simulated payments.

### Tests

```bash
pip install -r requirements-dev.txt
pytest -q tests
```

## 1-Click Deployment on Streamlit Community Cloud

1. Push this repository (including the root `index.html`, which the Guide view embeds) to GitHub.
2. Go to [share.streamlit.io](https://share.streamlit.io), select your repository, and set **Main file path** to `al_dhafra_streamlit_app/app.py`.
3. Click **Deploy** — the app launches out of the box with zero external secrets required (WhatsApp OTP runs in demo mode until Twilio secrets are added) (uses local SQLite + lightweight 512-D visual matcher + seeded Al Dhafra festival catalog).

### Optional Production Environment Variables

- `USE_CLIP_MODEL=true` — Enables OpenAI **CLIP ViT-B/32** (`open-clip-torch` + `torch`, uncomment in `requirements.txt`) for semantic 512-D embeddings.
- `AL_DHAFRA_DB_PATH=/path/to/al_dhafra_platform.db` — Custom SQLite database path (or swap `database.py` connection to Managed PostgreSQL / Supabase).

## Project Structure

- `app.py` — Mobile-first / Web Desktop responsive Streamlit UI (Marketplace, Share Moment, My Photos & Withdrawal, Vendor Hub, Cart & Split Checkout, Admin Ops, Guide).
- `database.py` — 9-table ACID relational schema (`users`, `vendors`, `products`, `photos`, `authorizations`, `payments`, `payouts`, `audit_events`, `otp_challenges`) with foreign keys and reconciliation.
- `visual_matcher.py` — 512-D visual embedding & cosine similarity engine (CLIP ViT-B/32 + zero-GPU Pillow/NumPy fallback) and image clarity pre-filter.
- `otp.py` — WhatsApp OTP service (Twilio Verify, with on-screen demo fallback), rate limits and expiry.
- `seed_data.py` — Demo catalog and demo accounts (Visitor, Vendors, Admin); product and visitor photos are built from `assets/products/`.
- `assets/products/` — Real product photos (Khalas dates, Sidr honey, Al-Sadu runner).
- `guides/` — Storefront mockup, relational DB wireframe and 24h activity loop, shown in the in-app **Guide** view alongside the interactive tutorial (`../index.html`).
- `tests/` — Pytest + Streamlit `AppTest` coverage for sign-in, OTP sign-up, password reset, search, checkout, repricing, reconciliation, vendor review ownership, withdrawal and every view.
- `.streamlit/config.toml` — Al Dhafra desert palette theme and server settings.
- `requirements.txt` — Minimal dependencies for fast Streamlit Cloud builds.
