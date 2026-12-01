# PaperTrack — Research Paper Hub

A mobile-friendly, invite-only web application (PWA) for tracking scientific papers across **Immunology, Vaccinology, NGS, ML, Protein Language Models (pLMs), AI, and Computational Biology**—built so the source repository can stay **public** while the live app, structured breakdowns, notes, comments, and embedded figures remain **strictly password-protected**.

## Key Features

- **Public Repo, Private Invite-Only App:** No data, secrets, or PDFs are stored in Git. Every route and figure endpoint (`/api/figures/...`) requires an authenticated session cookie (or personal API token). New users can only join with an admin-generated invite code.
- **Multi-User Collaboration & Attribution:** Every paper logs who uploaded it; every custom group key logs its creator; every study note (private or shared) and section-anchored discussion comment displays its author and timestamp.
- **Custom Group Keys & Rich Organization:** Create custom project/interest group keys (e.g., `TCR_Deorphanization`, `pLM_Vaccines`), plus filter instantaneously by **Topics**, **Domains**, **Journals**, **Institutions**, **Authors**, **Added By**, and **Reading Status**.
- **Smart Paper Ingestion (Local-Only PDF Policy):**
  - **Open-Access Links / DOIs / arXiv / bioRxiv:** Auto-resolves metadata via OpenAlex, Crossref, and arXiv, downloads the open-access PDF strictly into memory, generates the deep technical Gemini breakdown + embedded figure PNGs, and **immediately discards the raw PDF**.
  - **Paywalled Links:** Saves metadata and the official publication URL immediately, then lets you drop your local PDF for ephemeral Gemini processing.
  - **Local PDF Upload + Reverse Link Lookup:** Processes a local PDF ephemerally, extracts figures, automatically finds and attaches the official publication link, and generates a standardized local filename:
    `YYYY_JOURNAL_NAME_ABBREVIATION_First_Author_Last_Name_Abbreviated_Title.pdf`
- **Deep Technical Breakdowns (Powered by `.agents/skills/paper-synthesis/`):**
  - Blended direct-citation + self-contained executive summary (`TL;DR`, gap, hypothesis, contributions).
  - Domain-adaptive methodology (Experimental/Biological/NGS + Computational/ML/pLM with KaTeX math).
  - **Per-Figure & Per-Table Analysis** with embedded high-DPI PNGs (click-to-zoom lightbox), Goal & Takeaway, Experiment/Computational Design, Quantitative Results, and Panel-by-Panel notes.

---

## Quick Start (Local Development)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env to set GEMINI_API_KEY, ADMIN_EMAIL, ADMIN_PASSWORD, and APP_SECRET_KEY

uvicorn app.main:app --reload --port 8000
```

Open **http://127.0.0.1:8000** and sign in with your `ADMIN_EMAIL` / `ADMIN_PASSWORD`. (Without `DATABASE_URL` or `SUPABASE_URL`, PaperTrack automatically uses local SQLite `./data/paper_tracker.db` and `./data/figures/`—both excluded from Git via `.gitignore`.)

---

## Local PDF Sync & Rename CLI

Process a local PDF (or folder of PDFs) on your laptop so raw PDFs never leave your disk, while syncing metadata, structured synthesis, and figure PNGs to your hosted app and renaming local files to `YYYY_JOURNAL_ABBR_FirstAuthor_AbbrevTitle.pdf`:

```bash
# Copy your personal X-API-Token from the Account modal in the web app
python scripts/local_sync.py \
  --pdf ~/Downloads/paper.pdf \
  --server https://your-app.onrender.com \
  --token ptk_your_token_here \
  --group-key TCR_Deorphanization \
  --rename
```

---

## Free-Tier Cloud Deployment (Render or Vercel + Supabase)

1. **Create a free Supabase project** ([supabase.com](https://supabase.com)):
   - Copy your Postgres pooler connection string (`DATABASE_URL`).
   - Go to **Storage → New Bucket**, name it `paper-figures`, and leave **Public bucket UNCHECKED** (strictly private).
   - Copy `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY`.
2. **Deploy the web app** from this public GitHub repo:
   - **Render (Free Web Service — recommended for long Gemini PDF calls):** Connect this repo; Render detects `render.yaml` automatically. Add your secret env vars (`APP_SECRET_KEY`, `GEMINI_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `COOKIE_SECURE=true`).
   - **Vercel / Fly.io:** Also supported via `vercel.json` or `Dockerfile`.
3. **Install on Mobile (PWA):** Open your HTTPS URL in Safari (iOS) or Chrome (Android) → **Add to Home Screen**.

---

## Running Tests

```bash
pytest -v
```
