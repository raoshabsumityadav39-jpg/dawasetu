# DawaSetu — District Medicine Supply & Expiry Bridge (Hackathon MVP)

> **Note:** All district, PHC, batch, consumption, and supplier records are **synthetic sample data** (zero patient data). Every screen displays a **"Sample data"** badge, and Impact figures are labeled **"Projected"**.

## Problem
Audit reports across Indian states repeatedly show the same gap: medicine allocation rarely follows real consumption. Some Primary Health Centres (PHCs) run out of essential drugs while neighboring PHCs and district warehouses hold stock that expires unused—especially during dengue and malaria surges. Expired batches also frequently go unclaimed from suppliers.

## What DawaSetu Does
1. **Estimates real demand per PHC** using 60-day average daily consumption **excluding stockout days**, scaled by a live Dengue/Malaria surge slider (`0.0`–`1.0`) and medicine-specific sensitivities in `backend/config.json`.
2. **Detects shortage and expiry risk** using First-Expiry-First-Out (**FEFO**) batch simulation (`< 14` days of cover = Shortage; unused units at expiry = Expiry Risk).
3. **Suggests safe redistributions in priority order**:
   - **Warehouse → PHC**: least shelf life first (`≥ 15` days left), only to PHCs that can consume them before expiry.
   - **PHC → PHC**: moves at-risk surplus to shortage PHCs within **50 km**, keeping `≥ 30` days of cover at the donor.
   - **Remaining shortages**: topped up toward **30 days** of cover.
   - **Strict safety guards**: never increases receiver expiry risk, never transfers expired stock, never double-allocates reserved or incoming units.
4. **District officer approval & data trust**: Approve (reserves units) → Mark Dispatched (deducts from source) → Mark Received (adds to receiver), or Reject. Any PHC-medicine record verified `> 7` days ago is flagged **"Needs count"** and blocks approval until the PHC confirms its physical count.
5. **Expiry alerts, Quarantine & Supplier Claims**: alerts at 90, 60, and 30 days; expired batches move automatically to **Quarantine** (excluded from usable stock); near-expiry and expired batches are tracked for supplier replacement (`Not raised` → `Raised` → `Replaced`).

## Tech Stack (100% Free & Local)
- **Backend**: Python, FastAPI, SQLite (`sqlite3`), `pytest`
- **Frontend**: React 18, Vite, Tailwind CSS, `react-leaflet` (OpenStreetMap tiles), `lucide-react`
- No login, no paid APIs/keys, no external database server.

## Project Layout
```text
dawasetu/
├── backend/
│   ├── config.json      # 7 medicines, surge sensitivities, and policy thresholds
│   ├── database.py      # SQLite schema and connection helpers
│   ├── seed.py          # Synthetic sample data generator (1 warehouse, 10 PHCs, 6 months data)
│   ├── engine.py        # Pure-Python core logic module (all 9 business rules, zero DB imports)
│   ├── main.py          # FastAPI REST API
│   ├── test_engine.py   # 15 unit tests for engine.py (including required baseline & 320 ORS tests)
│   └── test_api.py      # End-to-end FastAPI + SQLite tests
└── frontend/
    └── src/
        ├── App.jsx
        ├── api.js
        ├── components/SampleBadge.jsx
        └── pages/
            ├── DashboardPage.jsx     # Map (red/orange/green) + surge slider + List fallback
            ├── TransfersPage.jsx     # Suggestions, plain-language reasons, status lifecycle
            ├── StockEntryPage.jsx    # Mobile-friendly form + CSV upload + sample CSV download
            ├── ExpiryClaimsPage.jsx  # 90/60/30d alerts, Quarantine, Supplier Claims tracker
            └── ImpactPage.jsx        # Projected Before vs After Approvals comparison
```

## Quick Start (Local)

### 1. Run the Backend (Terminal 1)
From the `dawasetu/backend` folder:

**Windows (PowerShell):**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python seed.py
uvicorn main:app --reload --port 8000
```

**macOS / Linux:**
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python seed.py
uvicorn main:app --reload --port 8000
```

API docs will be available at `http://127.0.0.1:8000/docs`.

