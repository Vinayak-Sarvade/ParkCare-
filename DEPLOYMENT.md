# ParkCare – Production Deployment Guide (Stage 10)

This guide covers production deployment for **ParkCare – Smart Public Park & Garden Maintenance Complaint Management System** without losing existing SQLite records, uploaded complaint photos, or Gemini AI functionality.

---

## 1. Hosting Platform Recommendation & Comparison

Because ParkCare stores relational data (`parkcare.db`) and uploaded citizen/worker photos (`UPLOAD_FOLDER`), **ephemeral free containers (such as Render Free Web Service or Koyeb Free) wipe local files on every redeploy or sleep cycle**. Choose one of the persistent options below:

| Platform | Monthly Cost | Persistence (`DB` + `Uploads`) | Gemini API Access | Verdict |
| --- | --- | --- | --- | --- |
| **Render Web Service + Persistent Disk** | ~$7.25/mo (`Starter` + 1 GB disk) | Persistent disk mounted at `/var/data` keeps both `parkcare.db` and `uploads/` across deploys | Full outbound HTTPS | **Recommended for Production** (supports Gunicorn, auto-HTTPS, zero code rewrite) |
| **Railway Hobby + Volume** | ~$5/mo usage credit | Persistent Volume mounted at `/var/data` keeps SQLite + photos | Full outbound HTTPS | **Recommended Alternative** (simple GitHub deploy + volume) |
| **PythonAnywhere Beginner** | **$0 / Free** | 512 MB persistent filesystem keeps `instance/parkcare.db` + `uploads/` | Outbound calls may require allowlisted domains on free tier; upgrade ($5/mo) removes proxy restrictions | **Best Zero-Cost Option** if testing SQLite + uploads, subject to outbound API allowlist |
| **Render Free + Managed PostgreSQL + Object Storage** | $0 (with DB expiration limits) | PostgreSQL persists DB; requires S3/Cloudinary for photos | Full outbound HTTPS | Only if `$0` cloud cost is mandatory and photos are migrated to object storage |

---

## 2. Required Environment Variables

Configure these variables in your hosting provider's **Environment / Secrets** panel (never commit `.env` to GitHub — [`.gitignore`](.gitignore) excludes `.env`, `instance/`, `backups/`, and uploaded images):

| Variable | Required | Example Value | Purpose |
| --- | --- | --- | --- |
| `FLASK_ENV` | Yes | `production` | Enables production defaults (`SESSION_COOKIE_SECURE=True`, HTTPS URL scheme, dev secret warning) |
| `FLASK_DEBUG` | Yes | `false` | Ensures Werkzeug interactive debugger is disabled |
| `SECRET_KEY` | Yes | `<64-char random hex string>` | Signs Flask session cookies and CSRF tokens |
| `DATABASE_URL` | Recommended | `sqlite:////var/data/parkcare.db` (or `postgresql://...`) | Points SQLAlchemy to persistent mounted disk or PostgreSQL |
| `UPLOAD_FOLDER` | Recommended | `/var/data/uploads` | Stores complaint and worker completion photos on persistent disk |
| `SESSION_COOKIE_SECURE` | Yes (HTTPS) | `true` | Sends session cookie strictly over HTTPS |
| `PREFERRED_URL_SCHEME` | Yes | `https` | Generates HTTPS URLs behind reverse proxies |
| `GEMINI_API_KEY` | Yes | `AQ...` / `AIza...` | Server-side Google Gemini API key (never exposed in JS/HTML) |
| `GEMINI_CHAT_MODEL` | Optional | `gemini-3.1-flash-lite` | Fast low-latency Gemini model for ParkCare AI |

Generate a cryptographically strong `SECRET_KEY` locally:
```powershell
.\venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

---

## 3. Database Setup & Zero-Loss Data Preservation

ParkCare preserves existing records automatically at startup via idempotent additive schema inspection in `app/__init__.py` (`_sync_complaints_schema()` + `db.create_all()`), working on both **SQLite** and **PostgreSQL** (`postgres://` URLs are normalized automatically).

### Preserving Existing Records Before Moving to Production
1. Export an atomic local backup before deploying:
   ```powershell
   .\venv\Scripts\python.exe -m flask --app wsgi db-stats
   .\venv\Scripts\python.exe -m flask --app wsgi db-backup
   ```
2. If deploying to **Render / Railway with a Persistent Disk mounted at `/var/data`**:
   - Upload/copy your backed-up `parkcare.db` to `/var/data/parkcare.db` and `app/static/uploads/*` to `/var/data/uploads/` (for example via SSH / SFTP / one-time upload).
   - Set `DATABASE_URL=sqlite:////var/data/parkcare.db` and `UPLOAD_FOLDER=/var/data/uploads`.
   - Start Gunicorn — existing users, parks, complaints, assignments, and images remain intact.
