# ParkCare – Smart Park & Garden Maintenance Complaint Tracker

ParkCare is a full-stack public park maintenance management system connecting citizens, municipal administrators, and park maintenance workers to report, monitor, assign, track, analyze, and resolve public park issues.

## Key Capabilities (Stages 1–10)

- **Role-Based Portals & Auth:** Secure registration, login, Werkzeug password hashing, Flask session hardening, CSRF protection, and role-based access (`citizen`, `admin`, `worker`).
- **Citizen Portal:** Dashboard KPIs, complaint submission with validated photo upload, GPS Geolocation + interactive Leaflet/OpenStreetMap picker, AI category/priority/description/duplicate assistance, and real-time complaint tracking.
- **GIS Admin Command Center:** Dark royal-blue GIS dashboard, Service Level circular SLA indicator, Park Cleanliness Index, complaint verification & rejection workflow, smart worker recommendation & assignment, interactive Complaint Map, CSV/printable reports, and Chart.js Advanced Analytics (monthly/weekly trends, status, category, park comparison, worker resolution metrics).
- **Worker Field Dashboard:** Isolated task queue, Accept / Start Work / Resolve actions, completion photo upload, GPS navigation links (Google Maps + Leaflet), and completed task history.
- **ParkCare AI – Your Smart Green Assistant:** Conversational assistant powered on the backend by the official Google Gemini SDK (`google-genai`) with `python-dotenv` environment configuration and multi-turn session context.
- **Production & Splash Experience:** Smooth 3-second **LUMOUR** startup splash screen, Gunicorn WSGI entry point (`wsgi.py`), `/health` check endpoint, database backup/stats CLI commands, and Render Persistent Disk configuration.

## Tech Stack

- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5, Font Awesome 6, Bootstrap Icons, Leaflet + OpenStreetMap, Chart.js
- **Backend:** Python Flask, Gunicorn, Werkzeug ProxyFix & Password Hashing
- **Database & Storage:** Neon PostgreSQL (`psycopg` + `BYTEA` compressed image persistence in production) & SQLite (local dev) via Flask-SQLAlchemy, Pillow image optimization
- **AI Integration:** Google Gemini API (`google-genai`, `gemini-3.1-flash-lite` across chat, text classification, and vision), `python-dotenv`

## Project Structure

```text
Parkcare/
├── app/
│   ├── __init__.py                        # Flask factory, ProxyFix, security headers, CSRF, DB schema sync & backup CLI
│   ├── extensions.py                      # Shared Flask-SQLAlchemy extension instance
│   ├── models/                            # User, Park, Complaint, Assignment, StatusHistory, Notification
│   ├── routes/                            # main (/ & /health), auth, dashboard, citizen, admin, worker, parkcare_ai
│   ├── services/                          # admin_metrics, ai_categorizer, ai_nlp, complaint_workflow, duplicate_detector,
│   │                                      # parkcare_ai_service, priority_helper, smart_assignment, upload_service
│   ├── static/
│   │   ├── css/                           # style.css, lumour_splash.css
│   │   ├── js/                            # admin_dashboard.js, complaint_form.js, lumour_splash.js, main.js,
│   │   │                                  # parkcare_ai.js, parkcare_map.js
│   │   └── uploads/.gitkeep               # Upload folder marker (uploaded images excluded by .gitignore)
│   ├── templates/                         # base.html, index.html, parkcare_ai.html, auth/, dashboard/, errors/, partials/
│   └── utils/                             # auth.py, geo.py, security.py
├── tests/                                 # Automated test suite covering Stages 1–10 (13 files, 43 tests)
│   ├── __init__.py
│   ├── test_admin_dashboard.py
│   ├── test_admin_gis_dashboard.py
│   ├── test_ai_enhancements.py
│   ├── test_auth.py
│   ├── test_citizen_dashboard.py
│   ├── test_complaint_registration.py
│   ├── test_gps_maps.py
│   ├── test_parkcare_ai.py
│   ├── test_splash_screen.py
│   ├── test_stage9_analytics_and_system.py
│   ├── test_stage10_production.py
│   └── test_worker_dashboard.py
├── .env.example                           # Non-secret environment variable template
├── .gitignore                             # Excludes .env, venv/, instance/, backups/, __pycache__/, and uploads
├── .python-version                        # Pinned Python version for Render deployments (3.12.8)
├── config.py                              # App, SQLite/DB normalization, HTTPS cookies, and upload config
├── DEPLOYMENT.md                          # Complete Render/production deployment, backup, and troubleshooting guide
├── Procfile                               # Gunicorn start command for PaaS hosting
├── README.md                              # Project documentation
├── render.yaml                            # Render Blueprint (Web Service + Persistent Disk at /var/data + /health)
├── requirements.txt                       # Production & local Python dependencies
├── run.py                                 # Local CLI/server entry point (debug disabled by default)
└── wsgi.py                                # Production WSGI entry point for Gunicorn
```

## Running Locally (Windows PowerShell)

1. **Create and activate a virtual environment:**

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

2. **Install dependencies:**

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. **Configure environment variables:**

   Copy `.env.example` to `.env` and add your backend secrets (for local HTTP development set `SESSION_COOKIE_SECURE=false` and `GEMINI_API_KEY=<your key>`):

   ```powershell
   Copy-Item .env.example .env
   ```

4. **Initialize/sync SQLite and run all automated tests:**

   ```powershell
   .\venv\Scripts\python.exe run.py --init-db
   .\venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

5. **Start the application:**

   ```powershell
   .\venv\Scripts\python.exe run.py
   ```

   Open `http://127.0.0.1:5000/` (Portals: `/citizen/dashboard`, `/admin/dashboard`, `/admin/analytics`, `/worker/dashboard`, `/parkcare-ai`).

## Deploying for Free on Render + Neon PostgreSQL (₹0)

ParkCare is configured for **₹0** cloud deployment via [render.yaml](render.yaml), [Procfile](Procfile), [wsgi.py](wsgi.py), and [.python-version](.python-version):

- **Web Service:** Render Free (`plan: free`) running `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --preload --timeout 60 wsgi:app`
- **Database & Photo Persistence:** Free Neon PostgreSQL (`DATABASE_URL`), storing compressed complaint/completion photos in `uploaded_media` (`BYTEA`) so zero data is lost on Render free-tier restarts
- **Health Check Path:** `/health`

See [DEPLOYMENT.md](DEPLOYMENT.md) for step-by-step Neon + Render setup, backup, and troubleshooting instructions.
