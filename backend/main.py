"""
DawaSetu FastAPI Backend.

Supports two strictly isolated workspaces in one app:
- 'demo': 10 sample PHCs + 1 district warehouse (no login required, resettable)
- 'live': 2 real pilot PHCs (PIN-authenticated: PHC1, PHC2, Officer; never touched by demo reset)

Connects SQLite/PostgreSQL storage (database.py) with the pure-Python logic module (engine.py)
without altering engine math.
"""

from __future__ import annotations

import csv
import io
import math
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from auth import (
    LIVE_PHC1_ID,
    LIVE_PHC2_ID,
    LiveUser,
    LoginRateLimiter,
    create_signed_token,
    get_account_user,
    normalize_account,
    verify_pin,
    verify_signed_token,
)
from database import (
    BACKEND_DIR,
    DEFAULT_DB_PATH,
    VALID_WORKSPACES,
    clear_db,
    delete_setting,
    ensure_medicines,
    get_connection,
    get_settings,
    init_db,
    is_postgres,
    load_config,
    set_setting,
    write_audit_log,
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
    haversine_km,
    needs_stock_count,
    validate_transfer_transition,
)
from seed import ensure_live_workspace_initialized, seed_database

COLD_START_MIN_REAL_DAYS = 14


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class LiveLoginRequest(BaseModel):
    account: str = Field(..., min_length=2, max_length=20)
    pin: str = Field(..., min_length=1, max_length=64)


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
    supplier_name: str = Field(default="District Supplier")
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


class LiveFacilityUpdateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    block: str = ""


class LiveDistanceRequest(BaseModel):
    manual_distance_km: float | None = Field(default=None, ge=0.0, le=500.0)


class ConsumptionEntryRequest(BaseModel):
    facility_id: str
    medicine_id: str
    date: str  # YYYY-MM-DD
    quantity_used: int = Field(..., ge=0)
    is_stockout: bool = False


class EstimatedDemandRequest(BaseModel):
    facility_id: str
    medicine_id: str
    estimated_daily_use: float | None = Field(default=None, ge=0.0, le=100000.0)


@dataclass(frozen=True)
class WorkspaceContext:
    workspace: str  # "demo" or "live"
    user: LiveUser | None  # None in demo; LiveUser in live

    @property
    def is_live(self) -> bool:
        return self.workspace == "live"

    @property
    def is_officer(self) -> bool:
        return (not self.is_live) or (self.user is not None and self.user.role == "officer")

    @property
    def actor(self) -> str:
        if self.user:
            return self.user.account
        return "Demo User"

    @property
    def role(self) -> str:
        if self.user:
            return self.user.role
        return "demo"

    def require_officer(self) -> None:
        if self.is_live and (self.user is None or self.user.role != "officer"):
            raise HTTPException(
                status_code=403,
                detail="Only the Officer account can perform this action in the Live workspace.",
            )

    def require_facility_write(self, facility_id: str) -> None:
        if self.is_live and self.user is not None and self.user.role == "phc":
            if facility_id != self.user.facility_id:
                raise HTTPException(
                    status_code=403,
                    detail="PHC accounts can only view or edit their own PHC.",
                )

    def can_see_facility(self, facility_id: str) -> bool:
        if not self.is_live:
            return True
        if self.user is None:
            return False
        if self.user.role == "officer":
            return True
        return facility_id == self.user.facility_id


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
    """
    Create tables & run safe migrations on startup.
    - Live workspace: create the 2 default PHCs ONLY if workspace='live' has 0 facilities (never overwrite/reseed).
    - Demo workspace: auto-seed sample data ONLY for workspace='demo' when demo tables are empty.
    """
    init_db(db_path)
    ensure_live_workspace_initialized(db_path)

    auto_seed = os.environ.get("DAWASETU_AUTO_SEED", "true").lower() != "false"
    if not auto_seed:
        return

    needs_demo_seed = False
    conn = get_connection(db_path)
    try:
        settings = get_settings(conn)
        if settings.get("data_mode") != "live":
            fac_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM facilities WHERE workspace = 'demo'"
            ).fetchone()["cnt"]
            med_count = conn.execute("SELECT COUNT(*) AS cnt FROM medicines").fetchone()["cnt"]
            batch_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM batches WHERE workspace = 'demo'"
            ).fetchone()["cnt"]
            needs_demo_seed = fac_count == 0 or med_count == 0 or batch_count == 0
    finally:
        conn.close()

    if needs_demo_seed:
        seed_database(db_path)


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        return ""
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def _apply_manual_distance_for_engine(
    facilities: list[Facility],
    manual_distance_km: float | None,
) -> list[Facility]:
    """
    When the Live Officer sets a manual distance between the two live PHCs, project the second PHC
    along the meridian at exact great-circle distance `manual_distance_km` purely for engine calls.
    This preserves engine.py math 100% untouched while honoring the Officer's manual distance.
    """
    if manual_distance_km is None:
        return facilities
    phcs = [f for f in facilities if f.type == "phc"]
    if len(phcs) != 2:
        return facilities
    p1, p2 = phcs[0], phcs[1]
    delta_lat = math.degrees(manual_distance_km / 6371.0)
    adjusted_p2 = Facility(
        id=p2.id,
        name=p2.name,
        type=p2.type,
        lat=p1.lat + delta_lat,
        lon=p1.lon,
        block=p2.block,
    )
    return [adjusted_p2 if f.id == p2.id else f for f in facilities]


