"""
DawaSetu FastAPI Backend.

Connects SQLite storage (database.py) with the pure-Python logic module (engine.py).
Supports both:
- Local development (Vite proxies /api -> FastAPI :8000)
- Single-URL production deploy (FastAPI serves the built React app from frontend/dist alongside /api)
"""

from __future__ import annotations

import csv
import io
import os
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from database import (
    BACKEND_DIR,
    DEFAULT_DB_PATH,
    clear_db,
    get_connection,
    get_settings,
    init_db,
    is_postgres,
    load_config,
    set_setting,
)
from engine import (
    VALID_CLAIM_STATUSES,
    Batch,
    ConsumptionRecord,
    Facility,
    Medicine,
    PolicyConfig,
    TransferRecord,
    assess_network,
    build_effective_batches,
    classify_batch_expiry,
    compute_projected_impact,
    generate_suggestions,
    needs_stock_count,
    validate_transfer_transition,
)
from seed import seed_database


# ---------------------------------------------------------------------------
# Request Schemas (module-level so FastAPI resolves type annotations cleanly)
# ---------------------------------------------------------------------------

class TransferDecisionRequest(BaseModel):
    batch_id: str
    medicine_id: str
    source_facility_id: str
    target_facility_id: str
    quantity: int = Field(..., gt=0)
    distance_km: float = Field(..., ge=0)
    reason: str
    transfer_type: str  # "warehouse_to_phc" or "phc_to_phc"
    action: str = Field(..., pattern="^(Approved|Rejected)$")


class TransferStatusRequest(BaseModel):
    status: str = Field(..., pattern="^(Approved|Dispatched|Received|Rejected)$")


class VerifyStockRequest(BaseModel):
    facility_id: str
    medicine_id: str | None = None


class StockEntryRequest(BaseModel):
    facility_id: str
    medicine_id: str
    batch_code: str = Field(..., min_length=1)
    quantity: int = Field(..., ge=0)
    expiry_date: str  # YYYY-MM-DD
    unit_price: float | None = Field(default=None, ge=0)
    supplier_name: str = Field(..., min_length=1)
    confirm_count: bool = True


class ClaimUpdateRequest(BaseModel):
    status: str


class StartLiveModeRequest(BaseModel):
    district_name: str = Field(..., min_length=2, max_length=120)


class FacilityUpsertRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=40)
    name: str = Field(..., min_length=2, max_length=120)
    type: str = Field(..., pattern="^(warehouse|phc)$")
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    block: str = ""


class ConsumptionEntryRequest(BaseModel):
    facility_id: str
    medicine_id: str
    date: str  # YYYY-MM-DD
    quantity_used: int = Field(..., ge=0)
    is_stockout: bool = False


def _resolve_static_dir() -> Path | None:
    """Locate built Vite frontend assets for single-URL production deployment."""
    env_dir = os.environ.get("DAWASETU_STATIC_DIR", "").strip()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(BACKEND_DIR.parent / "frontend" / "dist")
    candidates.append(BACKEND_DIR / "static")
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return None


