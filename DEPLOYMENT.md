# ParkCare – Free Production Deployment Guide (Render Free + Neon PostgreSQL)

This guide covers deploying **ParkCare – Smart Public Park & Garden Maintenance Complaint Management System** at **₹0 / $0 monthly cost** using **Render Free Web Service** and **Neon Free PostgreSQL**, with persistent photo storage in PostgreSQL (`uploaded_media` `BYTEA`).

---

## 1. Zero-Cost Architecture (₹0 Budget)

- **Web Hosting:** **Render Web Service (`plan: free`)** — auto-HTTPS, Gunicorn (`--workers 1 --threads 4 --preload`), unrestricted outbound Gemini API access.
- **Database & Photo Storage:** **Neon Free PostgreSQL** (`500 MB` persistent storage) — persists all `users`, `parks`, `complaints`, `assignments`, `status_history`, `notifications`, and compressed complaint/completion photos (`uploaded_media` `BYTEA` column) across Render container restarts and 15-minute idle spin-downs.
- **Image Optimization:** [app/services/upload_service.py](app/services/upload_service.py) validates JPG/JPEG/PNG/WEBP magic bytes (max `5 MB`), strips EXIF metadata, caps dimensions at `1600px`, and compresses uploads cleanly with Pillow before storing in PostgreSQL.

---

## 2. Required Environment Variables

Configure these variables in Render's **Environment** panel (never commit `.env` to GitHub — [`.gitignore`](.gitignore) excludes `.env`, `.env.*`, `instance/`, `backups/`, and uploaded local files):

| Variable | Required | Value / Notes |
| --- | --- | --- |
| `FLASK_ENV` | Yes | `production` |
| `FLASK_DEBUG` | Yes | `false` |
| `SECRET_KEY` | Yes | Auto-generated via `render.yaml` (`generateValue: true`) or `python -c "import secrets; print(secrets.token_hex(32))"` |
| `SESSION_COOKIE_SECURE` | Yes (HTTPS) | `true` (`false` only for local HTTP testing) |
| `PREFERRED_URL_SCHEME` | Yes | `https` |
| `DATABASE_URL` | Yes | Your **Neon** connection string (`postgresql://user:pass@ep-....neon.tech/neondb?sslmode=require`) |
| `GEMINI_API_KEY` | Yes | Server-side Google Gemini API key (`sync: false` secret) |
| `GEMINI_CHAT_MODEL` | Yes | `gemini-3.1-flash-lite` |
| `GEMINI_TEXT_MODEL` | Yes | `gemini-3.1-flash-lite` |
| `GEMINI_VISION_MODEL` | Yes | `gemini-3.1-flash-lite` |

---

## 3. Exact Free Deployment Steps (Neon + Render)

### Step A: Create Free Neon PostgreSQL Database (₹0)
1. Sign up at **https://neon.tech** (free plan, no credit card required).
2. Create a project (for example `parkcare`) and copy the **Connection String** (`postgresql://...sslmode=require`).

### Step B: Deploy on Render Free Web Service (₹0)
1. Push your clean repository to GitHub (never push `.env`, `instance/`, `backups/`, or `venv/`).
2. In **Render Dashboard** -> **New +** -> **Blueprint** (or **Web Service**) connected to your GitHub repo:
   - [render.yaml](render.yaml) automatically configures:
     - **Plan:** `free` (no paid persistent disk)
     - **Build Command:** `pip install -r requirements.txt`
     - **Start Command:** `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --preload --timeout 60 wsgi:app`
     - **Health Check Path:** `/health`
3. When prompted by Render, enter your two secrets (`sync: false`):
   - `DATABASE_URL` = your Neon PostgreSQL connection string
   - `GEMINI_API_KEY` = your Google Gemini API key
4. Deploy and wait for `/health` to return HTTP `200` (`"status": "healthy"`). ParkCare automatically runs `db.create_all()`, schema checks, and `seed_default_parks()` cleanly on Neon!

---

## 4. Startup Commands

- **Render Production Gunicorn (matches [`Procfile`](Procfile) & [`render.yaml`](render.yaml)):**
  ```bash
  gunicorn --bind 0.0.0.0:${PORT:-5000} --workers 1 --threads 4 --preload --timeout 60 wsgi:app
  ```
- **Local Development (Windows SQLite — debug off by default):**
  ```powershell
  .\venv\Scripts\python.exe run.py
  ```

---

## 5. Preserving Local SQLite Data & Backups

- Local SQLite data in `instance/parkcare.db` is untouched during preparation and ignored by `.gitignore`.
- Before upgrading or deploying, inspect counts and create a timestamped backup + JSON snapshot:
  ```powershell
  .\venv\Scripts\python.exe -m flask --app wsgi db-stats
  .\venv\Scripts\python.exe -m flask --app wsgi db-backup
  ```
- Neon Free also includes point-in-time branch/history recovery in the Neon Console, plus `pg_dump "$DATABASE_URL" > parkcare_neon_backup.sql` for local PostgreSQL dumps.

---

## 6. Post-Deployment Verification Checklist

1. `GET https://<your-app>.onrender.com/health` returns `200 OK` with `"status": "healthy"`, `"database": "Connected (POSTGRESQL via Flask-SQLAlchemy)"`, `"media_storage": "database"`, and `"ai_configured": true`.
2. Citizen registration/login -> submit complaint with photo + GPS pin -> refresh & confirm image loads from PostgreSQL `uploaded_media`.
3. Admin login -> verify complaint -> assign worker -> check `/admin/analytics`, `/admin/analytics/export`, and `/admin/reports`.
4. Worker login -> accept, start, upload completion photo, resolve -> confirm image persists and Citizen sees Resolved status.
5. ParkCare AI (`/parkcare-ai`) answers general and park follow-up questions via Gemini `3.1-flash-lite`.

---

## 7. Troubleshooting

- **First request takes ~30–50 seconds after idle time:** Normal behavior on Render Free (container spins down after 15 minutes of inactivity) and Neon Free (compute auto-suspends after 5 minutes). `pool_pre_ping: True` + `pool_recycle: 280` handles wakeups automatically.
- **Database connection fails:** Verify `DATABASE_URL` includes `?sslmode=require` from Neon and `psycopg[binary]>=3.2.0` installed cleanly during Render build.
- **Session cookie / login redirect loop locally on HTTP:** Ensure `.env` locally sets `SESSION_COOKIE_SECURE=false` when testing on `http://127.0.0.1:5000`, while Render keeps `SESSION_COOKIE_SECURE=true` over HTTPS.
