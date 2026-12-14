# Al Dhafra Visitor-Contributed Photo Library & Marketplace (`#liwafest`)

A **mobile-first (web desktop optional)** Streamlit application implementing the full compliant visitor-contributed photo library, 512-D visual matching pipeline, vendor curation hub, marketplace split-payment checkout, and append-only audit trail.

## Quick Start (Local)

```bash
pip install -r requirements.txt
streamlit run app.py
```

A fresh SQLite database is created and seeded next to `database.py` on first run (delete `al_dhafra_platform.db` to reset the demo).

### Tests

```bash
pip install -r requirements-dev.txt
pytest -q tests
```

## 1-Click Deployment on Streamlit Community Cloud

1. Push this repository (including the root `index.html`, which the Guide view embeds) to GitHub.
2. Go to [share.streamlit.io](https://share.streamlit.io), select your repository, and set **Main file path** to `al_dhafra_streamlit_app/app.py`.
3. Click **Deploy** — the app launches out of the box with zero external secrets required (uses local SQLite + lightweight 512-D visual matcher + seeded Al Dhafra festival catalog).

### Optional Production Environment Variables

- `USE_CLIP_MODEL=true` — Enables OpenAI **CLIP ViT-B/32** (`open-clip-torch` + `torch`, uncomment in `requirements.txt`) for semantic 512-D embeddings.
- `AL_DHAFRA_DB_PATH=/path/to/al_dhafra_platform.db` — Custom SQLite database path (or swap `database.py` connection to Managed PostgreSQL / Supabase).

## Project Structure

- `app.py` — Mobile-first / Web Desktop responsive Streamlit UI (Marketplace, Share Moment, My Photos & Withdrawal, Vendor Hub, Cart & Split Checkout, Admin Ops, Guide).
- `database.py` — 8-table ACID relational schema (`users`, `vendors`, `products`, `photos`, `authorizations`, `payments`, `payouts`, `audit_events`) with foreign keys and reconciliation.
- `visual_matcher.py` — 512-D visual embedding & cosine similarity engine (CLIP ViT-B/32 + zero-GPU Pillow/NumPy fallback) and image clarity pre-filter.
- `seed_data.py` — Demo catalog and personas (Visitor, Vendors, Admin); product and visitor photos are built from `assets/products/`.
- `assets/products/` — Real product photos (Khalas dates, Sidr honey, Al-Sadu runner).
- `guides/` — Storefront mockup, relational DB wireframe and 24h activity loop, shown in the in-app **Guide** view alongside the interactive tutorial (`../index.html`).
- `tests/` — Pytest + Streamlit `AppTest` coverage for checkout repricing, reconciliation, vendor review ownership, withdrawal and every view.
- `.streamlit/config.toml` — Al Dhafra desert palette theme and server settings.
- `requirements.txt` — Minimal dependencies for fast Streamlit Cloud builds.
