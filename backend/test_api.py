"""
End-to-end FastAPI endpoint tests for DawaSetu using an isolated temporary SQLite database.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_dawasetu.db"
    app = create_app(db_path=db_file)
    return TestClient(app)


def test_dashboard_and_surge_slider(tmp_path: Path):
    client = _make_client(tmp_path)

    r0 = client.get("/api/dashboard?surge_level=0")
    assert r0.status_code == 200
    d0 = r0.json()
    assert d0["sample_data"] is True
    assert d0["summary"]["total_phcs"] == 10
    assert d0["summary"]["red_phcs"] >= 1
    assert d0["summary"]["orange_phcs"] >= 1
    assert d0["summary"]["green_phcs"] >= 1
    assert d0["summary"]["quarantined_units"] > 0

    r1 = client.get("/api/dashboard?surge_level=1")
    assert r1.status_code == 200
    d1 = r1.json()
    # Under surge=1.0, shortages should be >= shortages at surge=0.0
    assert d1["summary"]["shortage_count"] >= d0["summary"]["shortage_count"]


def test_transfer_lifecycle_needs_count_and_impact(tmp_path: Path):
    client = _make_client(tmp_path)

    # 1. Fetch suggestions
    res = client.get("/api/transfers?surge_level=0").json()
    suggestions = res["suggestions"]
    assert len(suggestions) > 0

    # 2. Verify that a 'needs_count' suggestion is blocked from approval until verified
    stale_sugg = next(s for s in suggestions if s["needs_count"] is True)
    blocked = client.post(
        "/api/transfers/decide",
        json={
            "batch_id": stale_sugg["batch_id"],
            "medicine_id": stale_sugg["medicine_id"],
            "source_facility_id": stale_sugg["source_facility_id"],
            "target_facility_id": stale_sugg["target_facility_id"],
            "quantity": stale_sugg["quantity"],
            "distance_km": stale_sugg["distance_km"],
            "reason": stale_sugg["reason"],
            "transfer_type": stale_sugg["transfer_type"],
            "action": "Approved",
        },
    )
    assert blocked.status_code == 400
    assert "Needs count" in blocked.json()["detail"]

    # Confirm count for both source & target PHCs -> now approval succeeds
    client.post("/api/stock/verify", json={"facility_id": stale_sugg["source_facility_id"]})
    client.post("/api/stock/verify", json={"facility_id": stale_sugg["target_facility_id"]})

    # 3. Approve a verified suggestion -> reserves units & updates Impact
    approved_res = client.post(
        "/api/transfers/decide",
        json={
            "batch_id": stale_sugg["batch_id"],
            "medicine_id": stale_sugg["medicine_id"],
            "source_facility_id": stale_sugg["source_facility_id"],
            "target_facility_id": stale_sugg["target_facility_id"],
            "quantity": stale_sugg["quantity"],
            "distance_km": stale_sugg["distance_km"],
            "reason": stale_sugg["reason"],
            "transfer_type": stale_sugg["transfer_type"],
            "action": "Approved",
        },
    )
    assert approved_res.status_code == 200
    tid = approved_res.json()["id"]

    # Impact after approval must show improvement over before
    impact = client.get("/api/impact?surge_level=0").json()
    assert impact["is_projected"] is True
    assert impact["after_approvals"]["units_at_expiry_risk"] < impact["before"]["units_at_expiry_risk"]

    # 4. Dispatch (deducts from source) -> Receive (adds to target)
    disp = client.post(f"/api/transfers/{tid}/status", json={"status": "Dispatched"})
    assert disp.status_code == 200
    assert disp.json()["status"] == "Dispatched"

    recv = client.post(f"/api/transfers/{tid}/status", json={"status": "Received"})
    assert recv.status_code == 200
    assert recv.json()["status"] == "Received"

    # Impact still reflects the improvement even after receipt
    impact_after_recv = client.get("/api/impact?surge_level=0").json()
    assert impact_after_recv["after_approvals"]["units_at_expiry_risk"] < impact_after_recv["before"]["units_at_expiry_risk"]


def test_stock_entry_and_csv_upload(tmp_path: Path):
    client = _make_client(tmp_path)

    # Manual entry
    exp = (date.today() + timedelta(days=200)).isoformat()
    r = client.post(
        "/api/stock/entry",
        json={
            "facility_id": "PHC-02",
            "medicine_id": "MED-02",
            "batch_code": "MAN-001",
            "quantity": 100,
            "expiry_date": exp,
            "supplier_name": "MedLife Pharma Pvt Ltd",
        },
    )
    assert r.status_code == 200
    assert r.json()["batch_id"].startswith("B-MAN-")

    # Download sample CSV and upload it right back
    csv_resp = client.get("/api/stock/sample-csv")
    assert csv_resp.status_code == 200
    assert "facility_id,medicine_name" in csv_resp.text

    upload_resp = client.post(
        "/api/stock/upload-csv",
        files={"file": ("sample.csv", csv_resp.content, "text/csv")},
    )
    assert upload_resp.status_code == 200
    body = upload_resp.json()
    assert body["inserted"] == 4
    assert body["errors"] == []


def test_expiry_quarantine_and_supplier_claims(tmp_path: Path):
    client = _make_client(tmp_path)

    res = client.get("/api/expiry-claims")
    assert res.status_code == 200
    data = res.json()
    assert data["summary"]["quarantine_count"] >= 5
    assert len(data["claims"]) > 0

    first_claim = data["claims"][0]
    upd = client.patch(f"/api/claims/{first_claim['batch_id']}", json={"status": "Raised"})
    assert upd.status_code == 200
    assert upd.json()["claim_status"] == "Raised"

    upd2 = client.patch(f"/api/claims/{first_claim['batch_id']}", json={"status": "Replaced"})
    assert upd2.status_code == 200
    assert upd2.json()["claim_status"] == "Replaced"


def test_live_district_mode_facilities_and_consumption_import(tmp_path: Path):
    """Verify real-world onboarding: switch to Live Mode, import Jaipur PHCs, stock & daily consumption."""
    client = _make_client(tmp_path)

    # 1. Switch to Live District Mode (clears sample data)
    res = client.post("/api/mode/start-live", json={"district_name": "Jaipur District"})
    assert res.status_code == 200
    assert res.json()["data_mode"] == "live"

    dash_empty = client.get("/api/dashboard?surge_level=0").json()
    assert dash_empty["sample_data"] is False
    assert dash_empty["district_name"] == "Jaipur District"
    assert dash_empty["summary"]["total_phcs"] == 0

    # 2. Download & upload real Jaipur facilities template CSV
    fac_csv = client.get("/api/facilities/sample-csv")
    assert fac_csv.status_code == 200
    up_fac = client.post(
        "/api/facilities/upload-csv",
        files={"file": ("jaipur_phcs.csv", fac_csv.content, "text/csv")},
    )
    assert up_fac.status_code == 200
    assert up_fac.json()["inserted"] == 5  # 1 warehouse + 4 PHCs

    # 3. Log manual daily consumption + stockout day for JPR-PHC-01
    today = date.today()
    for d_off, qty, so in [(1, 10, False), (2, 10, False), (3, 0, True)]:
        c_res = client.post(
            "/api/consumption/entry",
            json={
                "facility_id": "JPR-PHC-01",
                "medicine_id": "MED-02",
                "date": (today - timedelta(days=d_off)).isoformat(),
                "quantity_used": qty,
                "is_stockout": so,
            },
        )
        assert c_res.status_code == 200

    # 4. Add a small ORS batch at JPR-PHC-01 -> verify dashboard auto-centers on Jaipur & detects shortage
    exp = (today + timedelta(days=180)).isoformat()
    client.post(
        "/api/stock/entry",
        json={
            "facility_id": "JPR-PHC-01",
            "medicine_id": "MED-02",
            "batch_code": "JPR-ORS-1",
            "quantity": 40,
            "expiry_date": exp,
            "supplier_name": "RMSCL Rajasthan",
        },
    )

    dash_live = client.get("/api/dashboard?surge_level=0").json()
    assert dash_live["sample_data"] is False
    assert dash_live["summary"]["total_phcs"] == 4
    # Center automatically moved to Jaipur (~26.9N, ~75.8E)
    assert 26.5 < dash_live["center"]["lat"] < 27.5
    assert 75.0 < dash_live["center"]["lon"] < 76.5
    sanganer = next(f for f in dash_live["facilities"] if f["id"] == "JPR-PHC-01")
    ors = next(m for m in sanganer["medicines"] if m["medicine_id"] == "MED-02")
    assert ors["baseline_demand"] == 10.0  # stockout day excluded!
    assert ors["is_shortage"] is True      # 40 / 10 = 4 days < 14 days

    # 5. Reset back to sample data restores sample_data = True
    reset = client.post("/api/reset-sample-data")
    assert reset.status_code == 200
    health = client.get("/api/health").json()
    assert health["sample_data"] is True
    assert health["db_backend"] == "sqlite"


def test_postgres_adapter_and_schema_generation():
    """Verify PostgreSQL schema generation and ? -> %s placeholder adaptation."""
    from database import PostgresConnectionWrapper, _schema_statements

    pg_stmts = _schema_statements(use_postgres=True)
    assert any("SERIAL PRIMARY KEY" in s for s in pg_stmts)
    assert all("AUTOINCREMENT" not in s for s in pg_stmts)
    assert (
        PostgresConnectionWrapper._adapt_sql("SELECT * FROM batches WHERE id = ? AND quantity >= ?")
        == "SELECT * FROM batches WHERE id = %s AND quantity >= %s"
    )