### 2. Run the Frontend (Terminal 2)
From the `dawasetu/frontend` folder:
```bash
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** in your browser. Vite proxies `/api/*` automatically to `http://127.0.0.1:8000`.

### 3. Run Unit & API Tests
From `dawasetu/backend`:
```bash
pytest -v
```
This runs all 19 tests across `test_engine.py` and `test_api.py`, including:
- Baseline demand excluding stockout days (10 days, 5 stockout, 50 units used → `10/day`)
- Required PHC-to-PHC test case (PHC A 500 ORS @ 60d & 3/day → PHC B 40 ORS @ 1 yr & 10/day → `move 320 ORS`)

## Deploy Online (Free Single-URL — Render or Railway)

DawaSetu builds into **one single service** where FastAPI serves both the compiled React frontend (`frontend/dist`) and all `/api/*` endpoints from the same URL (zero CORS/proxy setup).

### Option A: Deploy on Render + Supabase PostgreSQL (100% Free & Permanent Storage)
1. Push the `dawasetu/` folder to a GitHub repository.
2. In your **Supabase Dashboard** → click **Connect** (top bar) → select **Session Pooler** (IPv4 compatible for Render) → copy the PostgreSQL URI and replace `[YOUR-PASSWORD]` with your Supabase DB password.
3. Go to [render.com](https://render.com) → **New +** → **Blueprint** → select your GitHub repo (Render auto-detects [render.yaml](render.yaml) and [Dockerfile](Dockerfile)).
4. When Render prompts for `DATABASE_URL`, paste your Supabase Session Pooler URI (never commit your DB password into GitHub!).
5. Click **Apply** — within ~2–3 minutes your live URL is online! Visit `https://<your-app>.onrender.com/api/health` to confirm `"db_backend": "postgres"`.
6. *(Local dev still uses SQLite automatically whenever `DATABASE_URL` is unset.)*

### Option B: Deploy on Railway
1. Push `dawasetu/` to GitHub.
2. Go to [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**.
3. Railway automatically reads [railway.json](railway.json) and builds the multi-stage [Dockerfile](Dockerfile).
4. *(Optional)* Attach a Railway Volume mounted at `/app/data` so SQLite persists across redeploys.

### Option C: Run Production Single-URL Locally
```powershell
cd frontend
npm install
npm run build
cd ..\backend
.\.venv\Scripts\uvicorn.exe main:app --host 0.0.0.0 --port 8000
```
Open **`http://127.0.0.1:8000`** — FastAPI serves the full React app and API together on one port!

## Switching from Sample Data to a Real District (Live Mode)
1. Open the **Stock & Data** tab → **District & Live Setup**.
2. Enter your real district name (e.g., `Jaipur District`) and click **Start Live District** (clears synthetic sample data and switches the header badge from **Sample data** to **Live district**).
3. Download the **Jaipur CSV Template** (`id, name, type, lat, lon, block`), fill in your real warehouse & PHCs, and upload — the map automatically re-centers on your district.
4. Upload historical **Daily Consumption CSV** (with stockout flags) and **Stock Batches CSV** (or enter via the mobile-friendly forms).
5. You can return to synthetic demo data anytime by clicking **Load Sample** in the top bar.

## 2-Minute Judge Demo Flow
1. **Dashboard**: Show the map (4 Red shortage PHCs, 3 Orange expiry-risk PHCs, 3 Green healthy PHCs). Slide **Surge Level** from `0.0` to `1.0` to watch Dengue NS1 & Malaria shortages jump. Toggle **List Fallback** and inspect a facility.
2. **Transfers**: Read the plain-language **Why** box on a PHC → PHC rescue suggestion. Show how a stale (`>7d`) PHC is flagged **"Needs count"** and blocks **Approve**. Click **Confirm Count Now** → **Approve** (reserves units) → switch to **Approved & Tracking** → **Mark Dispatched** → **Mark Received**.
3. **Stock Entry**: Download the **Sample CSV**, upload it back, or add a batch via the mobile-friendly form.
4. **Expiry & Claims**: Show **Quarantine** (expired stock excluded from usable stock) and update a **Supplier Claim** from `Not raised` → `Raised` → `Replaced`.
5. **Impact**: Show **Projected Before vs After Approvals** (shortages resolved, units rescued, and ₹ value saved). Click **Reset Demo** in the top bar anytime to restore clean sample data.