def create_app(db_path: Path = DEFAULT_DB_PATH, static_dir: Path | None = None) -> FastAPI:
    """App factory so tests can inject an isolated temporary SQLite database."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _ensure_db_seeded(db_path)
        yield

    app = FastAPI(
        title="DawaSetu API",
        description="District medicine demand, expiry risk, and redistribution web app.",
        version="0.3.0",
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

    max_attempts = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))
    lockout_secs = int(os.environ.get("LOGIN_LOCKOUT_SECONDS", "300"))
    rate_limiter = LoginRateLimiter(max_attempts=max_attempts, window_seconds=lockout_secs)

    # Ensure database, migrations, live 2-PHC init, and demo auto-seed run immediately
    _ensure_db_seeded(db_path)

    # -----------------------------------------------------------------------
    # Dependency: Workspace Resolution & Live Auth Enforcement
    # -----------------------------------------------------------------------

    def get_ctx(
        workspace: str | None = Query(default=None),
        x_workspace: str | None = Header(default=None, alias="X-Workspace"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> WorkspaceContext:
        ws = (workspace or x_workspace or "demo").strip().lower()
        if ws not in VALID_WORKSPACES:
            raise HTTPException(status_code=400, detail=f"Invalid workspace '{ws}'. Use 'demo' or 'live'.")
        if ws == "demo":
            return WorkspaceContext(workspace="demo", user=None)

        token = _extract_bearer_token(authorization)
        user = verify_signed_token(token)
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required for Live workspace.")
        return WorkspaceContext(workspace="live", user=user)

    def get_live_user(
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> LiveUser:
        token = _extract_bearer_token(authorization)
        user = verify_signed_token(token)
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required for Live workspace.")
        return user

    # -----------------------------------------------------------------------
    # Helper: Load Strictly Workspace-Scoped Network Snapshot
    # -----------------------------------------------------------------------

    def load_network(workspace: str):
        today = date.today()
        conn = get_connection(db_path)
        try:
            settings = get_settings(conn)
            if workspace == "live":
                data_mode = "live_pilot"
                district_name = settings.get("live:district_name", "Live Pilot (2 PHCs)")
                manual_raw = settings.get("live:manual_distance_km", "").strip()
                manual_distance_km = float(manual_raw) if manual_raw != "" else None
            else:
                data_mode = settings.get("data_mode", "sample")
                district_name = settings.get("district_name", config["district_name"])
                manual_distance_km = None

            facilities = [
                Facility(
                    id=r["id"],
                    name=r["name"],
                    type=r["type"],
                    lat=r["lat"],
                    lon=r["lon"],
                    block=r["block"],
                )
                for r in conn.execute(
                    "SELECT * FROM facilities WHERE workspace = ? ORDER BY id",
                    (workspace,),
                )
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
                for r in conn.execute(
                    "SELECT * FROM batches WHERE workspace = ? ORDER BY expiry_date, id",
                    (workspace,),
                )
            ]
            raw_consumption = [
                ConsumptionRecord(
                    facility_id=r["facility_id"],
                    medicine_id=r["medicine_id"],
                    date=date.fromisoformat(r["date"]),
                    quantity_used=r["quantity_used"],
                    is_stockout=bool(r["is_stockout"]),
                )
                for r in conn.execute(
                    "SELECT * FROM daily_consumption WHERE workspace = ?",
                    (workspace,),
                )
            ]
            verifications = {
                (r["facility_id"], r["medicine_id"]): date.fromisoformat(r["last_verified"])
                for r in conn.execute(
                    "SELECT * FROM verifications WHERE workspace = ?",
                    (workspace,),
                )
            }
            estimated_map = {
                (r["facility_id"], r["medicine_id"]): float(r["estimated_daily_use"])
                for r in conn.execute(
                    "SELECT * FROM estimated_demand WHERE workspace = ?",
                    (workspace,),
                )
            }

            batch_map = {b.id: b for b in batches}
            transfers = []
            transfer_rows = conn.execute(
                "SELECT * FROM transfers WHERE workspace = ? ORDER BY id DESC",
                (workspace,),
            ).fetchall()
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

            if facilities:
                center = {
                    "lat": round(sum(f.lat for f in facilities) / len(facilities), 4),
                    "lon": round(sum(f.lon for f in facilities) / len(facilities), 4),
                }
            else:
                center = config["center"]

            # Cold-start additive demand handling for workspace='live' ONLY (engine math untouched)
            demand_meta: dict[tuple[str, str], dict[str, Any]] = {}
            if workspace == "live":
                cons_by_fm: dict[tuple[str, str], list[ConsumptionRecord]] = {}
                for c in raw_consumption:
                    cons_by_fm.setdefault((c.facility_id, c.medicine_id), []).append(c)

                engine_consumption: list[ConsumptionRecord] = []
                for fac in facilities:
                    if fac.type != "phc":
                        continue
                    for med in medicines:
                        key = (fac.id, med.id)
                        recs = cons_by_fm.get(key, [])
                        valid = [r for r in recs if r.date <= today]
                        has_today = any(r.date == today for r in valid)
                        max_age = policy.baseline_window_days - 1 if has_today else policy.baseline_window_days
                        real_non_so = [
                            r for r in valid if 0 <= (today - r.date).days <= max_age and not r.is_stockout
                        ]
                        real_days = len(real_non_so)
                        est_val = estimated_map.get(key)

                        if real_days >= COLD_START_MIN_REAL_DAYS:
                            engine_consumption.extend(recs)
                            demand_meta[key] = {
                                "demand_source": "real",
                                "is_estimated": False,
                                "real_consumption_days": real_days,
                                "estimated_daily_use": est_val,
                            }
                        elif est_val is not None and est_val > 0:
                            # Feed single synthetic record equal to estimated_daily_use so untouched engine.py
                            # computes baseline_demand == est_val identically across surge, FEFO, suggestions & impact.
                            engine_consumption.append(
                                ConsumptionRecord(
                                    facility_id=fac.id,
                                    medicine_id=med.id,
                                    date=today - timedelta(days=1),
                                    quantity_used=est_val,  # type: ignore[arg-type]
                                    is_stockout=False,
                                )
                            )
                            demand_meta[key] = {
                                "demand_source": "estimated",
                                "is_estimated": True,
                                "real_consumption_days": real_days,
                                "estimated_daily_use": est_val,
                            }
                        elif real_days > 0:
                            engine_consumption.extend(recs)
                            demand_meta[key] = {
                                "demand_source": "partial_real",
                                "is_estimated": True,
                                "real_consumption_days": real_days,
                                "estimated_daily_use": est_val,
                            }
                        else:
                            demand_meta[key] = {
                                "demand_source": "none",
                                "is_estimated": False,
                                "real_consumption_days": 0,
                                "estimated_daily_use": est_val,
                            }
            else:
                engine_consumption = raw_consumption

            engine_facilities = (
                _apply_manual_distance_for_engine(facilities, manual_distance_km)
                if workspace == "live"
                else facilities
            )

            return {
                "facilities": facilities,
                "engine_facilities": engine_facilities,
                "medicines": medicines,
                "batches": batches,
                "raw_consumption": raw_consumption,
                "engine_consumption": engine_consumption,
                "verifications": verifications,
                "transfers": transfers,
                "transfer_rows": transfer_rows,
                "data_mode": data_mode,
                "district_name": district_name,
                "center": center,
                "manual_distance_km": manual_distance_km,
                "estimated_map": estimated_map,
                "demand_meta": demand_meta,
            }
        finally:
            conn.close()

    def _compute_live_distance_info(facilities: list[Facility], manual_distance_km: float | None) -> dict[str, Any]:
        phcs = [f for f in facilities if f.type == "phc"]
        calc = round(haversine_km(phcs[0].lat, phcs[0].lon, phcs[1].lat, phcs[1].lon), 1) if len(phcs) == 2 else None
        active = round(manual_distance_km, 1) if manual_distance_km is not None else calc
        return {
            "calculated_distance_km": calc,
            "manual_distance_km": manual_distance_km,
            "active_distance_km": active,
        }

    # -----------------------------------------------------------------------
    # Public Health & Live Auth Endpoints
    # -----------------------------------------------------------------------

    @app.get("/health")
    def root_health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/health")
    def health(
        workspace: str | None = Query(default=None),
        x_workspace: str | None = Header(default=None, alias="X-Workspace"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        ws = (workspace or x_workspace or "demo").strip().lower()
        if ws not in VALID_WORKSPACES:
            ws = "demo"
        if ws == "live":
            user = verify_signed_token(_extract_bearer_token(authorization))
            if user is None:
                return {
                    "status": "ok",
                    "workspace": "live",
                    "authenticated": False,
                    "db_backend": "postgres" if is_postgres(db_path) else "sqlite",
                    "data_mode": "live_pilot",
                    "sample_data": False,
                    "district_name": "Live Pilot (2 PHCs)",
                }
            net = load_network("live")
            return {
                "status": "ok",
                "workspace": "live",
                "authenticated": True,
                "user": {"account": user.account, "role": user.role, "facility_id": user.facility_id},
                "db_backend": "postgres" if is_postgres(db_path) else "sqlite",
                "data_mode": net["data_mode"],
                "sample_data": False,
                "district_name": net["district_name"],
            }

        net = load_network("demo")
        return {
            "status": "ok",
            "workspace": "demo",
            "db_backend": "postgres" if is_postgres(db_path) else "sqlite",
            "data_mode": net["data_mode"],
            "sample_data": net["data_mode"] == "sample",
            "district_name": net["district_name"],
        }

    @app.get("/api/live/accounts")
    def get_live_accounts() -> dict[str, Any]:
        """Public account labels for the Live login screen (exposes names only, never PINs)."""
        conn = get_connection(db_path)
        try:
            rows = {
                r["id"]: r["name"]
                for r in conn.execute("SELECT id, name FROM facilities WHERE workspace = 'live'")
            }
            return {
                "accounts": [
                    {
                        "account": "PHC1",
                        "role": "phc",
                        "facility_id": LIVE_PHC1_ID,
                        "label": f"PHC1 — {rows.get(LIVE_PHC1_ID, 'PHC 1')}",
                    },
                    {
                        "account": "PHC2",
                        "role": "phc",
                        "facility_id": LIVE_PHC2_ID,
                        "label": f"PHC2 — {rows.get(LIVE_PHC2_ID, 'PHC 2')}",
                    },
                    {
                        "account": "Officer",
                        "role": "officer",
                        "facility_id": None,
                        "label": "Officer — District Pilot Admin",
                    },
                ]
            }
        finally:
            conn.close()

    @app.post("/api/live/login")
    def live_login(req: LiveLoginRequest, request: Request) -> dict[str, Any]:
        canonical = normalize_account(req.account)
        client_ip = request.client.host if request.client else "unknown"
        limiter_key = f"{client_ip}:{canonical or req.account.strip().lower()}"

        retry_after = rate_limiter.check_blocked(limiter_key)
        if retry_after > 0:
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed login attempts. Try again in {retry_after} seconds.",
            )

        if not canonical or not verify_pin(canonical, req.pin):
            attempts = rate_limiter.record_failure(limiter_key)
            remaining = max(0, rate_limiter.max_attempts - attempts)
            if remaining == 0:
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many failed login attempts. Locked for {rate_limiter.window_seconds} seconds.",
                )
            raise HTTPException(
                status_code=401,
                detail=f"Invalid account or PIN. {remaining} attempt(s) remaining.",
            )

        rate_limiter.clear(limiter_key)
        user = get_account_user(canonical)
        assert user is not None
        token = create_signed_token(user)

        conn = get_connection(db_path)
        try:
            fac_name = None
            if user.facility_id:
                row = conn.execute(
                    "SELECT name FROM facilities WHERE id = ? AND workspace = 'live'",
                    (user.facility_id,),
                ).fetchone()
                fac_name = row["name"] if row else user.account
            write_audit_log(
                conn,
                workspace="live",
                actor=user.account,
                role=user.role,
                action="login",
                details=f"{user.account} signed into Live pilot workspace.",
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "token": token,
            "user": {
                "account": user.account,
                "role": user.role,
                "facility_id": user.facility_id,
                "display_name": fac_name or "District Officer",
            },
        }

    @app.get("/api/live/me")
    def live_me(user: LiveUser = Depends(get_live_user)) -> dict[str, Any]:
        conn = get_connection(db_path)
        try:
            fac_name = None
            if user.facility_id:
                row = conn.execute(
                    "SELECT name FROM facilities WHERE id = ? AND workspace = 'live'",
                    (user.facility_id,),
                ).fetchone()
                fac_name = row["name"] if row else user.account
            return {
                "account": user.account,
                "role": user.role,
                "facility_id": user.facility_id,
                "display_name": fac_name or "District Officer",
            }
        finally:
            conn.close()

    @app.post("/api/live/logout")
    def live_logout(authorization: str | None = Header(default=None, alias="Authorization")) -> dict[str, str]:
        user = verify_signed_token(_extract_bearer_token(authorization))
        if user:
            conn = get_connection(db_path)
            try:
                write_audit_log(
                    conn,
                    workspace="live",
                    actor=user.account,
                    role=user.role,
                    action="logout",
                    details=f"{user.account} signed out.",
                )
                conn.commit()
            finally:
                conn.close()
        return {"status": "ok"}

    # -----------------------------------------------------------------------
    # Live Officer Settings & Audit Log Endpoints
    # -----------------------------------------------------------------------

    @app.get("/api/live/settings")
    def get_live_settings(user: LiveUser = Depends(get_live_user)) -> dict[str, Any]:
        net = load_network("live")
        visible = [
            f for f in net["facilities"]
            if user.role == "officer" or f.id == user.facility_id
        ]
        dist_info = _compute_live_distance_info(net["facilities"], net["manual_distance_km"])
        return {
            "workspace": "live",
            "district_name": net["district_name"],
            **dist_info,
            "facilities": [
                {"id": f.id, "name": f.name, "type": f.type, "lat": f.lat, "lon": f.lon, "block": f.block}
                for f in visible
            ],
        }

    @app.patch("/api/live/facilities/{facility_id}")
    def update_live_facility(
        facility_id: str,
        req: LiveFacilityUpdateRequest,
        user: LiveUser = Depends(get_live_user),
    ) -> dict[str, Any]:
        if user.role != "officer":
            raise HTTPException(status_code=403, detail="Only the Officer can edit Live PHC name or location.")

        conn = get_connection(db_path)
        try:
            existing = conn.execute(
                "SELECT * FROM facilities WHERE id = ? AND workspace = 'live'",
                (facility_id,),
            ).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Live PHC not found.")

            clean_name = req.name.strip()
            clean_block = req.block.strip()
            conn.execute(
                """
                UPDATE facilities
                SET name = ?, lat = ?, lon = ?, block = ?
                WHERE id = ? AND workspace = 'live'
                """,
                (clean_name, req.lat, req.lon, clean_block, facility_id),
            )
            write_audit_log(
                conn,
                workspace="live",
                actor=user.account,
                role=user.role,
                action="update_phc",
                details=f"Updated {facility_id}: name='{clean_name}', lat={req.lat}, lon={req.lon}, block='{clean_block}'",
            )
            conn.commit()
            return {
                "id": facility_id,
                "name": clean_name,
                "lat": req.lat,
                "lon": req.lon,
                "block": clean_block,
                "message": f"Saved {clean_name}.",
            }
        finally:
            conn.close()

    @app.put("/api/live/distance")
    def update_live_distance(
        req: LiveDistanceRequest,
        user: LiveUser = Depends(get_live_user),
    ) -> dict[str, Any]:
        if user.role != "officer":
            raise HTTPException(status_code=403, detail="Only the Officer can set the manual distance.")

        conn = get_connection(db_path)
        try:
            if req.manual_distance_km is None:
                delete_setting(conn, "live:manual_distance_km")
                detail = "Cleared manual distance override (using coordinates)."
            else:
                set_setting(conn, "live:manual_distance_km", str(round(req.manual_distance_km, 2)))
                detail = f"Set manual distance between the 2 PHCs to {round(req.manual_distance_km, 2)} km."

            write_audit_log(
                conn,
                workspace="live",
                actor=user.account,
                role=user.role,
                action="update_distance",
                details=detail,
            )
            conn.commit()
        finally:
            conn.close()

        net = load_network("live")
        return {
            **_compute_live_distance_info(net["facilities"], net["manual_distance_km"]),
            "message": detail,
        }

    @app.get("/api/audit-logs")
    def get_audit_logs(
        limit: int = Query(100, ge=1, le=500),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ctx.require_officer()
        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                """
                SELECT id, workspace, actor, role, action, details, created_at
                FROM audit_logs
                WHERE workspace = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (ctx.workspace, limit),
            ).fetchall()
            return {
                "workspace": ctx.workspace,
                "logs": [dict(r) for r in rows],
            }
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Core Workspace-Scoped Read Endpoints
    # -----------------------------------------------------------------------

    @app.get("/api/meta")
    def get_meta(ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
        net = load_network(ctx.workspace)
        visible_facs = [f for f in net["facilities"] if ctx.can_see_facility(f.id)]
        visible_ids = {f.id for f in visible_facs}

        visible_estimates = [
            {
                "facility_id": fid,
                "medicine_id": mid,
                "estimated_daily_use": val,
            }
            for (fid, mid), val in net["estimated_map"].items()
            if fid in visible_ids
        ]

        has_stock = any(b.facility_id in visible_ids and b.quantity > 0 for b in net["batches"])
        has_estimate = any(fid in visible_ids and val > 0 for (fid, _), val in net["estimated_map"].items())
        has_issued = any(c.facility_id in visible_ids for c in net["raw_consumption"])

        dist_info = (
            _compute_live_distance_info(net["facilities"], net["manual_distance_km"])
            if ctx.is_live
            else {"calculated_distance_km": None, "manual_distance_km": None, "active_distance_km": None}
        )

        return {
            "workspace": ctx.workspace,
            "is_live_pilot": ctx.is_live,
            "data_mode": net["data_mode"],
            "sample_data": (not ctx.is_live) and (net["data_mode"] == "sample"),
            "district_name": net["district_name"],
            "center": net["center"],
            "thresholds": config["thresholds"],
            "cold_start_min_days": COLD_START_MIN_REAL_DAYS,
            **dist_info,
            "pilot_guide": {
                "has_stock": has_stock,
                "has_estimate": has_estimate,
                "has_issued_today": has_issued,
            },
            "estimated_demands": visible_estimates,
            "facilities": [
                {"id": f.id, "name": f.name, "type": f.type, "lat": f.lat, "lon": f.lon, "block": f.block}
                for f in visible_facs
            ],
            "medicines": [
                {
                    "id": m.id,
                    "name": m.name,
                    "unit": m.unit,
                    "default_unit_price": m.default_unit_price,
                    "surge_sensitivity": m.surge_sensitivity,
                }
                for m in net["medicines"]
            ],
        }

    @app.get("/api/dashboard")
    def get_dashboard(
        surge_level: float = Query(0.0, ge=0.0, le=1.0),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        today = date.today()
        net = load_network(ctx.workspace)
        facilities = net["facilities"]
        medicines = net["medicines"]
        batches = net["batches"]
        verifications = net["verifications"]
        transfers = net["transfers"]
        demand_meta = net["demand_meta"]

        assessments = assess_network(
            net["engine_facilities"],
            medicines,
            batches,
            net["engine_consumption"],
            verifications,
            transfers,
            today,
            surge_level,
            policy,
        )

        visible_facs = [f for f in facilities if ctx.can_see_facility(f.id)]
        visible_ids = {f.id for f in visible_facs}

        facility_cards = []
        red_count = 0
        orange_count = 0
        green_count = 0
        total_shortages = 0
        total_units_at_risk = 0
        total_value_at_risk = 0.0
        quarantined_units = 0
        needs_count_items = 0
        has_estimated_demand = False

        for fac in visible_facs:
            med_rows = []
            fac_shortages = 0
            fac_risk_units = 0
            fac_risk_value = 0.0
            fac_quarantined = 0
            fac_needs_count = 0
            fac_usable_total = 0

            for med in medicines:
                a = assessments[(fac.id, med.id)]
                dm = demand_meta.get(
                    (fac.id, med.id),
                    {"demand_source": "real", "is_estimated": False, "real_consumption_days": 0, "estimated_daily_use": None},
                )
                if dm["is_estimated"]:
                    has_estimated_demand = True

                fac_usable_total += a.usable_stock
                if a.is_shortage:
                    fac_shortages += 1
                fac_risk_units += a.units_at_expiry_risk
                fac_risk_value += a.value_at_risk_inr
                fac_quarantined += a.quarantined_stock
                # In live workspace, don't flag empty unstocked medicines as "Needs count"
                item_needs_count = a.needs_count if (not ctx.is_live or a.usable_stock > 0) else False
                if item_needs_count:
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
                        "needs_count": item_needs_count,
                        "last_verified": a.last_verified.isoformat() if a.last_verified else None,
                        "demand_source": dm["demand_source"],
                        "is_estimated": dm["is_estimated"],
                        "real_consumption_days": dm["real_consumption_days"],
                        "estimated_daily_use": dm["estimated_daily_use"],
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
                    "usable_stock_total": fac_usable_total,
                    "medicines": med_rows,
                }
            )

        has_stock = any(b.facility_id in visible_ids and b.quantity > 0 for b in batches)
        has_estimate = any(fid in visible_ids and val > 0 for (fid, _), val in net["estimated_map"].items())
        has_issued = any(c.facility_id in visible_ids for c in net["raw_consumption"])

        dist_info = (
            _compute_live_distance_info(facilities, net["manual_distance_km"])
            if ctx.is_live
            else {"calculated_distance_km": None, "manual_distance_km": None, "active_distance_km": None}
        )

        return {
            "workspace": ctx.workspace,
            "is_live_pilot": ctx.is_live,
            "data_mode": net["data_mode"],
            "sample_data": (not ctx.is_live) and (net["data_mode"] == "sample"),
            "district_name": net["district_name"],
            "center": net["center"],
            "surge_level": surge_level,
            "reference_date": today.isoformat(),
            "has_estimated_demand": has_estimated_demand,
            **dist_info,
            "pilot_guide": {
                "has_stock": has_stock,
                "has_estimate": has_estimate,
                "has_issued_today": has_issued,
            },
            "summary": {
                "total_phcs": sum(1 for f in visible_facs if f.type == "phc"),
                "red_phcs": red_count,
                "orange_phcs": orange_count,
                "green_phcs": green_count,
                "shortage_count": total_shortages,
                "units_at_expiry_risk": total_units_at_risk,
                "value_at_risk_inr": round(total_value_at_risk, 2),
                "quarantined_units": quarantined_units,
                "needs_count_items": needs_count_items,
                "total_batches": sum(1 for b in batches if b.facility_id in visible_ids and b.quantity > 0),
            },
            "facilities": facility_cards,
        }

    # -----------------------------------------------------------------------
    # Transfers & Redistribution (Workspace-Isolated)
    # -----------------------------------------------------------------------

    @app.get("/api/transfers")
    def get_transfers(
        surge_level: float = Query(0.0, ge=0.0, le=1.0),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        today = date.today()
        net = load_network(ctx.workspace)
        facilities = net["facilities"]
        medicines = net["medicines"]
        batches = net["batches"]
        verifications = net["verifications"]
        transfers = net["transfers"]
        transfer_rows = net["transfer_rows"]
        demand_meta = net["demand_meta"]

        fac_by_id = {f.id: f for f in facilities}
        med_by_id = {m.id: m for m in medicines}
        batch_by_id = {b.id: b for b in batches}

        rejected_keys = {
            (r["batch_id"], r["target_facility_id"])
            for r in transfer_rows
            if r["status"] == "Rejected"
        }

        raw_suggestions = generate_suggestions(
            net["engine_facilities"],
            medicines,
            batches,
            net["engine_consumption"],
            verifications,
            transfers,
            today,
            surge_level,
            policy,
        )
        suggestions_out = []
        for s in raw_suggestions:
            if (s.batch_id, s.target_facility_id) in rejected_keys:
                continue
            if ctx.is_live and not ctx.is_officer:
                # PHC users only see suggestions involving their own PHC
                if not (ctx.can_see_facility(s.source_facility_id) or ctx.can_see_facility(s.target_facility_id)):
                    continue
            src_est = demand_meta.get((s.source_facility_id, s.medicine_id), {}).get("is_estimated", False)
            tgt_est = demand_meta.get((s.target_facility_id, s.medicine_id), {}).get("is_estimated", False)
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
                    "is_estimated": bool(src_est or tgt_est),
                    "status": "Pending",
                }
            )

        history_out = []
        for r in transfer_rows:
            if ctx.is_live and not ctx.is_officer:
                if not (ctx.can_see_facility(r["source_facility_id"]) or ctx.can_see_facility(r["target_facility_id"])):
                    continue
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
            "workspace": ctx.workspace,
            "is_live_pilot": ctx.is_live,
            "can_approve": ctx.is_officer,
            "data_mode": net["data_mode"],
            "sample_data": (not ctx.is_live) and (net["data_mode"] == "sample"),
            "surge_level": surge_level,
            "suggestions": suggestions_out,
            "transfers": history_out,
        }

    @app.post("/api/transfers/decide")
    def decide_suggestion(
        req: TransferDecisionRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Approve (reserve units) or Reject a pending redistribution suggestion (Officer-only in Live)."""
        ctx.require_officer()

        today = date.today()
        net = load_network(ctx.workspace)
        facilities = net["facilities"]
        batches = net["batches"]
        verifications = net["verifications"]
        transfers = net["transfers"]

        fac_by_id = {f.id: f for f in facilities}
        batch_by_id = {b.id: b for b in batches}

        if req.batch_id not in batch_by_id:
            raise HTTPException(status_code=404, detail="Source batch not found in this workspace.")
        if req.source_facility_id not in fac_by_id or req.target_facility_id not in fac_by_id:
            raise HTTPException(status_code=404, detail="Source or target facility not found in this workspace.")

        src_batch = batch_by_id[req.batch_id]
        if src_batch.facility_id != req.source_facility_id:
            raise HTTPException(status_code=400, detail="Batch does not belong to the source facility.")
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
                    workspace, batch_id, medicine_id, source_facility_id, target_facility_id,
                    quantity, distance_km, reason, transfer_type, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    ctx.workspace,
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
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="approve_transfer" if req.action == "Approved" else "reject_transfer",
                details=(
                    f"Transfer #{tid} ({req.action}): {req.quantity} of {req.medicine_id} "
                    f"from {req.source_facility_id} -> {req.target_facility_id}"
                ),
            )
            conn.commit()
            return {"id": tid, "status": req.action, "message": f"Transfer {req.action.lower()}."}
        finally:
            conn.close()

    @app.post("/api/transfers/{transfer_id}/status")
    def update_transfer_status(
        transfer_id: int,
        req: TransferStatusRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Advance transfer: Dispatched deducts from source; Received adds to receiver."""
        conn = get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM transfers WHERE id = ? AND workspace = ?",
                (transfer_id, ctx.workspace),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Transfer not found in this workspace.")

            if ctx.is_live and not ctx.is_officer:
                assert ctx.user is not None
                if req.status == "Dispatched" and row["source_facility_id"] != ctx.user.facility_id:
                    raise HTTPException(status_code=403, detail="Only the sending PHC or Officer can mark Dispatched.")
                elif req.status == "Received" and row["target_facility_id"] != ctx.user.facility_id:
                    raise HTTPException(status_code=403, detail="Only the receiving PHC or Officer can mark Received.")
                elif req.status not in ("Dispatched", "Received"):
                    raise HTTPException(status_code=403, detail="Only the Officer can cancel or reject transfers.")

            ok, err = validate_transfer_transition(row["status"], req.status, needs_count=False)
            if not ok:
                raise HTTPException(status_code=400, detail=err)

            src_batch = conn.execute(
                "SELECT * FROM batches WHERE id = ? AND workspace = ?",
                (row["batch_id"], ctx.workspace),
            ).fetchone()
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
                    "UPDATE batches SET quantity = quantity - ? WHERE id = ? AND workspace = ?",
                    (qty, row["batch_id"], ctx.workspace),
                )

            elif req.status == "Received":
                existing = conn.execute(
                    """
                    SELECT id FROM batches
                    WHERE workspace = ? AND facility_id = ? AND medicine_id = ? AND batch_code = ?
                      AND expiry_date = ? AND supplier_name = ?
                    """,
                    (
                        ctx.workspace,
                        row["target_facility_id"],
                        row["medicine_id"],
                        src_batch["batch_code"],
                        src_batch["expiry_date"],
                        src_batch["supplier_name"],
                    ),
                ).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE batches SET quantity = quantity + ? WHERE id = ? AND workspace = ?",
                        (qty, existing["id"], ctx.workspace),
                    )
                else:
                    new_bid = f"B-RCV-{uuid.uuid4().hex[:6].upper()}"
                    conn.execute(
                        """
                        INSERT INTO batches (
                            id, workspace, facility_id, medicine_id, batch_code, quantity,
                            expiry_date, unit_price, supplier_name
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_bid,
                            ctx.workspace,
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
                "UPDATE transfers SET status = ?, updated_at = ? WHERE id = ? AND workspace = ?",
                (req.status, now_iso, transfer_id, ctx.workspace),
            )
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action=f"transfer_{req.status.lower()}",
                details=f"Transfer #{transfer_id} marked {req.status} ({qty} of {row['medicine_id']}).",
            )
            conn.commit()
            return {"id": transfer_id, "status": req.status, "message": f"Transfer marked {req.status}."}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Stock Entry, Verification & Bulk CSV (Workspace-Isolated)
    # -----------------------------------------------------------------------

    @app.post("/api/stock/verify")
    def verify_stock_count(
        req: VerifyStockRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Confirm physical stock count for a PHC (clears 'Needs count' lock)."""
        ctx.require_facility_write(req.facility_id)

        today_iso = date.today().isoformat()
        conn = get_connection(db_path)
        try:
            fac = conn.execute(
                "SELECT id, name FROM facilities WHERE id = ? AND workspace = ?",
                (req.facility_id, ctx.workspace),
            ).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found in this workspace.")

            meds = [req.medicine_id] if req.medicine_id else [r["id"] for r in conn.execute("SELECT id FROM medicines")]
            for mid in meds:
                conn.execute(
                    """
                    INSERT INTO verifications (facility_id, medicine_id, workspace, last_verified)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id) DO UPDATE SET
                        workspace = excluded.workspace,
                        last_verified = excluded.last_verified
                    """,
                    (req.facility_id, mid, ctx.workspace, today_iso),
                )
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="verify_stock",
                details=f"Verified stock count for {fac['name']} ({req.medicine_id or 'all medicines'}).",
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
    def create_stock_entry(
        req: StockEntryRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Add a stock batch via the mobile-friendly stock entry form. Unit price is optional in Live."""
        ctx.require_facility_write(req.facility_id)

        try:
            date.fromisoformat(req.expiry_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="expiry_date must be YYYY-MM-DD.") from exc

        conn = get_connection(db_path)
        try:
            fac = conn.execute(
                "SELECT id, name FROM facilities WHERE id = ? AND workspace = ?",
                (req.facility_id, ctx.workspace),
            ).fetchone()
            med = conn.execute(
                "SELECT id, name, default_unit_price FROM medicines WHERE id = ?",
                (req.medicine_id,),
            ).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found in this workspace.")
            if not med:
                raise HTTPException(status_code=404, detail="Medicine not found.")

            # In live workspace unit price is optional (defaults to 0.0 if omitted); demo keeps default catalog price
            if req.unit_price is not None:
                price = req.unit_price
            elif ctx.is_live:
                price = 0.0
            else:
                price = med["default_unit_price"]

            supplier_clean = (req.supplier_name or "").strip() or "District Supplier"
            new_bid = f"B-MAN-{uuid.uuid4().hex[:6].upper()}"
            conn.execute(
                """
                INSERT INTO batches (
                    id, workspace, facility_id, medicine_id, batch_code, quantity,
                    expiry_date, unit_price, supplier_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_bid,
                    ctx.workspace,
                    req.facility_id,
                    req.medicine_id,
                    req.batch_code.strip(),
                    req.quantity,
                    req.expiry_date,
                    price,
                    supplier_clean,
                ),
            )
            if req.confirm_count:
                conn.execute(
                    """
                    INSERT INTO verifications (facility_id, medicine_id, workspace, last_verified)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id) DO UPDATE SET
                        workspace = excluded.workspace,
                        last_verified = excluded.last_verified
                    """,
                    (req.facility_id, req.medicine_id, ctx.workspace, date.today().isoformat()),
                )
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="add_stock",
                details=f"Added {req.quantity} of {med['name']} at {fac['name']} (batch {req.batch_code.strip()}, exp {req.expiry_date}).",
            )
            conn.commit()
            return {"batch_id": new_bid, "message": "Stock batch recorded."}
        finally:
            conn.close()

    @app.get("/api/stock/sample-csv", response_class=PlainTextResponse)
    def download_sample_csv(
        workspace: str = Query(default="demo"),
    ) -> PlainTextResponse:
        """Downloadable sample CSV template for bulk stock entry."""
        today = date.today()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["facility_id", "medicine_name", "batch_code", "quantity", "expiry_date", "unit_price", "supplier_name"]
        )
        if workspace == "live":
            writer.writerow(
                [LIVE_PHC1_ID, "ORS", "ORS-PILOT-01", 100, (today + timedelta(days=180)).isoformat(), "", "District Supplier"]
            )
            writer.writerow(
                [LIVE_PHC2_ID, "Paracetamol 500mg", "PCM-PILOT-02", 400, (today + timedelta(days=240)).isoformat(), "", "District Supplier"]
            )
        else:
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
    async def upload_stock_csv(
        file: UploadFile = File(...),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Bulk import stock batches from an uploaded CSV file (strictly scoped to workspace & role)."""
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
            for r in conn.execute("SELECT id, name FROM facilities WHERE workspace = ?", (ctx.workspace,)):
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
                    errors.append(f"Row {line_no}: unknown facility '{fac_raw}' in {ctx.workspace} workspace")
                    continue
                if ctx.is_live and not ctx.can_see_facility(fid):
                    raise HTTPException(
                        status_code=403,
                        detail=f"Row {line_no}: you can only upload stock for your own PHC.",
                    )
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
                    if price_raw:
                        price = float(price_raw)
                    else:
                        price = 0.0 if ctx.is_live else med_prices[mid]
                except ValueError:
                    errors.append(f"Row {line_no}: invalid unit_price '{price_raw}'")
                    continue

                new_bid = f"B-CSV-{uuid.uuid4().hex[:6].upper()}"
                conn.execute(
                    """
                    INSERT INTO batches (
                        id, workspace, facility_id, medicine_id, batch_code, quantity,
                        expiry_date, unit_price, supplier_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (new_bid, ctx.workspace, fid, mid, bcode, qty, exp_raw, price, supplier),
                )
                conn.execute(
                    """
                    INSERT INTO verifications (facility_id, medicine_id, workspace, last_verified)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id) DO UPDATE SET
                        workspace = excluded.workspace,
                        last_verified = excluded.last_verified
                    """,
                    (fid, mid, ctx.workspace, today_iso),
                )
                inserted += 1

            if inserted > 0:
                write_audit_log(
                    conn,
                    workspace=ctx.workspace,
                    actor=ctx.actor,
                    role=ctx.role,
                    action="upload_stock_csv",
                    details=f"Imported {inserted} stock batch(es) via CSV.",
                )
            conn.commit()
            return {"inserted": inserted, "errors": errors}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Cold-Start Estimated Daily Use & Daily Consumption ("Issued Today")
    # -----------------------------------------------------------------------

    @app.get("/api/estimated-demand")
    def list_estimated_demand(ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                """
                SELECT facility_id, medicine_id, estimated_daily_use, updated_at, updated_by
                FROM estimated_demand
                WHERE workspace = ?
                ORDER BY facility_id, medicine_id
                """,
                (ctx.workspace,),
            ).fetchall()
            items = [dict(r) for r in rows if ctx.can_see_facility(r["facility_id"])]
            return {"workspace": ctx.workspace, "items": items}
        finally:
            conn.close()

    @app.post("/api/estimated-demand")
    def upsert_estimated_demand(
        req: EstimatedDemandRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Set or clear a PHC's cold-start estimated daily use for a medicine (<14 days real data)."""
        ctx.require_facility_write(req.facility_id)

        conn = get_connection(db_path)
        try:
            fac = conn.execute(
                "SELECT id, name FROM facilities WHERE id = ? AND workspace = ?",
                (req.facility_id, ctx.workspace),
            ).fetchone()
            med = conn.execute(
                "SELECT id, name FROM medicines WHERE id = ?",
                (req.medicine_id,),
            ).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found in this workspace.")
            if not med:
                raise HTTPException(status_code=404, detail="Medicine not found.")

            now_iso = datetime.now().isoformat(timespec="seconds")
            if req.estimated_daily_use is None or req.estimated_daily_use <= 0:
                conn.execute(
                    """
                    DELETE FROM estimated_demand
                    WHERE workspace = ? AND facility_id = ? AND medicine_id = ?
                    """,
                    (ctx.workspace, req.facility_id, req.medicine_id),
                )
                msg = f"Cleared estimated daily use for {med['name']} at {fac['name']}."
            else:
                conn.execute(
                    """
                    INSERT INTO estimated_demand (
                        workspace, facility_id, medicine_id, estimated_daily_use, updated_at, updated_by
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(workspace, facility_id, medicine_id) DO UPDATE SET
                        estimated_daily_use = excluded.estimated_daily_use,
                        updated_at = excluded.updated_at,
                        updated_by = excluded.updated_by
                    """,
                    (ctx.workspace, req.facility_id, req.medicine_id, req.estimated_daily_use, now_iso, ctx.actor),
                )
                msg = f"Saved estimated daily use ({req.estimated_daily_use}/day) for {med['name']} at {fac['name']}."

            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="set_estimated_demand",
                details=msg,
            )
            conn.commit()
            return {
                "facility_id": req.facility_id,
                "medicine_id": req.medicine_id,
                "estimated_daily_use": req.estimated_daily_use,
                "message": msg,
            }
        finally:
            conn.close()

    @app.post("/api/consumption/entry")
    def log_daily_consumption(
        req: ConsumptionEntryRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Record a single day's medicine consumption ('issued today' or stockout day) for a PHC."""
        ctx.require_facility_write(req.facility_id)

        try:
            date.fromisoformat(req.date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD.") from exc

        conn = get_connection(db_path)
        try:
            fac = conn.execute(
                "SELECT id, name FROM facilities WHERE id = ? AND workspace = ?",
                (req.facility_id, ctx.workspace),
            ).fetchone()
            med = conn.execute(
                "SELECT id, name FROM medicines WHERE id = ?",
                (req.medicine_id,),
            ).fetchone()
            if not fac:
                raise HTTPException(status_code=404, detail="Facility not found in this workspace.")
            if not med:
                raise HTTPException(status_code=404, detail="Medicine not found.")

            qty = 0 if req.is_stockout else req.quantity_used
            conn.execute(
                """
                INSERT INTO daily_consumption (workspace, facility_id, medicine_id, date, quantity_used, is_stockout)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(facility_id, medicine_id, date) DO UPDATE SET
                    workspace = excluded.workspace,
                    quantity_used = excluded.quantity_used,
                    is_stockout = excluded.is_stockout
                """,
                (ctx.workspace, req.facility_id, req.medicine_id, req.date, qty, 1 if req.is_stockout else 0),
            )
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="log_consumption",
                details=(
                    f"Logged stockout for {med['name']} at {fac['name']} on {req.date}."
                    if req.is_stockout
                    else f"Logged {qty} issued for {med['name']} at {fac['name']} on {req.date}."
                ),
            )
            conn.commit()
            return {"message": "Daily consumption recorded."}
        finally:
            conn.close()

    @app.get("/api/consumption/sample-csv", response_class=PlainTextResponse)
    def download_consumption_sample_csv(workspace: str = Query(default="demo")) -> PlainTextResponse:
        """Downloadable template CSV for importing daily PHC medicine consumption."""
        today = date.today()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["facility_id", "medicine_name", "date", "quantity_used", "is_stockout"])
        if workspace == "live":
            writer.writerow([LIVE_PHC1_ID, "ORS", today.isoformat(), 8, 0])
            writer.writerow([LIVE_PHC2_ID, "Paracetamol 500mg", today.isoformat(), 25, 0])
        else:
            for d_off, qty, so in [(3, 12, 0), (2, 15, 0), (1, 0, 1)]:
                writer.writerow(["PHC-02", "ORS", (today - timedelta(days=d_off)).isoformat(), qty, so])
            writer.writerow(["PHC-05", "Dengue NS1 kit", (today - timedelta(days=1)).isoformat(), 6, 0])
        return PlainTextResponse(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="dawasetu_consumption_template.csv"'},
        )

    @app.post("/api/consumption/upload-csv")
    async def upload_consumption_csv(
        file: UploadFile = File(...),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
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
            for r in conn.execute("SELECT id, name FROM facilities WHERE workspace = ?", (ctx.workspace,)):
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
                if ctx.is_live and not ctx.can_see_facility(fid):
                    raise HTTPException(
                        status_code=403,
                        detail=f"Row {line_no}: you can only upload consumption for your own PHC.",
                    )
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
                    INSERT INTO daily_consumption (workspace, facility_id, medicine_id, date, quantity_used, is_stockout)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(facility_id, medicine_id, date) DO UPDATE SET
                        workspace = excluded.workspace,
                        quantity_used = excluded.quantity_used,
                        is_stockout = excluded.is_stockout
                    """,
                    (ctx.workspace, fid, mid, date_raw, qty, is_so),
                )
                inserted += 1

            if inserted > 0:
                write_audit_log(
                    conn,
                    workspace=ctx.workspace,
                    actor=ctx.actor,
                    role=ctx.role,
                    action="upload_consumption_csv",
                    details=f"Imported {inserted} consumption row(s) via CSV.",
                )
            conn.commit()
            return {"inserted": inserted, "errors": errors}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Legacy Demo Setup Endpoints (Scoped strictly to workspace='demo')
    # -----------------------------------------------------------------------

    @app.post("/api/mode/start-live")
    def start_live_mode(
        req: StartLiveModeRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Clear ONLY demo records and switch demo sandbox into custom district setup (never touches live workspace)."""
        if ctx.is_live:
            raise HTTPException(status_code=400, detail="Use the Live workspace Pilot Admin settings to edit Live PHCs.")
        clear_db(db_path, keep_medicines=True, workspace="demo")
        conn = get_connection(db_path)
        try:
            ensure_medicines(conn, config)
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
    def upsert_facility(
        req: FacilityUpsertRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Add or update a facility within the current workspace (Officer-only in Live)."""
        ctx.require_officer()
        conn = get_connection(db_path)
        try:
            fid = req.id.strip().upper()
            existing = conn.execute("SELECT workspace FROM facilities WHERE id = ?", (fid,)).fetchone()
            if existing and existing["workspace"] != ctx.workspace:
                raise HTTPException(status_code=409, detail="Facility ID belongs to another workspace.")
            conn.execute(
                """
                INSERT INTO facilities (id, workspace, name, type, lat, lon, block)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    type = excluded.type,
                    lat = excluded.lat,
                    lon = excluded.lon,
                    block = excluded.block
                """,
                (fid, ctx.workspace, req.name.strip(), req.type, req.lat, req.lon, req.block.strip()),
            )
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="upsert_facility",
                details=f"Saved facility {req.name.strip()} ({fid}).",
            )
            conn.commit()
            return {"id": fid, "message": f"Saved {req.name.strip()} ({fid})."}
        finally:
            conn.close()

    @app.get("/api/facilities/sample-csv", response_class=PlainTextResponse)
    def download_facilities_sample_csv() -> PlainTextResponse:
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
    async def upload_facilities_csv(
        file: UploadFile = File(...),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ctx.require_officer()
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

                existing = conn.execute("SELECT workspace FROM facilities WHERE id = ?", (fid,)).fetchone()
                if existing and existing["workspace"] != ctx.workspace:
                    errors.append(f"Row {line_no}: facility id '{fid}' belongs to another workspace")
                    continue

                conn.execute(
                    """
                    INSERT INTO facilities (id, workspace, name, type, lat, lon, block)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        type = excluded.type,
                        lat = excluded.lat,
                        lon = excluded.lon,
                        block = excluded.block
                    """,
                    (fid, ctx.workspace, name, ftype, lat, lon, block),
                )
                upserted += 1

            conn.commit()
            return {"inserted": upserted, "errors": errors}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Expiry Alerts, Quarantine & Supplier Claims (Workspace-Isolated)
    # -----------------------------------------------------------------------

    @app.get("/api/expiry-claims")
    def get_expiry_and_claims(ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
        """Return 90/60/30-day expiry alerts, Quarantine list, and Supplier Claim rows."""
        today = date.today()
        net = load_network(ctx.workspace)
        facilities = net["facilities"]
        medicines = net["medicines"]
        batches = net["batches"]

        fac_by_id = {f.id: f for f in facilities}
        med_by_id = {m.id: m for m in medicines}

        conn = get_connection(db_path)
        try:
            saved_claims = {
                r["batch_id"]: dict(r)
                for r in conn.execute(
                    "SELECT * FROM supplier_claims WHERE workspace = ?",
                    (ctx.workspace,),
                )
            }
        finally:
            conn.close()

        alerts_30: list[dict[str, Any]] = []
        alerts_60: list[dict[str, Any]] = []
        alerts_90: list[dict[str, Any]] = []
        quarantine: list[dict[str, Any]] = []
        claims: list[dict[str, Any]] = []

        for b in batches:
            if b.quantity <= 0 or not ctx.can_see_facility(b.facility_id):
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
            "workspace": ctx.workspace,
            "is_live_pilot": ctx.is_live,
            "data_mode": net["data_mode"],
            "sample_data": (not ctx.is_live) and (net["data_mode"] == "sample"),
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
    def update_claim_status(
        batch_id: str,
        req: ClaimUpdateRequest,
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Update Supplier Claim status: Not raised, Raised, or Replaced (workspace & role scoped)."""
        if req.status not in VALID_CLAIM_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid claim status '{req.status}'. Must be one of {VALID_CLAIM_STATUSES}.",
            )

        conn = get_connection(db_path)
        try:
            batch = conn.execute(
                "SELECT * FROM batches WHERE id = ? AND workspace = ?",
                (batch_id, ctx.workspace),
            ).fetchone()
            if not batch:
                raise HTTPException(status_code=404, detail="Batch not found in this workspace.")

            ctx.require_facility_write(batch["facility_id"])

            val = round(batch["quantity"] * batch["unit_price"], 2)
            now_iso = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO supplier_claims (
                    workspace, batch_id, facility_id, medicine_id, supplier_name, quantity, value_inr, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    status = excluded.status,
                    quantity = excluded.quantity,
                    value_inr = excluded.value_inr,
                    updated_at = excluded.updated_at
                """,
                (
                    ctx.workspace,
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
            write_audit_log(
                conn,
                workspace=ctx.workspace,
                actor=ctx.actor,
                role=ctx.role,
                action="update_claim",
                details=f"Updated claim for batch {batch['batch_code']} ({batch['facility_id']}) to '{req.status}'.",
            )
            conn.commit()
            return {"batch_id": batch_id, "claim_status": req.status, "value_inr": val}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Projected Impact & Demo-Only Reset
    # -----------------------------------------------------------------------

    @app.get("/api/impact")
    def get_impact(
        surge_level: float = Query(0.0, ge=0.0, le=1.0),
        ctx: WorkspaceContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Projected before-vs-after approvals impact strictly scoped to one workspace."""
        today = date.today()
        net = load_network(ctx.workspace)
        engine_facilities = net["engine_facilities"]
        medicines = net["medicines"]
        batches = net["batches"]
        verifications = net["verifications"]
        transfers = net["transfers"]

        impact = compute_projected_impact(
            engine_facilities,
            medicines,
            batches,
            net["engine_consumption"],
            verifications,
            transfers,
            today,
            surge_level,
            policy,
        )
        pending_suggestions = generate_suggestions(
            engine_facilities,
            medicines,
            batches,
            net["engine_consumption"],
            verifications,
            transfers,
            today,
            surge_level,
            policy,
        )

        before = impact["before"]
        after = impact["after_approvals"]
        all_proj = impact["projected_if_all_approved"]
        has_estimated = any(v.get("is_estimated") for v in net["demand_meta"].values())

        # Record latest workspace-scoped impact snapshot
        conn = get_connection(db_path)
        try:
            conn.execute(
                """
                INSERT INTO impact_snapshots (
                    workspace, surge_level, shortages_before, shortages_after,
                    units_at_risk_before, units_at_risk_after,
                    value_at_risk_before, value_at_risk_after, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ctx.workspace,
                    surge_level,
                    before["shortage_count"],
                    after["shortage_count"],
                    before["units_at_expiry_risk"],
                    after["units_at_expiry_risk"],
                    before["value_at_risk_inr"],
                    after["value_at_risk_inr"],
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "workspace": ctx.workspace,
            "is_live_pilot": ctx.is_live,
            "data_mode": net["data_mode"],
            "sample_data": (not ctx.is_live) and (net["data_mode"] == "sample"),
            "is_projected": True,
            "label": "Estimated & Projected" if has_estimated else "Projected",
            "has_estimated_demand": has_estimated,
            "surge_level": surge_level,
            "has_data": len(batches) > 0,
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
    def reset_demo_data(
        workspace: str | None = Query(default=None),
        x_workspace: str | None = Header(default=None, alias="X-Workspace"),
    ) -> dict[str, Any]:
        """Wipe and re-seed ONLY workspace='demo'. Never touches workspace='live'."""
        ws = (workspace or x_workspace or "demo").strip().lower()
        if ws == "live":
            raise HTTPException(
                status_code=403,
                detail="Reset demo data is only allowed in the Demo workspace and never modifies Live data.",
            )
        summary = seed_database(db_path)
        conn = get_connection(db_path)
        try:
            write_audit_log(
                conn,
                workspace="demo",
                actor="Demo User",
                role="demo",
                action="reset_demo",
                details="Demo workspace reset to fresh synthetic sample data.",
            )
            conn.commit()
        finally:
            conn.close()
        return {"status": "ok", "workspace": "demo", "message": "Demo data reset.", "data_mode": "sample", "summary": summary}

    @app.post("/api/reset-sample-data")
    def reset_sample_data() -> dict[str, Any]:
        """Reset ONLY workspace='demo' back to the fresh deterministic synthetic sample dataset."""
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
            if full_path.startswith("api/") or full_path in ("api", "health", "docs", "redoc", "openapi.json"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (resolved_static / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(resolved_static.resolve())):
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))

    return app


app = create_app()