3. If deploying with **PostgreSQL**:
   - Uncomment or install `psycopg[binary]>=3.2.0` on your Linux host.
   - Set `DATABASE_URL=postgresql://...` in your hosting environment.

---

## 4. Exact Deployment Steps (Render Example)

1. Push your clean repository to GitHub (verify `.env`, `instance/`, `backups/`, and `app/static/uploads/*.png` are ignored by `git status`).
2. Create a **New Web Service** in Render connected to your repository:
   - **Runtime:** Python 3
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:**
     ```bash
     gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60 wsgi:app
     ```
   - **Health Check Path:** `/health`
3. Add a **Persistent Disk**:
   - **Mount Path:** `/var/data`
   - **Size:** `1 GB` (or higher)
4. Add all environment variables from Section 2 (`FLASK_ENV=production`, `FLASK_DEBUG=false`, strong `SECRET_KEY`, `DATABASE_URL=sqlite:////var/data/parkcare.db`, `UPLOAD_FOLDER=/var/data/uploads`, `GEMINI_API_KEY=...`).
5. Trigger deploy and wait until `/health` returns `200 OK` with `"status": "healthy"`.

---

## 5. Production Startup Commands

- **Gunicorn (Linux Production / PaaS — matches [`Procfile`](Procfile)):**
  ```bash
  gunicorn --bind 0.0.0.0:${PORT:-5000} --workers 2 --threads 4 --timeout 60 wsgi:app
  ```
- **Local Production-Mode Verification (Windows — debug disabled):**
  ```powershell
  .\venv\Scripts\python.exe run.py
  ```
- **Database Initialization Only:**
  ```powershell
  .\venv\Scripts\python.exe run.py --init-db
  ```

---

## 6. Post-Deployment Testing Instructions

Run automated verification before deploying:
```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

Verify the live deployed site:
1. `GET https://<your-domain>/health` returns HTTP `200` with `"status": "healthy"`, `"uploads_ready": true`, `"ai_configured": true`.
2. Verify registration/login for Citizen, Worker, and Admin accounts (RBAC blocks cross-role access with `403`).
3. Submit a Citizen complaint with image upload + GPS pin -> verify image loads on detail view.
4. Log in as Admin -> verify complaint -> assign Worker -> log in as Worker -> Accept, Start, upload completion photo, Resolve.
5. Check `/admin/analytics`, `/admin/analytics/export`, and `/admin/reports` for live SQLite metrics and CSV download.
6. Test ParkCare AI (`/parkcare-ai`) with a park question and follow-up.

---

## 7. Backup & Restore Instructions

- **Create Atomic Hot Backup + JSON Snapshot:**
  ```bash
  FLASK_APP=wsgi.py flask db-backup --output-dir /var/data/backups
  ```
  This uses SQLite's online `sqlite3.Connection.backup()` API (safe while Gunicorn is running) to write `parkcare_<timestamp>.db` plus `parkcare_snapshot_<timestamp>.json`.
- **Backup Uploaded Photos:** Archive `/var/data/uploads` alongside the DB backup (`tar -czf uploads_<date>.tar.gz /var/data/uploads`).
- **Restore:** Stop Gunicorn workers, copy the verified `parkcare_<timestamp>.db` file to `/var/data/parkcare.db`, verify row counts with `FLASK_APP=wsgi.py flask db-stats`, and restart Gunicorn.

---

## 8. Troubleshooting Guide

- **`/health` returns `500` or `"uploads_ready": false`:** Verify `/var/data/uploads` exists and the service user has write permissions (`chmod` / disk mount path matches `UPLOAD_FOLDER`).
- **Session cookie not saved on login:** If testing over plain `http://` locally instead of HTTPS, set `SESSION_COOKIE_SECURE=false` in `.env` (must remain `true` behind HTTPS in production).
- **CSRF `400 Bad Request` behind HTTPS reverse proxy:** Confirm `ProxyFix` headers (`X-Forwarded-Proto`) are forwarded by the host and `SECRET_KEY` is identical across all Gunicorn workers (never generate a dynamic `SECRET_KEY` inside `create_app()`).
- **ParkCare AI returns `Invalid API Key` or `503`:** Confirm `GEMINI_API_KEY` is set in the hosting environment panel without quotes, verify `GEMINI_CHAT_MODEL=gemini-3.1-flash-lite`, and check `/health` shows `"ai_configured": true`.
