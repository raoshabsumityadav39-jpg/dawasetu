"""
Comprehensive tests for DawaSetu's isolated Demo and Live workspaces:
- Safe SQLite/Postgres migration (existing rows -> 'demo')
- Cross-workspace isolation (even when coordinates are < 50 km apart)
- Reset demo data never touches live rows
- Restart never reseeds or duplicates live rows
- Role permissions (PHC1, PHC2, Officer), PIN auth, and rate limiting
- Officer PHC & manual distance editing
- Live cold-start estimated daily use -> real 14-day transition & optional unit prices
- Audit log visibility (Officer only)
- Demo workspace still works without login
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from auth import LIVE_PHC1_ID, LIVE_PHC2_ID
from database import _schema_statements, get_connection, init_db
from main import create_app


def _login(client: TestClient, account: str, pin: str) -> dict[str, str]:
    res = client.post("/api/live/login", json={"account": account, "pin": pin})
    assert res.status_code == 200, res.text
    token = res.json()["token"]
    return {"X-Workspace": "live", "Authorization": f"Bearer {token}"}


def test_legacy_sqlite_migration_sets_workspace_demo_and_postgres_ddl(tmp_path: Path, monkeypatch):
    """Existing SQLite rows without workspace column migrate safely to 'demo'."""
    monkeypatch.setenv("PHC1_NAME", "PHC Alpha")
    monkeypatch.setenv("PHC2_NAME", "PHC Beta")
    monkeypatch.setenv("OFFICER_PIN", "9999")

    db_file = tmp_path / "legacy.db"
    # Create a legacy pre-workspace SQLite schema and insert legacy rows
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE facilities (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL,
            lat DOUBLE PRECISION NOT NULL, lon DOUBLE PRECISION NOT NULL, block TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE medicines (
            id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, unit TEXT NOT NULL,
            default_unit_price DOUBLE PRECISION NOT NULL, surge_sensitivity DOUBLE PRECISION NOT NULL
        );
        CREATE TABLE batches (
            id TEXT PRIMARY KEY, facility_id TEXT NOT NULL, medicine_id TEXT NOT NULL,
            batch_code TEXT NOT NULL, quantity INTEGER NOT NULL, expiry_date TEXT NOT NULL,
            unit_price DOUBLE PRECISION NOT NULL, supplier_name TEXT NOT NULL
        );
        CREATE TABLE daily_consumption (
            id INTEGER PRIMARY KEY AUTOINCREMENT, facility_id TEXT NOT NULL, medicine_id TEXT NOT NULL,
            date TEXT NOT NULL, quantity_used INTEGER NOT NULL, is_stockout INTEGER NOT NULL DEFAULT 0,
            UNIQUE (facility_id, medicine_id, date)
        );
        CREATE TABLE verifications (
            facility_id TEXT NOT NULL, medicine_id TEXT NOT NULL, last_verified TEXT NOT NULL,
            PRIMARY KEY (facility_id, medicine_id)
        );
        CREATE TABLE transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL, medicine_id TEXT NOT NULL,
            source_facility_id TEXT NOT NULL, target_facility_id TEXT NOT NULL, quantity INTEGER NOT NULL,
            distance_km DOUBLE PRECISION NOT NULL, reason TEXT NOT NULL, transfer_type TEXT NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE supplier_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL UNIQUE, facility_id TEXT NOT NULL,
            medicine_id TEXT NOT NULL, supplier_name TEXT NOT NULL, quantity INTEGER NOT NULL,
            value_inr DOUBLE PRECISION NOT NULL, status TEXT NOT NULL DEFAULT 'Not raised', updated_at TEXT NOT NULL
        );

        INSERT INTO medicines VALUES ('MED-02', 'ORS', 'packets', 8.0, 0.9);
        INSERT INTO facilities VALUES ('LEGACY-PHC', 'Legacy PHC', 'phc', 22.75, 77.72, 'Old');
        INSERT INTO batches VALUES ('B-LEG-1', 'LEGACY-PHC', 'MED-02', 'LEG-01', 100, '2027-06-01', 8.0, 'Legacy Sup');
        INSERT INTO daily_consumption (facility_id, medicine_id, date, quantity_used, is_stockout)
            VALUES ('LEGACY-PHC', 'MED-02', '2026-12-10', 5, 0);
        INSERT INTO verifications VALUES ('LEGACY-PHC', 'MED-02', '2026-12-17');
        """
    )
    conn.commit()
    conn.close()

    # Run migration & start app
    init_db(db_file)
    app = create_app(db_path=db_file)
    client = TestClient(app)

    # Verify legacy rows all got workspace='demo'
    c = get_connection(db_file)
    try:
        assert c.execute("SELECT workspace FROM facilities WHERE id = 'LEGACY-PHC'").fetchone()["workspace"] == "demo"
        assert c.execute("SELECT workspace FROM batches WHERE id = 'B-LEG-1'").fetchone()["workspace"] == "demo"
        assert (
            c.execute("SELECT workspace FROM daily_consumption WHERE facility_id = 'LEGACY-PHC'").fetchone()["workspace"]
            == "demo"
        )
        assert (
            c.execute("SELECT workspace FROM verifications WHERE facility_id = 'LEGACY-PHC'").fetchone()["workspace"]
            == "demo"
        )
    finally:
        c.close()

    # Verify live workspace was initialized with ONLY the 2 env-named PHCs and 0 batches
    officer_hdrs = _login(client, "Officer", "9999")
    live_dash = client.get("/api/dashboard?surge_level=0", headers=officer_hdrs).json()
    assert live_dash["workspace"] == "live"
    assert [f["name"] for f in live_dash["facilities"]] == ["PHC Alpha", "PHC Beta"]
    assert live_dash["summary"]["total_batches"] == 0

    # Verify Postgres DDL includes workspace columns across all required tables
    pg_ddl = "\n".join(_schema_statements(use_postgres=True))
    for table in ("facilities", "batches", "daily_consumption", "transfers", "supplier_claims", "audit_logs", "impact_snapshots"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in pg_ddl
    assert pg_ddl.count("workspace TEXT NOT NULL") >= 9


def test_demo_no_login_and_live_auth_with_rate_limit(tmp_path: Path, monkeypatch):
    """Demo works without login; Live requires PIN auth and rate-limits failed attempts."""
    monkeypatch.setenv("PHC1_PIN", "1357")
    monkeypatch.setenv("LOGIN_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("LOGIN_LOCKOUT_SECONDS", "60")

    app = create_app(db_path=tmp_path / "auth.db")
    client = TestClient(app)

    # Demo works with no login
    demo_dash = client.get("/api/dashboard?surge_level=0")
    assert demo_dash.status_code == 200
    assert demo_dash.json()["sample_data"] is True
    assert demo_dash.json()["summary"]["total_phcs"] == 10

    # Live blocks unauthenticated requests and tampered tokens
    assert client.get("/api/dashboard?surge_level=0", headers={"X-Workspace": "live"}).status_code == 401
    assert (
        client.get(
            "/api/dashboard?surge_level=0",
            headers={"X-Workspace": "live", "Authorization": "Bearer fake.token"},
        ).status_code
        == 401
    )

    # Rate limit after 3 failed PIN attempts
    r1 = client.post("/api/live/login", json={"account": "PHC1", "pin": "0000"})
    assert r1.status_code == 401
    r2 = client.post("/api/live/login", json={"account": "PHC1", "pin": "0000"})
    assert r2.status_code == 401
    r3 = client.post("/api/live/login", json={"account": "PHC1", "pin": "0000"})
    assert r3.status_code == 429
    # Even the right PIN is blocked while locked out
    r4 = client.post("/api/live/login", json={"account": "PHC1", "pin": "1357"})
    assert r4.status_code == 429

    # Another account (Officer) still works
    off = _login(client, "Officer", "9999")
    assert client.get("/api/live/me", headers=off).json()["role"] == "officer"


def test_cross_workspace_isolation_even_under_50km(tmp_path: Path, monkeypatch):
    """Transfers, demand, shortages, claims, and impact NEVER cross workspaces even at 0 km distance."""
    monkeypatch.setenv("PHC1_NAME", "Live PHC One")
    monkeypatch.setenv("PHC2_NAME", "Live PHC Two")
    monkeypatch.setenv("PHC1_PIN", "1111")
    monkeypatch.setenv("PHC2_PIN", "2222")
    monkeypatch.setenv("OFFICER_PIN", "9999")

    app = create_app(db_path=tmp_path / "isolation.db")
    client = TestClient(app)

    officer_hdrs = _login(client, "Officer", "9999")
    phc1_hdrs = _login(client, "PHC1", "1111")

    # Place LIVE-PHC-1 right on top of Demo WH-01 & Demo PHC-01 (0 km apart!)
    upd = client.patch(
        f"/api/live/facilities/{LIVE_PHC1_ID}",
        json={"name": "Live PHC One", "lat": 22.750, "lon": 77.720, "block": "SameSpot"},
        headers=officer_hdrs,
    )
    assert upd.status_code == 200

    # Give LIVE-PHC-1 a severe ORS shortage (30 units, estimated 10/day -> 3 days cover)
    exp = (date.today() + timedelta(days=180)).isoformat()
    add_res = client.post(
        "/api/stock/entry",
        json={
            "facility_id": LIVE_PHC1_ID,
            "medicine_id": "MED-02",
            "batch_code": "LIVE-ORS-SHORT",
            "quantity": 30,
            "expiry_date": exp,
        },
        headers=phc1_hdrs,
    )
    assert add_res.status_code == 200
    est_res = client.post(
        "/api/estimated-demand",
        json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-02", "estimated_daily_use": 10.0},
        headers=phc1_hdrs,
    )
    assert est_res.status_code == 200

    # Live transfers MUST be empty — must NOT pull from Demo WH-01 or Demo PHC-01 even at 0 km!
    live_transfers = client.get("/api/transfers?surge_level=0", headers=officer_hdrs).json()
    assert live_transfers["suggestions"] == []

    # Demo dashboard & transfers MUST NOT contain LIVE-PHC-1 or LIVE-PHC-2
    demo_dash = client.get("/api/dashboard?surge_level=0").json()
    demo_fac_ids = {f["id"] for f in demo_dash["facilities"]}
    assert LIVE_PHC1_ID not in demo_fac_ids
    assert LIVE_PHC2_ID not in demo_fac_ids

    demo_transfers = client.get("/api/transfers?surge_level=0").json()
    for s in demo_transfers["suggestions"]:
        assert s["source_facility_id"] not in (LIVE_PHC1_ID, LIVE_PHC2_ID)
        assert s["target_facility_id"] not in (LIVE_PHC1_ID, LIVE_PHC2_ID)

    # Live Officer cannot approve a transfer referencing a Demo batch
    demo_first = demo_transfers["suggestions"][0]
    cross_decide = client.post(
        "/api/transfers/decide",
        json={
            "batch_id": demo_first["batch_id"],
            "medicine_id": demo_first["medicine_id"],
            "source_facility_id": demo_first["source_facility_id"],
            "target_facility_id": LIVE_PHC1_ID,
            "quantity": 10,
            "distance_km": 0.0,
            "reason": "Cross workspace attempt",
            "transfer_type": "phc_to_phc",
            "action": "Approved",
        },
        headers=officer_hdrs,
    )
    assert cross_decide.status_code == 404

    # Live expiry/claims never shows Demo expired batches
    live_exp = client.get("/api/expiry-claims", headers=officer_hdrs).json()
    assert live_exp["claims"] == []
    assert live_exp["quarantine"] == []

    # Live impact reflects ONLY live shortage (1), never Demo's shortages
    live_imp = client.get("/api/impact?surge_level=0", headers=officer_hdrs).json()
    assert live_imp["before"]["shortage_count"] == 1
    assert live_imp["has_estimated_demand"] is True


def test_reset_demo_never_touches_live_and_restart_never_reseeds_live(tmp_path: Path, monkeypatch):
    """Reset demo data and app restart affect ONLY demo and never modify/duplicate live rows."""
    monkeypatch.setenv("PHC1_NAME", "Initial PHC 1")
    monkeypatch.setenv("PHC2_NAME", "Initial PHC 2")
    monkeypatch.setenv("PHC1_PIN", "1111")
    monkeypatch.setenv("OFFICER_PIN", "9999")

    db_file = tmp_path / "persist.db"
    app1 = create_app(db_path=db_file)
    client1 = TestClient(app1)

    officer_hdrs = _login(client1, "Officer", "9999")
    phc1_hdrs = _login(client1, "PHC1", "1111")

    # Customize Live PHC1 name, set manual distance, add live stock + estimate + consumption
    assert (
        client1.patch(
            f"/api/live/facilities/{LIVE_PHC1_ID}",
            json={"name": "PHC Custom Pilot", "lat": 26.82, "lon": 75.79, "block": "Block A"},
            headers=officer_hdrs,
        ).status_code
        == 200
    )
    assert client1.put("/api/live/distance", json={"manual_distance_km": 19.5}, headers=officer_hdrs).status_code == 200

    exp_future = (date.today() + timedelta(days=120)).isoformat()
    exp_past = (date.today() - timedelta(days=5)).isoformat()
    b1 = client1.post(
        "/api/stock/entry",
        json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-01", "batch_code": "LIVE-KEEP-1", "quantity": 250, "expiry_date": exp_future},
        headers=phc1_hdrs,
    )
    assert b1.status_code == 200
    b2 = client1.post(
        "/api/stock/entry",
        json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-02", "batch_code": "LIVE-EXP-1", "quantity": 20, "expiry_date": exp_past},
        headers=phc1_hdrs,
    )
    assert b2.status_code == 200
    assert (
        client1.patch(f"/api/claims/{b2.json()['batch_id']}", json={"status": "Raised"}, headers=phc1_hdrs).status_code
        == 200
    )
    assert (
        client1.post(
            "/api/estimated-demand",
            json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-01", "estimated_daily_use": 15.0},
            headers=phc1_hdrs,
        ).status_code
        == 200
    )
    assert (
        client1.post(
            "/api/consumption/entry",
            json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-01", "date": date.today().isoformat(), "quantity_used": 14, "is_stockout": False},
            headers=phc1_hdrs,
        ).status_code
        == 200
    )

    # Calling /api/demo/reset with X-Workspace: live is forbidden
    assert client1.post("/api/demo/reset", headers=officer_hdrs).status_code == 403

    # Reset demo workspace via both endpoints
    assert client1.post("/api/demo/reset").status_code == 200
    assert client1.post("/api/reset-sample-data").status_code == 200

    # Simulate restart with different env var names — live must NOT reseed, overwrite, or duplicate!
    monkeypatch.setenv("PHC1_NAME", "Should Not Overwrite")
    monkeypatch.setenv("PHC2_NAME", "Should Not Overwrite 2")
    app2 = create_app(db_path=db_file)
    with TestClient(app2) as client2:
        officer_hdrs2 = _login(client2, "Officer", "9999")
        live_dash = client2.get("/api/dashboard?surge_level=0", headers=officer_hdrs2).json()
        assert len(live_dash["facilities"]) == 2
        phc1 = next(f for f in live_dash["facilities"] if f["id"] == LIVE_PHC1_ID)
        assert phc1["name"] == "PHC Custom Pilot"
        assert live_dash["manual_distance_km"] == 19.5
        pcm = next(m for m in phc1["medicines"] if m["medicine_id"] == "MED-01")
        assert pcm["usable_stock"] == 250
        assert pcm["estimated_daily_use"] == 15.0
        assert pcm["real_consumption_days"] == 1

        live_claims = client2.get("/api/expiry-claims", headers=officer_hdrs2).json()
        assert len(live_claims["claims"]) == 1
        assert live_claims["claims"][0]["claim_status"] == "Raised"


def test_role_permissions_manual_distance_and_audit_log(tmp_path: Path, monkeypatch):
    """Verify PHC1/PHC2/Officer permissions, manual distance control, transfer flow, and audit log."""
    monkeypatch.setenv("PHC1_NAME", "PHC North")
    monkeypatch.setenv("PHC2_NAME", "PHC South")
    monkeypatch.setenv("PHC1_PIN", "1111")
    monkeypatch.setenv("PHC2_PIN", "2222")
    monkeypatch.setenv("OFFICER_PIN", "9999")

    app = create_app(db_path=tmp_path / "roles.db")
    client = TestClient(app)

    phc1_hdrs = _login(client, "PHC1", "1111")
    phc2_hdrs = _login(client, "PHC2", "2222")
    officer_hdrs = _login(client, "Officer", "9999")

    # PHC1 sees only LIVE-PHC-1; PHC2 sees only LIVE-PHC-2; Officer sees both
    assert [f["id"] for f in client.get("/api/dashboard?surge_level=0", headers=phc1_hdrs).json()["facilities"]] == [LIVE_PHC1_ID]
    assert [f["id"] for f in client.get("/api/dashboard?surge_level=0", headers=phc2_hdrs).json()["facilities"]] == [LIVE_PHC2_ID]
    assert [f["id"] for f in client.get("/api/dashboard?surge_level=0", headers=officer_hdrs).json()["facilities"]] == [
        LIVE_PHC1_ID,
        LIVE_PHC2_ID,
    ]

    # PHC1 cannot write to PHC2, edit facilities, set distance, or view audit logs
    exp60 = (date.today() + timedelta(days=60)).isoformat()
    exp300 = (date.today() + timedelta(days=300)).isoformat()
    assert (
        client.post(
            "/api/stock/entry",
            json={"facility_id": LIVE_PHC2_ID, "medicine_id": "MED-02", "batch_code": "BAD", "quantity": 10, "expiry_date": exp60},
            headers=phc1_hdrs,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/estimated-demand",
            json={"facility_id": LIVE_PHC2_ID, "medicine_id": "MED-02", "estimated_daily_use": 5},
            headers=phc1_hdrs,
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/live/facilities/{LIVE_PHC1_ID}",
            json={"name": "Hack", "lat": 22.0, "lon": 77.0, "block": ""},
            headers=phc1_hdrs,
        ).status_code
        == 403
    )
    assert client.put("/api/live/distance", json={"manual_distance_km": 10.0}, headers=phc1_hdrs).status_code == 403
    assert client.get("/api/audit-logs", headers=phc1_hdrs).status_code == 403
    assert client.get("/api/audit-logs", headers=phc2_hdrs).status_code == 403

    # Set up classic PHC1 surplus (500 ORS @ 60d, 3/day) -> PHC2 shortage (40 ORS @ 300d, 10/day)
    assert (
        client.post(
            "/api/stock/entry",
            json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-02", "batch_code": "P1-ORS", "quantity": 500, "expiry_date": exp60},
            headers=phc1_hdrs,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/estimated-demand",
            json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-02", "estimated_daily_use": 3.0},
            headers=phc1_hdrs,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/stock/entry",
            json={"facility_id": LIVE_PHC2_ID, "medicine_id": "MED-02", "batch_code": "P2-ORS", "quantity": 40, "expiry_date": exp300},
            headers=phc2_hdrs,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/estimated-demand",
            json={"facility_id": LIVE_PHC2_ID, "medicine_id": "MED-02", "estimated_daily_use": 10.0},
            headers=phc2_hdrs,
        ).status_code
        == 200
    )

    # Officer sets manual distance to 65 km (>50 km) -> engine suggests 0 transfers
    assert client.put("/api/live/distance", json={"manual_distance_km": 65.0}, headers=officer_hdrs).status_code == 200
    assert client.get("/api/transfers?surge_level=0", headers=officer_hdrs).json()["suggestions"] == []

    # Officer sets manual distance to 18 km (<=50 km) -> engine suggests moving 320 ORS at 18.0 km!
    assert client.put("/api/live/distance", json={"manual_distance_km": 18.0}, headers=officer_hdrs).status_code == 200
    suggs = client.get("/api/transfers?surge_level=0", headers=officer_hdrs).json()["suggestions"]
    assert len(suggs) == 1
    s = suggs[0]
    assert s["quantity"] == 320
    assert s["distance_km"] == 18.0
    assert s["is_estimated"] is True

    # PHC1 and PHC2 CANNOT approve transfers (403); Officer CAN approve
    decide_payload = {
        "batch_id": s["batch_id"],
        "medicine_id": s["medicine_id"],
        "source_facility_id": s["source_facility_id"],
        "target_facility_id": s["target_facility_id"],
        "quantity": s["quantity"],
        "distance_km": s["distance_km"],
        "reason": s["reason"],
        "transfer_type": s["transfer_type"],
        "action": "Approved",
    }
    assert client.post("/api/transfers/decide", json=decide_payload, headers=phc1_hdrs).status_code == 403
    assert client.post("/api/transfers/decide", json=decide_payload, headers=phc2_hdrs).status_code == 403
    approved = client.post("/api/transfers/decide", json=decide_payload, headers=officer_hdrs)
    assert approved.status_code == 200
    tid = approved.json()["id"]

    # PHC2 (receiver) cannot mark Dispatched; PHC1 (sender) CAN mark Dispatched
    assert client.post(f"/api/transfers/{tid}/status", json={"status": "Dispatched"}, headers=phc2_hdrs).status_code == 403
    assert client.post(f"/api/transfers/{tid}/status", json={"status": "Dispatched"}, headers=phc1_hdrs).status_code == 200

    # PHC1 (sender) cannot mark Received; PHC2 (receiver) CAN mark Received
    assert client.post(f"/api/transfers/{tid}/status", json={"status": "Received"}, headers=phc1_hdrs).status_code == 403
    assert client.post(f"/api/transfers/{tid}/status", json={"status": "Received"}, headers=phc2_hdrs).status_code == 200

    # Officer views audit log and sees key actions with who/what/when
    logs_res = client.get("/api/audit-logs", headers=officer_hdrs)
    assert logs_res.status_code == 200
    actions = {entry["action"] for entry in logs_res.json()["logs"]}
    assert {"login", "add_stock", "set_estimated_demand", "update_distance", "approve_transfer", "transfer_dispatched", "transfer_received"}.issubset(
        actions
    )


def test_live_cold_start_estimated_to_14_day_real_transition(tmp_path: Path, monkeypatch):
    """Live uses estimated daily use (labeled Estimated) until 14 real consumption days exist, then switches."""
    monkeypatch.setenv("PHC1_PIN", "1111")
    app = create_app(db_path=tmp_path / "coldstart.db")
    client = TestClient(app)
    phc1_hdrs = _login(client, "PHC1", "1111")

    today = date.today()
    exp = (today + timedelta(days=200)).isoformat()
    # Add stock WITHOUT unit_price (optional)
    r = client.post(
        "/api/stock/entry",
        json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-02", "batch_code": "CS-01", "quantity": 100, "expiry_date": exp},
        headers=phc1_hdrs,
    )
    assert r.status_code == 200

    # Set estimated daily use = 10/day
    assert (
        client.post(
            "/api/estimated-demand",
            json={"facility_id": LIVE_PHC1_ID, "medicine_id": "MED-02", "estimated_daily_use": 10.0},
            headers=phc1_hdrs,
        ).status_code
        == 200
    )

    def get_ors():
        d = client.get("/api/dashboard?surge_level=0", headers=phc1_hdrs).json()
        return next(m for m in d["facilities"][0]["medicines"] if m["medicine_id"] == "MED-02")

    ors0 = get_ors()
    assert ors0["baseline_demand"] == 10.0
    assert ors0["is_estimated"] is True
    assert ors0["demand_source"] == "estimated"
    assert ors0["real_consumption_days"] == 0

    # Log 13 real non-stockout days of 20/day -> still <14 days -> stays Estimated (10/day)
    for d_off in range(1, 14):
        res = client.post(
            "/api/consumption/entry",
            json={
                "facility_id": LIVE_PHC1_ID,
                "medicine_id": "MED-02",
                "date": (today - timedelta(days=d_off)).isoformat(),
                "quantity_used": 20,
                "is_stockout": False,
            },
            headers=phc1_hdrs,
        )
        assert res.status_code == 200

    ors13 = get_ors()
    assert ors13["real_consumption_days"] == 13
    assert ors13["baseline_demand"] == 10.0
    assert ors13["is_estimated"] is True

    # Log the 14th real non-stockout day of 20/day -> switches automatically to Real (20/day)!
    res14 = client.post(
        "/api/consumption/entry",
        json={
            "facility_id": LIVE_PHC1_ID,
            "medicine_id": "MED-02",
            "date": (today - timedelta(days=14)).isoformat(),
            "quantity_used": 20,
            "is_stockout": False,
        },
        headers=phc1_hdrs,
    )
    assert res14.status_code == 200

    ors14 = get_ors()
    assert ors14["real_consumption_days"] == 14
    assert ors14["baseline_demand"] == 20.0
    assert ors14["is_estimated"] is False
    assert ors14["demand_source"] == "real"