def _get_allowed_origins() -> list[str]:
    """Parse comma-separated ALLOWED_ORIGINS env var, defaulting to http://localhost:5173."""
    raw = os.environ.get("ALLOWED_ORIGINS", "http://localhost:5173")
    origins = [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
    return origins or ["http://localhost:5173"]


def _ensure_db_seeded(db_path: Path) -> None:
    """Create tables if missing and auto-seed sample data when the database is empty."""
    init_db(db_path)
    auto_seed = os.environ.get("DAWASETU_AUTO_SEED", "true").lower() != "false"
    if not auto_seed:
        return

    needs_seed = False
    conn = get_connection(db_path)
    try:
        settings = get_settings(conn)
        if settings.get("data_mode") != "live":
            fac_count = conn.execute("SELECT COUNT(*) AS cnt FROM facilities").fetchone()["cnt"]
            med_count = conn.execute("SELECT COUNT(*) AS cnt FROM medicines").fetchone()["cnt"]
            batch_count = conn.execute("SELECT COUNT(*) AS cnt FROM batches").fetchone()["cnt"]
            needs_seed = fac_count == 0 or med_count == 0 or batch_count == 0
    finally:
        conn.close()

    if needs_seed:
        seed_database(db_path)


def create_app(db_path: Path = DEFAULT_DB_PATH, static_dir: Path | None = None) -> FastAPI:
    """App factory so tests can inject an isolated temporary SQLite database."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _ensure_db_seeded(db_path)
        yield

    app = FastAPI(
        title="DawaSetu API",
        description="District medicine demand, expiry risk, and redistribution web app.",
        version="0.2.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_get_allowed_origins(),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    config = load_config()
    policy = PolicyConfig.from_dict(config)

    # Ensure database and seed exist immediately on app creation as well as lifespan startup
    _ensure_db_seeded(db_path)

    # -----------------------------------------------------------------------
    # Helper: Load full network snapshot + app mode from SQLite
    # -----------------------------------------------------------------------

    def load_network():
        conn = get_connection(db_path)
        try:
            settings = get_settings(conn)
            data_mode = settings.get("data_mode", "sample")
            district_name = settings.get("district_name", config["district_name"])

            facilities = [
                Facility(
                    id=r["id"],
                    name=r["name"],
                    type=r["type"],
                    lat=r["lat"],
                    lon=r["lon"],
                    block=r["block"],
                )
                for r in conn.execute("SELECT * FROM facilities ORDER BY id")
            ]
            medicines = [
                Medicine(
                    id=r["id"],
                    name=r["name"],
                    unit=r["unit"],
                    default_unit_price=r["default_unit_price"],
                    surge_sensitivity=r["surge_sensitivity"],
                )
                for r in conn.execute("SELECT * FROM medicines ORDER BY id")
            ]
            batches = [
                Batch(
                    id=r["id"],
                    facility_id=r["facility_id"],
                    medicine_id=r["medicine_id"],
                    batch_code=r["batch_code"],
                    quantity=r["quantity"],
                    expiry_date=date.fromisoformat(r["expiry_date"]),
                    unit_price=r["unit_price"],
                    supplier_name=r["supplier_name"],
                )
                for r in conn.execute("SELECT * FROM batches ORDER BY expiry_date, id")
            ]
            consumption = [
                ConsumptionRecord(
                    facility_id=r["facility_id"],
                    medicine_id=r["medicine_id"],
                    date=date.fromisoformat(r["date"]),
                    quantity_used=r["quantity_used"],
                    is_stockout=bool(r["is_stockout"]),
                )
                for r in conn.execute("SELECT * FROM daily_consumption")
            ]
            verifications = {
                (r["facility_id"], r["medicine_id"]): date.fromisoformat(r["last_verified"])
                for r in conn.execute("SELECT * FROM verifications")
            }

            batch_map = {b.id: b for b in batches}
            transfers = []
            transfer_rows = conn.execute("SELECT * FROM transfers ORDER BY id DESC").fetchall()
            for r in transfer_rows:
                sb = batch_map.get(r["batch_id"])
                transfers.append(
                    TransferRecord(
                        id=r["id"],
                        batch_id=r["batch_id"],
                        medicine_id=r["medicine_id"],
                        source_facility_id=r["source_facility_id"],
                        target_facility_id=r["target_facility_id"],
                        quantity=r["quantity"],
                        status=r["status"],
                        expiry_date=sb.expiry_date if sb else None,
                        unit_price=sb.unit_price if sb else 0.0,
                        batch_code=sb.batch_code if sb else "",
                        supplier_name=sb.supplier_name if sb else "",
                    )
                )

            # Auto-center map on actual loaded facilities (e.g., centers on Jaipur when Jaipur PHCs are uploaded)
            if facilities:
                center = {
                    "lat": round(sum(f.lat for f in facilities) / len(facilities), 4),
                    "lon": round(sum(f.lon for f in facilities) / len(facilities), 4),
                }
            else:
                center = config["center"]

            return (
                facilities,
                medicines,
                batches,
                consumption,
                verifications,
                transfers,
                transfer_rows,
                data_mode,
                district_name,
                center,
            )
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Core Read & Health Endpoints
    # -----------------------------------------------------------------------

    @app.get("/health")
    def root_health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        _, _, _, _, _, _, _, data_mode, district_name, _ = load_network()
        return {
            "status": "ok",
            "db_backend": "postgres" if is_postgres(db_path) else "sqlite",
            "data_mode": data_mode,
            "sample_data": data_mode == "sample",
            "district_name": district_name,
        }

    @app.get("/api/meta")
    def get_meta() -> dict[str, Any]:
        facilities, medicines, _, _, _, _, _, data_mode, district_name, center = load_network()
        return {
            "data_mode": data_mode,
            "sample_data": data_mode == "sample",
            "district_name": district_name,
            "center": center,
            "thresholds": config["thresholds"],
            "facilities": [
                {"id": f.id, "name": f.name, "type": f.type, "lat": f.lat, "lon": f.lon, "block": f.block}
                for f in facilities
            ],
            "medicines": [
                {
                    "id": m.id,
                    "name": m.name,
                    "unit": m.unit,
                    "default_unit_price": m.default_unit_price,
                    "surge_sensitivity": m.surge_sensitivity,
                }
                for m in medicines
            ],
        }

    @app.get("/api/dashboard")
    def get_dashboard(surge_level: float = Query(0.0, ge=0.0, le=1.0)) -> dict[str, Any]:
        today = date.today()
        (
            facilities,
            medicines,
            batches,
            consumption,
            verifications,
            transfers,
            _,
            data_mode,
            district_name,
            center,
        ) = load_network()

        assessments = assess_network(
            facilities, medicines, batches, consumption, verifications, transfers, today, surge_level, policy
        )

        facility_cards = []
        red_count = 0
        orange_count = 0
        green_count = 0
        total_shortages = 0
        total_units_at_risk = 0
        total_value_at_risk = 0.0
        quarantined_units = 0
        needs_count_items = 0

        for fac in facilities:
            med_rows = []
            fac_shortages = 0
            fac_risk_units = 0
            fac_risk_value = 0.0
            fac_quarantined = 0
            fac_needs_count = 0

            for med in medicines:
                a = assessments[(fac.id, med.id)]
                if a.is_shortage:
                    fac_shortages += 1
                fac_risk_units += a.units_at_expiry_risk
                fac_risk_value += a.value_at_risk_inr
                fac_quarantined += a.quarantined_stock
                if a.needs_count:
                    fac_needs_count += 1

                med_rows.append(
                    {
                        "medicine_id": med.id,
                        "medicine_name": med.name,
                        "unit": med.unit,
                        "surge_sensitivity": med.surge_sensitivity,
                        "baseline_demand": a.baseline_demand,
                        "daily_demand": a.daily_demand,
                        "usable_stock": a.usable_stock,
                        "quarantined_stock": a.quarantined_stock,
                        "days_of_cover": a.days_of_cover,
                        "is_shortage": a.is_shortage,
                        "units_at_expiry_risk": a.units_at_expiry_risk,
                        "value_at_risk_inr": a.value_at_risk_inr,
                        "needs_count": a.needs_count,
                        "last_verified": a.last_verified.isoformat() if a.last_verified else None,
                    }
                )

            if fac.type == "warehouse":
                status = "warehouse"
            elif fac_shortages > 0:
                status = "red"
                red_count += 1
            elif fac_risk_units > 0:
                status = "orange"
                orange_count += 1
            else:
                status = "green"
                green_count += 1

            total_shortages += fac_shortages
            total_units_at_risk += fac_risk_units
            total_value_at_risk += fac_risk_value
            quarantined_units += fac_quarantined
            needs_count_items += fac_needs_count

            facility_cards.append(
                {
                    "id": fac.id,
                    "name": fac.name,
                    "type": fac.type,
                    "block": fac.block,
                    "lat": fac.lat,
                    "lon": fac.lon,
                    "status": status,
                    "shortage_count": fac_shortages,
                    "units_at_expiry_risk": fac_risk_units,
                    "value_at_risk_inr": round(fac_risk_value, 2),
                    "quarantined_stock": fac_quarantined,
                    "needs_count_items": fac_needs_count,
                    "medicines": med_rows,
                }
            )

        return {
            "data_mode": data_mode,
            "sample_data": data_mode == "sample",
            "district_name": district_name,
            "center": center,
            "surge_level": surge_level,
            "reference_date": today.isoformat(),
            "summary": {
                "total_phcs": sum(1 for f in facilities if f.type == "phc"),
                "red_phcs": red_count,
                "orange_phcs": orange_count,
                "green_phcs": green_count,
                "shortage_count": total_shortages,
                "units_at_expiry_risk": total_units_at_risk,
                "value_at_risk_inr": round(total_value_at_risk, 2),
                "quarantined_units": quarantined_units,
                "needs_count_items": needs_count_items,
            },
            "facilities": facility_cards,
        }

    # -----------------------------------------------------------------------
    # Transfers & Redistribution
    # -----------------------------------------------------------------------

    @app.get("/api/transfers")
    def get_transfers(surge_level: float = Query(0.0, ge=0.0, le=1.0)) -> dict[str, Any]:
        today = date.today()
        (
            facilities,
            medicines,
            batches,
            consumption,
            verifications,
            transfers,
            transfer_rows,
            data_mode,
            _,
            _,
        ) = load_network()
        fac_by_id = {f.id: f for f in facilities}
        med_by_id = {m.id: m for m in medicines}
        batch_by_id = {b.id: b for b in batches}

        rejected_keys = {
            (r["batch_id"], r["target_facility_id"])
            for r in transfer_rows
            if r["status"] == "Rejected"
        }

        raw_suggestions = generate_suggestions(
            facilities, medicines, batches, consumption, verifications, transfers, today, surge_level, policy
        )
        suggestions_out = []
        for s in raw_suggestions:
            if (s.batch_id, s.target_facility_id) in rejected_keys:
                continue
            suggestions_out.append(
                {
                    "batch_id": s.batch_id,
                    "batch_code": s.batch_code,
                    "medicine_id": s.medicine_id,
                    "medicine_name": s.medicine_name,
                    "unit": s.unit,
                    "source_facility_id": s.source_facility_id,
                    "source_facility_name": s.source_facility_name,
                    "target_facility_id": s.target_facility_id,
                    "target_facility_name": s.target_facility_name,
                    "quantity": s.quantity,
                    "distance_km": s.distance_km,
                    "days_to_expiry": s.days_to_expiry,
                    "transfer_type": s.transfer_type,
                    "reason": s.reason,
                    "needs_count": s.needs_count,
                    "needs_count_facilities": s.needs_count_facilities,
                    "unit_price": s.unit_price,
                    "value_inr": round(s.quantity * s.unit_price, 2),
                    "status": "Pending",
                }
            )

        history_out = []
        for r in transfer_rows:
            src = fac_by_id.get(r["source_facility_id"])
            tgt = fac_by_id.get(r["target_facility_id"])
            med = med_by_id.get(r["medicine_id"])
            sb = batch_by_id.get(r["batch_id"])
            dte = (sb.expiry_date - today).days if sb else None
            history_out.append(
                {
                    "id": r["id"],
                    "batch_id": r["batch_id"],
                    "batch_code": sb.batch_code if sb else r["batch_id"],
                    "medicine_id": r["medicine_id"],
                    "medicine_name": med.name if med else r["medicine_id"],
                    "unit": med.unit if med else "units",
                    "source_facility_id": r["source_facility_id"],
                    "source_facility_name": src.name if src else r["source_facility_id"],
                    "target_facility_id": r["target_facility_id"],
                    "target_facility_name": tgt.name if tgt else r["target_facility_id"],
                    "quantity": r["quantity"],
                    "distance_km": r["distance_km"],
                    "days_to_expiry": dte,
                    "transfer_type": r["transfer_type"],
                    "reason": r["reason"],
                    "status": r["status"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )

        return {
            "data_mode": data_mode,
            "sample_data": data_mode == "sample",
            "surge_level": surge_level,
            "suggestions": suggestions_out,
            "transfers": history_out,
        }

    @app.post("/api/transfers/decide")
    def decide_suggestion(req: TransferDecisionRequest) -> dict[str, Any]:
        """Approve (reserve units) or Reject a pending redistribution suggestion."""
        today = date.today()
        facilities, _, batches, _, verifications, transfers, _, _, _, _ = load_network()
        fac_by_id = {f.id: f for f in facilities}
        batch_by_id = {b.id: b for b in batches}

        if req.batch_id not in batch_by_id:
            raise HTTPException(status_code=404, detail="Source batch not found.")
        if req.source_facility_id not in fac_by_id or req.target_facility_id not in fac_by_id:
            raise HTTPException(status_code=404, detail="Source or target facility not found.")

        src_batch = batch_by_id[req.batch_id]
        if (src_batch.expiry_date - today).days <= 0:
            raise HTTPException(status_code=400, detail="Cannot transfer an expired/quarantined batch.")

        stale_facs = []
        for fid in (req.source_facility_id, req.target_facility_id):
            if fac_by_id[fid].type == "phc":
                if needs_stock_count(verifications.get((fid, req.medicine_id)), today, policy.verification_max_age_days):
                    stale_facs.append(fac_by_id[fid].name)

        ok, err = validate_transfer_transition("Pending", req.action, needs_count=len(stale_facs) > 0)
        if not ok:
            raise HTTPException(status_code=400, detail=f"{err} Unverified: {', '.join(stale_facs)}")

        if req.action == "Approved":
            _, available_by_batch = build_effective_batches(batches, transfers)
            avail = available_by_batch.get(req.batch_id, 0)
            if req.quantity > avail:
                raise HTTPException(
                    status_code=400,
                    detail=f"Only {avail} unreserved units left in batch {src_batch.batch_code}.",
                )

        now_iso = datetime.now().isoformat(timespec="seconds")
        conn = get_connection(db_path)
        try:
            cur = conn.execute(
                """
                INSERT INTO transfers (
                    batch_id, medicine_id, source_facility_id, target_facility_id,
                    quantity, distance_km, reason, transfer_type, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    req.batch_id,
                    req.medicine_id,
                    req.source_facility_id,
                    req.target_facility_id,
                    req.quantity,
                    req.distance_km,
                    req.reason,
                    req.transfer_type,
                    req.action,
                    now_iso,
                    now_iso,
                ),
            )
            tid = cur.fetchone()["id"]
            conn.commit()
            return {"id": tid, "status": req.action, "message": f"Transfer {req.action.lower()}."}
        finally:
            conn.close()

    @app.post("/api/transfers/{transfer_id}/status")
    def update_transfer_status(transfer_id: int, req: TransferStatusRequest) -> dict[str, Any]:
        """Advance transfer: Dispatched deducts from source; Received adds to receiver."""
        conn = get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Transfer not found.")

            ok, err = validate_transfer_transition(row["status"], req.status, needs_count=False)
            if not ok:
                raise HTTPException(status_code=400, detail=err)

            src_batch = conn.execute("SELECT * FROM batches WHERE id = ?", (row["batch_id"],)).fetchone()
            if not src_batch:
                raise HTTPException(status_code=404, detail="Source batch not found.")

            qty = row["quantity"]
            now_iso = datetime.now().isoformat(timespec="seconds")

            if req.status == "Dispatched":
                if src_batch["quantity"] < qty:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Source batch only has {src_batch['quantity']} units; cannot dispatch {qty}.",
                    )
                conn.execute(
                    "UPDATE batches SET quantity = quantity - ? WHERE id = ?",
                    (qty, row["batch_id"]),
                )

            elif req.status == "Received":
                existing = conn.execute(
                    """
                    SELECT id FROM batches
                    WHERE facility_id = ? AND medicine_id = ? AND batch_code = ?
                      AND expiry_date = ? AND supplier_name = ?
                    """,
                    (
                        row["target_facility_id"],
                        row["medicine_id"],
                        src_batch["batch_code"],
                        src_batch["expiry_date"],
                        src_batch["supplier_name"],
                    ),
                ).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE batches SET quantity = quantity + ? WHERE id = ?",
                        (qty, existing["id"]),
                    )
                else:
                    new_bid = f"B-RCV-{uuid.uuid4().hex[:6].upper()}"
                    conn.execute(
                        """
                        INSERT INTO batches (
                            id, facility_id, medicine_id, batch_code, quantity,
                            expiry_date, unit_price, supplier_name
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_bid,
                            row["target_facility_id"],
                            row["medicine_id"],
                            src_batch["batch_code"],
                            qty,
                            src_batch["expiry_date"],
                            src_batch["unit_price"],
                            src_batch["supplier_name"],
                        ),
                    )

            conn.execute(
                "UPDATE transfers SET status = ?, updated_at = ? WHERE id = ?",
                (req.status, now_iso, transfer_id),
            )
            conn.commit()
            return {"id": transfer_id, "status": req.status, "message": f"Transfer marked {req.status}."}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Stock Entry, Verification & Bulk CSV
    # -----------------------------------------------------------------------

    @app.post("/api/stock/verify")
    def verify_stock_count(req: VerifyStockRequest) -> dict[str, Any]:
        """Confirm physical stock count for a PHC (clears 'Needs count' lock)."""
        today_iso = date.today().isoformat()
        conn = get_connection(db_path)
        try:
            fac = conn.execute("SELECT id, name FROM facilities WHERE id = ?", (req.facility_id,)).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found.")

            meds = [req.medicine_id] if req.medicine_id else [r["id"] for r in conn.execute("SELECT id FROM medicines")]
            for mid in meds:
                conn.execute(
                    """
                    INSERT INTO verifications (facility_id, medicine_id, last_verified)
                    VALUES (?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id) DO UPDATE SET last_verified = excluded.last_verified
                    """,
                    (req.facility_id, mid, today_iso),
                )
            conn.commit()
            return {
                "facility_id": req.facility_id,
                "facility_name": fac["name"],
                "verified_medicines": len(meds),
                "last_verified": today_iso,
            }
        finally:
            conn.close()

    @app.post("/api/stock/entry")
    def create_stock_entry(req: StockEntryRequest) -> dict[str, Any]:
        """Add a stock batch via the mobile-friendly stock entry form."""
        try:
            date.fromisoformat(req.expiry_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="expiry_date must be YYYY-MM-DD.") from exc

        conn = get_connection(db_path)
        try:
            fac = conn.execute("SELECT id FROM facilities WHERE id = ?", (req.facility_id,)).fetchone()
            med = conn.execute(
                "SELECT id, default_unit_price FROM medicines WHERE id = ?", (req.medicine_id,)
            ).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found.")
            if not med:
                raise HTTPException(status_code=404, detail="Medicine not found.")

            price = req.unit_price if req.unit_price is not None else med["default_unit_price"]
            new_bid = f"B-MAN-{uuid.uuid4().hex[:6].upper()}"
            conn.execute(
                """
                INSERT INTO batches (
                    id, facility_id, medicine_id, batch_code, quantity,
                    expiry_date, unit_price, supplier_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_bid,
                    req.facility_id,
                    req.medicine_id,
                    req.batch_code.strip(),
                    req.quantity,
                    req.expiry_date,
                    price,
                    req.supplier_name.strip(),
                ),
            )
            if req.confirm_count:
                conn.execute(
                    """
                    INSERT INTO verifications (facility_id, medicine_id, last_verified)
                    VALUES (?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id) DO UPDATE SET last_verified = excluded.last_verified
                    """,
                    (req.facility_id, req.medicine_id, date.today().isoformat()),
                )
            conn.commit()
            return {"batch_id": new_bid, "message": "Stock batch recorded."}
        finally:
            conn.close()

    @app.get("/api/stock/sample-csv", response_class=PlainTextResponse)
    def download_sample_csv() -> PlainTextResponse:
        """Downloadable sample CSV template for bulk stock entry."""
        today = date.today()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["facility_id", "medicine_name", "batch_code", "quantity", "expiry_date", "unit_price", "supplier_name"]
        )
        writer.writerow(
            ["PHC-02", "ORS", "ORS-CSV-101", 120, (today + timedelta(days=180)).isoformat(), 8.0, "MedLife Pharma Pvt Ltd"]
        )
        writer.writerow(
            ["PHC-05", "Dengue NS1 kit", "DNS-CSV-102", 40, (today + timedelta(days=150)).isoformat(), 180.0, "Apex Diagnostics India"]
        )
        writer.writerow(
            ["WH-01", "IV fluid", "IVF-CSV-103", 200, (today + timedelta(days=40)).isoformat(), 48.0, "Bharat BioCare Ltd"]
        )
        writer.writerow(
            ["PHC-08", "Paracetamol 500mg", "PCM-CSV-104", 500, (today + timedelta(days=260)).isoformat(), 1.5, "JanAushadhi Generics"]
        )
        return PlainTextResponse(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="dawasetu_sample_stock.csv"'},
        )

    @app.post("/api/stock/upload-csv")
    async def upload_stock_csv(file: UploadFile = File(...)) -> dict[str, Any]:
        """Bulk import stock batches from an uploaded CSV file."""
        raw = await file.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded.") from exc

        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise HTTPException(status_code=400, detail="CSV file is empty or missing headers.")

        conn = get_connection(db_path)
        try:
            fac_lookup = {}
            for r in conn.execute("SELECT id, name FROM facilities"):
                fac_lookup[r["id"].strip().lower()] = r["id"]
                fac_lookup[r["name"].strip().lower()] = r["id"]

            med_lookup = {}
            med_prices = {}
            for r in conn.execute("SELECT id, name, default_unit_price FROM medicines"):
                med_lookup[r["id"].strip().lower()] = r["id"]
                med_lookup[r["name"].strip().lower()] = r["id"]
                med_prices[r["id"]] = r["default_unit_price"]

            inserted = 0
            errors: list[str] = []
            today_iso = date.today().isoformat()

            for line_no, row in enumerate(reader, start=2):
                norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                fac_raw = norm.get("facility_id") or norm.get("facility") or norm.get("facility_name", "")
                med_raw = norm.get("medicine_id") or norm.get("medicine_name") or norm.get("medicine", "")
                bcode = norm.get("batch_code") or f"CSV-{uuid.uuid4().hex[:5].upper()}"
                qty_raw = norm.get("quantity", "")
                exp_raw = norm.get("expiry_date", "")
                price_raw = norm.get("unit_price", "")
                supplier = norm.get("supplier_name") or norm.get("supplier") or "District Supplier"

                fid = fac_lookup.get(fac_raw.lower())
                mid = med_lookup.get(med_raw.lower())
                if not fid:
                    errors.append(f"Row {line_no}: unknown facility '{fac_raw}'")
                    continue
                if not mid:
                    errors.append(f"Row {line_no}: unknown medicine '{med_raw}'")
                    continue
                try:
                    qty = int(qty_raw)
                    if qty < 0:
                        raise ValueError("negative")
                except ValueError:
                    errors.append(f"Row {line_no}: invalid quantity '{qty_raw}'")
                    continue
                try:
                    date.fromisoformat(exp_raw)
                except ValueError:
                    errors.append(f"Row {line_no}: invalid expiry_date '{exp_raw}' (use YYYY-MM-DD)")
                    continue
                try:
                    price = float(price_raw) if price_raw else med_prices[mid]
                except ValueError:
                    errors.append(f"Row {line_no}: invalid unit_price '{price_raw}'")
                    continue

                new_bid = f"B-CSV-{uuid.uuid4().hex[:6].upper()}"
                conn.execute(
                    """
                    INSERT INTO batches (
                        id, facility_id, medicine_id, batch_code, quantity,
                        expiry_date, unit_price, supplier_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (new_bid, fid, mid, bcode, qty, exp_raw, price, supplier),
                )
                conn.execute(
                    """
                    INSERT INTO verifications (facility_id, medicine_id, last_verified)
                    VALUES (?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id) DO UPDATE SET last_verified = excluded.last_verified
                    """,
                    (fid, mid, today_iso),
                )
                inserted += 1

            conn.commit()
            return {"inserted": inserted, "errors": errors}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Real-World Mode: Facilities Setup & Daily Consumption Entry / CSV
    # -----------------------------------------------------------------------

    @app.post("/api/mode/start-live")
    def start_live_mode(req: StartLiveModeRequest) -> dict[str, Any]:
        """
        Clear synthetic sample records and switch DawaSetu into Live District Mode
        so a real district officer can upload real PHCs, stock batches, and daily consumption.
        """
        clear_db(db_path, keep_medicines=True)
        conn = get_connection(db_path)
        try:
            # Ensure default medicines exist even on an empty DB
            med_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM medicines").fetchone()["cnt"]
            if med_cnt == 0:
                conn.executemany(
                    "INSERT INTO medicines (id, name, unit, default_unit_price, surge_sensitivity) VALUES (?, ?, ?, ?, ?)",
                    [
                        (m["id"], m["name"], m["unit"], m["default_unit_price"], m["surge_sensitivity"])
                        for m in config["medicines"]
                    ],
                )
            set_setting(conn, "data_mode", "live")
            set_setting(conn, "district_name", req.district_name.strip())
            conn.commit()
            return {
                "data_mode": "live",
                "district_name": req.district_name.strip(),
                "message": f"Switched to Live District Mode for {req.district_name.strip()}. Upload your warehouse & PHCs next.",
            }
        finally:
            conn.close()

    @app.post("/api/facilities")
    def upsert_facility(req: FacilityUpsertRequest) -> dict[str, Any]:
        """Add or update a District Warehouse or PHC."""
        conn = get_connection(db_path)
        try:
            fid = req.id.strip().upper()
            conn.execute(
                """
                INSERT INTO facilities (id, name, type, lat, lon, block)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    type = excluded.type,
                    lat = excluded.lat,
                    lon = excluded.lon,
                    block = excluded.block
                """,
                (fid, req.name.strip(), req.type, req.lat, req.lon, req.block.strip()),
            )
            conn.commit()
            return {"id": fid, "message": f"Saved {req.name.strip()} ({fid})."}
        finally:
            conn.close()

    @app.get("/api/facilities/sample-csv", response_class=PlainTextResponse)
    def download_facilities_sample_csv() -> PlainTextResponse:
        """Downloadable template CSV for importing real district Warehouse & PHCs."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "name", "type", "lat", "lon", "block"])
        writer.writerow(["JPR-WH-01", "District Drug Warehouse - Jaipur", "warehouse", 26.9124, 75.7873, "Jaipur HQ"])
        writer.writerow(["JPR-PHC-01", "PHC Sanganer", "phc", 26.8205, 75.7924, "Sanganer"])
        writer.writerow(["JPR-PHC-02", "PHC Amer", "phc", 26.9855, 75.8513, "Amer"])
        writer.writerow(["JPR-PHC-03", "PHC Bassi", "phc", 26.8350, 76.0460, "Bassi"])
        writer.writerow(["JPR-PHC-04", "PHC Chomu", "phc", 27.1620, 75.7210, "Chomu"])
        return PlainTextResponse(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="dawasetu_facilities_template.csv"'},
        )

    @app.post("/api/facilities/upload-csv")
    async def upload_facilities_csv(file: UploadFile = File(...)) -> dict[str, Any]:
        """Bulk import real Warehouses and PHCs from a CSV file."""
        raw = await file.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded.") from exc

        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise HTTPException(status_code=400, detail="CSV file is empty or missing headers.")

        conn = get_connection(db_path)
        try:
            upserted = 0
            errors: list[str] = []
            for line_no, row in enumerate(reader, start=2):
                norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                fid = (norm.get("id") or norm.get("facility_id") or "").upper()
                name = norm.get("name") or norm.get("facility_name") or ""
                ftype = (norm.get("type") or "phc").lower()
                block = norm.get("block") or ""
                if not fid or not name:
                    errors.append(f"Row {line_no}: id and name are required")
                    continue
                if ftype not in ("warehouse", "phc"):
                    errors.append(f"Row {line_no}: type must be 'warehouse' or 'phc'")
                    continue
                try:
                    lat = float(norm.get("lat", ""))
                    lon = float(norm.get("lon", ""))
                except ValueError:
                    errors.append(f"Row {line_no}: invalid lat/lon coordinates")
                    continue

                conn.execute(
                    """
                    INSERT INTO facilities (id, name, type, lat, lon, block)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        type = excluded.type,
                        lat = excluded.lat,
                        lon = excluded.lon,
                        block = excluded.block
                    """,
                    (fid, name, ftype, lat, lon, block),
                )
                upserted += 1

            conn.commit()
            return {"inserted": upserted, "errors": errors}
        finally:
            conn.close()

    @app.post("/api/consumption/entry")
    def log_daily_consumption(req: ConsumptionEntryRequest) -> dict[str, Any]:
        """Record a single day's medicine consumption (or mark a stockout day) for a PHC."""
        try:
            date.fromisoformat(req.date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD.") from exc

        conn = get_connection(db_path)
        try:
            fac = conn.execute("SELECT id FROM facilities WHERE id = ?", (req.facility_id,)).fetchone()
            med = conn.execute("SELECT id FROM medicines WHERE id = ?", (req.medicine_id,)).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found.")
            if not med:
                raise HTTPException(status_code=404, detail="Medicine not found.")

            qty = 0 if req.is_stockout else req.quantity_used
            conn.execute(
                """
                INSERT INTO daily_consumption (facility_id, medicine_id, date, quantity_used, is_stockout)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(facility_id, medicine_id, date) DO UPDATE SET
                    quantity_used = excluded.quantity_used,
                    is_stockout = excluded.is_stockout
                """,
                (req.facility_id, req.medicine_id, req.date, qty, 1 if req.is_stockout else 0),
            )
            conn.commit()
            return {"message": "Daily consumption recorded."}
        finally:
            conn.close()

    @app.get("/api/consumption/sample-csv", response_class=PlainTextResponse)
    def download_consumption_sample_csv() -> PlainTextResponse:
        """Downloadable template CSV for importing daily PHC medicine consumption."""
        today = date.today()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["facility_id", "medicine_name", "date", "quantity_used", "is_stockout"])
        for d_off, qty, so in [(3, 12, 0), (2, 15, 0), (1, 0, 1)]:
            writer.writerow(["PHC-02", "ORS", (today - timedelta(days=d_off)).isoformat(), qty, so])
        writer.writerow(["PHC-05", "Dengue NS1 kit", (today - timedelta(days=1)).isoformat(), 6, 0])
        return PlainTextResponse(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="dawasetu_consumption_template.csv"'},
        )

    @app.post("/api/consumption/upload-csv")
    async def upload_consumption_csv(file: UploadFile = File(...)) -> dict[str, Any]:
        """Bulk import daily consumption history (including stockout flags) from CSV."""
        raw = await file.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded.") from exc

        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise HTTPException(status_code=400, detail="CSV file is empty or missing headers.")

        conn = get_connection(db_path)
        try:
            fac_lookup = {}
            for r in conn.execute("SELECT id, name FROM facilities"):
                fac_lookup[r["id"].strip().lower()] = r["id"]
                fac_lookup[r["name"].strip().lower()] = r["id"]

            med_lookup = {}
            for r in conn.execute("SELECT id, name FROM medicines"):
                med_lookup[r["id"].strip().lower()] = r["id"]
                med_lookup[r["name"].strip().lower()] = r["id"]

            inserted = 0
            errors: list[str] = []
            for line_no, row in enumerate(reader, start=2):
                norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                fac_raw = norm.get("facility_id") or norm.get("facility") or norm.get("facility_name", "")
                med_raw = norm.get("medicine_id") or norm.get("medicine_name") or norm.get("medicine", "")
                date_raw = norm.get("date", "")
                qty_raw = norm.get("quantity_used") or norm.get("quantity") or "0"
                so_raw = (norm.get("is_stockout") or "0").lower()

                fid = fac_lookup.get(fac_raw.lower())
                mid = med_lookup.get(med_raw.lower())
                if not fid:
                    errors.append(f"Row {line_no}: unknown facility '{fac_raw}'")
                    continue
                if not mid:
                    errors.append(f"Row {line_no}: unknown medicine '{med_raw}'")
                    continue
                try:
                    date.fromisoformat(date_raw)
                except ValueError:
                    errors.append(f"Row {line_no}: invalid date '{date_raw}' (use YYYY-MM-DD)")
                    continue
                try:
                    qty = int(qty_raw)
                    if qty < 0:
                        raise ValueError("negative")
                except ValueError:
                    errors.append(f"Row {line_no}: invalid quantity_used '{qty_raw}'")
                    continue

                is_so = 1 if so_raw in ("1", "true", "yes", "y") else 0
                if is_so:
                    qty = 0

                conn.execute(
                    """
                    INSERT INTO daily_consumption (facility_id, medicine_id, date, quantity_used, is_stockout)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id, date) DO UPDATE SET
                        quantity_used = excluded.quantity_used,
                        is_stockout = excluded.is_stockout
                    """,
                    (fid, mid, date_raw, qty, is_so),
                )
                inserted += 1

            conn.commit()
            return {"inserted": inserted, "errors": errors}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Expiry Alerts, Quarantine & Supplier Claims
    # -----------------------------------------------------------------------

    @app.get("/api/expiry-claims")
    def get_expiry_and_claims() -> dict[str, Any]:
        """Return 90/60/30-day expiry alerts, Quarantine list, and Supplier Claim rows."""
        today = date.today()
        facilities, medicines, batches, _, _, _, _, data_mode, _, _ = load_network()
        fac_by_id = {f.id: f for f in facilities}
        med_by_id = {m.id: m for m in medicines}

        conn = get_connection(db_path)
        try:
            saved_claims = {
                r["batch_id"]: dict(r)
                for r in conn.execute("SELECT * FROM supplier_claims")
            }
        finally:
            conn.close()

        alerts_30: list[dict[str, Any]] = []
        alerts_60: list[dict[str, Any]] = []
        alerts_90: list[dict[str, Any]] = []
        quarantine: list[dict[str, Any]] = []
        claims: list[dict[str, Any]] = []

        for b in batches:
            if b.quantity <= 0:
                continue
            dte = (b.expiry_date - today).days
            bucket = classify_batch_expiry(b.expiry_date, today, policy.expiry_alert_days)
            if bucket == "ok":
                continue

            fac = fac_by_id[b.facility_id]
            med = med_by_id[b.medicine_id]
            val = round(b.quantity * b.unit_price, 2)
            row = {
                "batch_id": b.id,
                "batch_code": b.batch_code,
                "facility_id": fac.id,
                "facility_name": fac.name,
                "facility_type": fac.type,
                "medicine_id": med.id,
                "medicine_name": med.name,
                "unit": med.unit,
                "quantity": b.quantity,
                "expiry_date": b.expiry_date.isoformat(),
                "days_to_expiry": dte,
                "bucket": bucket,
                "unit_price": b.unit_price,
                "value_inr": val,
                "supplier_name": b.supplier_name,
            }

            if bucket == "expired":
                quarantine.append(row)
            elif bucket == "alert_30":
                alerts_30.append(row)
            elif bucket == "alert_60":
                alerts_60.append(row)
            elif bucket == "alert_90":
                alerts_90.append(row)

            saved = saved_claims.get(b.id)
            claim_status = saved["status"] if saved else "Not raised"
            claims.append(
                {
                    **row,
                    "claim_status": claim_status,
                    "updated_at": saved["updated_at"] if saved else None,
                }
            )

        return {
            "data_mode": data_mode,
            "sample_data": data_mode == "sample",
            "reference_date": today.isoformat(),
            "summary": {
                "alert_30_count": len(alerts_30),
                "alert_60_count": len(alerts_60),
                "alert_90_count": len(alerts_90),
                "quarantine_count": len(quarantine),
                "quarantine_units": sum(q["quantity"] for q in quarantine),
                "quarantine_value_inr": round(sum(q["value_inr"] for q in quarantine), 2),
                "claims_total_value_inr": round(sum(c["value_inr"] for c in claims), 2),
                "claims_not_raised": sum(1 for c in claims if c["claim_status"] == "Not raised"),
                "claims_raised": sum(1 for c in claims if c["claim_status"] == "Raised"),
                "claims_replaced": sum(1 for c in claims if c["claim_status"] == "Replaced"),
            },
            "alerts": {"30": alerts_30, "60": alerts_60, "90": alerts_90},
            "quarantine": quarantine,
            "claims": claims,
        }

    @app.patch("/api/claims/{batch_id}")
    def update_claim_status(batch_id: str, req: ClaimUpdateRequest) -> dict[str, Any]:
        """Update Supplier Claim status: Not raised, Raised, or Replaced."""
        if req.status not in VALID_CLAIM_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid claim status '{req.status}'. Must be one of {VALID_CLAIM_STATUSES}.",
            )

        conn = get_connection(db_path)
        try:
            batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
            if not batch:
                raise HTTPException(status_code=404, detail="Batch not found.")

            val = round(batch["quantity"] * batch["unit_price"], 2)
            now_iso = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO supplier_claims (
                    batch_id, facility_id, medicine_id, supplier_name, quantity, value_inr, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    status = excluded.status,
                    quantity = excluded.quantity,
                    value_inr = excluded.value_inr,
                    updated_at = excluded.updated_at
                """,
                (
                    batch["id"],
                    batch["facility_id"],
                    batch["medicine_id"],
                    batch["supplier_name"],
                    batch["quantity"],
                    val,
                    req.status,
                    now_iso,
                ),
            )
            conn.commit()
            return {"batch_id": batch_id, "claim_status": req.status, "value_inr": val}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Projected Impact & Reset Sample Demo
    # -----------------------------------------------------------------------

    @app.get("/api/impact")
    def get_impact(surge_level: float = Query(0.0, ge=0.0, le=1.0)) -> dict[str, Any]:
        """Projected before-vs-after approvals impact on shortages, at-risk units, and rupee value."""
        today = date.today()
        facilities, medicines, batches, consumption, verifications, transfers, _, data_mode, _, _ = load_network()

        impact = compute_projected_impact(
            facilities, medicines, batches, consumption, verifications, transfers, today, surge_level, policy
        )
        pending_suggestions = generate_suggestions(
            facilities, medicines, batches, consumption, verifications, transfers, today, surge_level, policy
        )

        before = impact["before"]
        after = impact["after_approvals"]
        all_proj = impact["projected_if_all_approved"]

        return {
            "data_mode": data_mode,
            "sample_data": data_mode == "sample",
            "is_projected": True,
            "label": "Projected",
            "surge_level": surge_level,
            "transfer_counts": {
                "approved": sum(1 for t in transfers if t.status == "Approved"),
                "dispatched": sum(1 for t in transfers if t.status == "Dispatched"),
                "received": sum(1 for t in transfers if t.status == "Received"),
                "rejected": sum(1 for t in transfers if t.status == "Rejected"),
                "pending_suggestions": len(pending_suggestions),
            },
            "before": before,
            "after_approvals": after,
            "projected_if_all_approved": all_proj,
            "savings_from_approvals": {
                "shortages_resolved": before["shortage_count"] - after["shortage_count"],
                "units_saved": before["units_at_expiry_risk"] - after["units_at_expiry_risk"],
                "value_saved_inr": round(before["value_at_risk_inr"] - after["value_at_risk_inr"], 2),
            },
            "potential_savings_if_all_approved": {
                "shortages_resolved": before["shortage_count"] - all_proj["shortage_count"],
                "units_saved": before["units_at_expiry_risk"] - all_proj["units_at_expiry_risk"],
                "value_saved_inr": round(before["value_at_risk_inr"] - all_proj["value_at_risk_inr"], 2),
            },
        }

    @app.post("/api/demo/reset")
    def reset_demo_data() -> dict[str, Any]:
        """Wipe and re-seed the database back to the fresh deterministic demo dataset."""
        summary = seed_database(db_path)
        return {"status": "ok", "message": "Demo data reset.", "data_mode": "sample", "summary": summary}

    @app.post("/api/reset-sample-data")
    def reset_sample_data() -> dict[str, Any]:
        """Reset SQLite back to the fresh deterministic synthetic sample dataset."""
        summary = seed_database(db_path)
        return {"message": "Sample data restored.", "data_mode": "sample", "summary": summary}

    # -----------------------------------------------------------------------
    # Single-URL Production Static File Serving (serves built React frontend/dist)
    # -----------------------------------------------------------------------
    resolved_static = static_dir or _resolve_static_dir()
    if resolved_static and (resolved_static / "index.html").is_file():
        assets_dir = resolved_static / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        index_file = resolved_static / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            # Never hijack /api/* or OpenAPI docs
            if full_path.startswith("api/") or full_path in ("api", "health", "docs", "redoc", "openapi.json"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (resolved_static / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(resolved_static.resolve())):
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))

    return app


app = create_app()
