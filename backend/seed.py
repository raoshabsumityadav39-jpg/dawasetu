"""
Deterministic synthetic sample data generator for DawaSetu (workspace='demo')
plus first-boot initializer for the isolated 2-PHC Live Pilot workspace (workspace='live').

Demo workspace:
- 1 District Warehouse + 10 fictional PHCs within 40 km of one center point
- 7 essential medicines loaded from config.json
- 6 months (180 days) of daily consumption per PHC and medicine, including stockout days
- Batch-wise stock with realistic shortages, near-expiry surpluses, expired quarantine stock,
  supplier names, unit prices, and stale (>7 day) verification timestamps
- Zero patient data

Live workspace:
- Only 2 PHCs (LIVE-PHC-1, LIVE-PHC-2) named from PHC1_NAME / PHC2_NAME env vars
- Zero stock, zero consumption, zero transfers, zero claims
- Never modified, duplicated, or wiped by demo reset or restarts
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path

from auth import LIVE_PHC1_ID, LIVE_PHC2_ID, get_live_phc_defaults
from database import (
    DEFAULT_DB_PATH,
    clear_db,
    ensure_medicines,
    get_connection,
    init_db,
    load_config,
    set_setting,
)

SUPPLIERS = [
    "MedLife Pharma Pvt Ltd",
    "JanAushadhi Generics",
    "Bharat BioCare Ltd",
    "Apex Diagnostics India",
    "Surya Healthcare Ltd",
]

# 1 District Warehouse at the center + 10 fictional PHCs all within 40 km of (22.75, 77.72)
SAMPLE_FACILITIES = [
    {"id": "WH-01", "name": "District Warehouse - Narmadapur", "type": "warehouse", "lat": 22.750, "lon": 77.720, "block": "HQ"},
    {"id": "PHC-01", "name": "PHC Devgarh", "type": "phc", "lat": 22.860, "lon": 77.810, "block": "North"},
    {"id": "PHC-02", "name": "PHC Rampur", "type": "phc", "lat": 22.815, "lon": 77.630, "block": "North-West"},
    {"id": "PHC-03", "name": "PHC Sitapur", "type": "phc", "lat": 22.640, "lon": 77.840, "block": "South-East"},
    {"id": "PHC-04", "name": "PHC Kalighat", "type": "phc", "lat": 22.690, "lon": 77.560, "block": "West"},
    {"id": "PHC-05", "name": "PHC Surajpur", "type": "phc", "lat": 22.580, "lon": 77.670, "block": "South"},
    {"id": "PHC-06", "name": "PHC Pipariya", "type": "phc", "lat": 22.970, "lon": 77.740, "block": "North"},
    {"id": "PHC-07", "name": "PHC Chandpur", "type": "phc", "lat": 22.740, "lon": 78.020, "block": "East"},
    {"id": "PHC-08", "name": "PHC Lakhanpur", "type": "phc", "lat": 22.510, "lon": 77.880, "block": "South-East"},
    {"id": "PHC-09", "name": "PHC Belgaon", "type": "phc", "lat": 22.930, "lon": 77.480, "block": "North-West"},
    {"id": "PHC-10", "name": "PHC Sonpur", "type": "phc", "lat": 22.540, "lon": 77.490, "block": "South-West"},
]

# Typical daily consumption rate per medicine at an average PHC (before PHC scale factor)
BASE_PHC_DAILY_DEMAND = {
    "MED-01": 45.0,  # Paracetamol 500mg (tablets/day)
    "MED-02": 10.0,  # ORS (packets/day)
    "MED-03": 6.0,   # IV fluid (bottles/day)
    "MED-04": 5.0,   # ACT antimalarial (courses/day)
    "MED-05": 14.0,  # Chloroquine (tablets/day)
    "MED-06": 4.0,   # Dengue NS1 kit (kits/day)
    "MED-07": 8.0,   # Malaria rapid test kit (kits/day)
}

# Catchment size multiplier per PHC (creates realistic variation across small/large PHCs)
PHC_DEMAND_SCALE = {
    "PHC-01": 0.45,  # Smaller rural PHC (great example of over-allocation -> expiry risk)
    "PHC-02": 1.35,  # Busy highway PHC (high demand -> shortage risk)
    "PHC-03": 0.90,
    "PHC-04": 0.55,
    "PHC-05": 1.40,  # High-burden malaria/dengue block
    "PHC-06": 0.85,
    "PHC-07": 0.50,
    "PHC-08": 1.30,  # High-demand block
    "PHC-09": 0.95,
    "PHC-10": 0.80,
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two lat/lon points."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def ensure_live_workspace_initialized(db_path: Path = DEFAULT_DB_PATH) -> bool:
    """
    Create the 2 default Live Pilot PHCs ONLY when workspace='live' has 0 facilities.
    Never modifies, duplicates, or overwrites existing live rows on restarts.
    Returns True if live PHCs were created on this call, False if already initialized.
    """
    init_db(db_path)
    config = load_config()
    phc1_name, phc2_name = get_live_phc_defaults()

    conn = get_connection(db_path)
    try:
        ensure_medicines(conn, config)
        live_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM facilities WHERE workspace = 'live'"
        ).fetchone()["cnt"]
        if live_count > 0:
            conn.commit()
            return False

        # Insert ONLY the 2 pilot PHCs (zero stock, zero consumption, zero transfers, zero claims)
        center = config["center"]
        live_phcs = [
            (LIVE_PHC1_ID, "live", phc1_name, "phc", round(center["lat"] + 0.04, 4), round(center["lon"] - 0.05, 4), "Pilot PHC 1"),
            (LIVE_PHC2_ID, "live", phc2_name, "phc", round(center["lat"] - 0.04, 4), round(center["lon"] + 0.05, 4), "Pilot PHC 2"),
        ]
        conn.executemany(
            """
            INSERT INTO facilities (id, workspace, name, type, lat, lon, block)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            live_phcs,
        )
        set_setting(conn, "live:district_name", "Live Pilot (2 PHCs)")
        conn.commit()
        return True
    finally:
        conn.close()


def seed_database(db_path: Path = DEFAULT_DB_PATH, reference_date: date | None = None) -> dict[str, int]:
    """
    Initialize and populate ONLY workspace='demo' with deterministic synthetic sample data.
    Never deletes, modifies, or duplicates workspace='live' rows.
    Returns summary counts of inserted demo records.
    """
    today = reference_date or date.today()
    rng = random.Random(42)
    config = load_config()

    # Sanity-check that all demo PHCs sit within 40 km of the district center
    center = config["center"]
    for fac in SAMPLE_FACILITIES:
        dist = haversine_km(center["lat"], center["lon"], fac["lat"], fac["lon"])
        if dist > 40.0:
            raise ValueError(f"{fac['name']} is {dist:.1f} km from center (must be <= 40 km)")

    init_db(db_path)
    clear_db(db_path, workspace="demo")

    conn = get_connection(db_path)
    try:
        # 1. Insert demo facilities (workspace='demo')
        conn.executemany(
            "INSERT INTO facilities (id, workspace, name, type, lat, lon, block) VALUES (?, 'demo', ?, ?, ?, ?, ?)",
            [(f["id"], f["name"], f["type"], f["lat"], f["lon"], f["block"]) for f in SAMPLE_FACILITIES],
        )

        # 2. Upsert shared medicines catalog from config.json (never delete, so live FK refs stay intact)
        medicines = config["medicines"]
        med_by_id = {m["id"]: m for m in medicines}
        ensure_medicines(conn, config)

        # 3. Generate 6 months (180 days) of daily consumption per demo PHC and medicine
        phcs = [f for f in SAMPLE_FACILITIES if f["type"] == "phc"]
        consumption_rows: list[tuple[str, str, str, int, int]] = []
        expected_daily: dict[tuple[str, str], float] = {}

        stockout_prone = {
            ("PHC-02", "MED-02"),  # Rampur - ORS
            ("PHC-02", "MED-06"),  # Rampur - Dengue NS1
            ("PHC-05", "MED-03"),  # Surajpur - IV fluid
            ("PHC-05", "MED-04"),  # Surajpur - ACT antimalarial
            ("PHC-08", "MED-07"),  # Lakhanpur - Malaria RDT
            ("PHC-08", "MED-01"),  # Lakhanpur - Paracetamol
            ("PHC-03", "MED-05"),  # Sitapur - Chloroquine
        }

        for phc in phcs:
            pid = phc["id"]
            scale = PHC_DEMAND_SCALE[pid]
            for med in medicines:
                mid = med["id"]
                mean_use = max(2.0, round(BASE_PHC_DAILY_DEMAND[mid] * scale, 1))
                if pid == "PHC-01" and mid == "MED-02":
                    mean_use = 3.0
                elif pid == "PHC-02" and mid == "MED-02":
                    mean_use = 12.0

                expected_daily[(pid, mid)] = mean_use
                has_heavy_stockouts = (pid, mid) in stockout_prone

                for days_ago in range(180, 0, -1):
                    d = today - timedelta(days=days_ago)
                    seasonal = 1.0 + 0.15 * math.sin(2 * math.pi * days_ago / 180.0)
                    stockout_prob = 0.18 if (has_heavy_stockouts and days_ago <= 60) else 0.03
                    if rng.random() < stockout_prob:
                        consumption_rows.append((pid, mid, d.isoformat(), 0, 1))
                    else:
                        jitter = rng.uniform(0.8, 1.2)
                        qty = max(1, int(round(mean_use * seasonal * jitter)))
                        consumption_rows.append((pid, mid, d.isoformat(), qty, 0))

        conn.executemany(
            """
            INSERT INTO daily_consumption (workspace, facility_id, medicine_id, date, quantity_used, is_stockout)
            VALUES ('demo', ?, ?, ?, ?, ?)
            """,
            consumption_rows,
        )

        # 4. Generate batch-wise stock for Demo Warehouse and all 10 Demo PHCs
        batch_rows: list[tuple[str, str, str, str, int, str, float, str]] = []
        batch_counter = 1

        def add_batch(
            facility_id: str,
            medicine_id: str,
            qty: int,
            days_to_expiry: int,
            supplier_idx: int,
            price_mult: float = 1.0,
        ) -> str:
            nonlocal batch_counter
            bid = f"B-{batch_counter:04d}"
            bcode = f"{medicine_id.replace('-', '')}-{today.year}-{batch_counter:03d}"
            batch_counter += 1
            exp = (today + timedelta(days=days_to_expiry)).isoformat()
            price = round(med_by_id[medicine_id]["default_unit_price"] * price_mult, 2)
            supplier = SUPPLIERS[supplier_idx % len(SUPPLIERS)]
            batch_rows.append((bid, facility_id, medicine_id, bcode, qty, exp, price, supplier))
            return bid

        wh_specs = [
            ("MED-01", 4000, 50, 0),
            ("MED-01", 9000, 280, 1),
            ("MED-02", 250, 35, 1),
            ("MED-02", 600, 240, 0),
            ("MED-03", 180, 42, 2),
            ("MED-03", 500, 300, 2),
            ("MED-04", 220, 58, 4),
            ("MED-04", 450, 260, 0),
            ("MED-05", 900, 11, 1),
            ("MED-05", 1800, 220, 1),
            ("MED-06", 140, 48, 3),
            ("MED-06", 300, 210, 3),
            ("MED-07", 260, 72, 3),
            ("MED-07", 550, 290, 3),
            ("MED-06", 65, -14, 3),
            ("MED-03", 90, -25, 2),
        ]
        expired_claim_batches: list[tuple[str, str, str, str, int, float, str]] = []
        for mid, qty, dte, sidx in wh_specs:
            bid = add_batch("WH-01", mid, qty, dte, sidx)
            if dte < 0:
                price = med_by_id[mid]["default_unit_price"]
                status = "Raised" if mid == "MED-06" else "Not raised"
                expired_claim_batches.append(
                    (bid, "WH-01", mid, SUPPLIERS[sidx % len(SUPPLIERS)], qty, round(qty * price, 2), status)
                )

        shortage_targets = {
            ("PHC-02", "MED-02"): (48, 300),
            ("PHC-02", "MED-06"): (18, 220),
            ("PHC-05", "MED-03"): (35, 250),
            ("PHC-05", "MED-04"): (30, 260),
            ("PHC-05", "MED-06"): (22, 190),
            ("PHC-08", "MED-07"): (45, 240),
            ("PHC-08", "MED-01"): (320, 310),
            ("PHC-08", "MED-02"): (65, 280),
            ("PHC-03", "MED-05"): (75, 200),
        }

        expiry_surplus_targets = {
            ("PHC-01", "MED-02"): (520, 58),
            ("PHC-01", "MED-06"): (210, 44),
            ("PHC-04", "MED-04"): (360, 48),
            ("PHC-04", "MED-03"): (280, 52),
            ("PHC-07", "MED-07"): (420, 50),
            ("PHC-07", "MED-05"): (650, 28),
        }

        for phc in phcs:
            pid = phc["id"]
            for idx, med in enumerate(medicines):
                mid = med["id"]
                daily = expected_daily[(pid, mid)]

                if (pid, mid) in shortage_targets:
                    qty, dte = shortage_targets[(pid, mid)]
                    add_batch(pid, mid, qty, dte, idx)
                elif (pid, mid) in expiry_surplus_targets:
                    qty, dte = expiry_surplus_targets[(pid, mid)]
                    add_batch(pid, mid, qty, dte, idx + 1)
                    add_batch(pid, mid, int(round(daily * 20)), 270, idx)
                else:
                    days_cover = rng.randint(45, 68)
                    qty1 = int(round(daily * (days_cover * 0.6)))
                    qty2 = int(round(daily * (days_cover * 0.4)))
                    add_batch(pid, mid, max(10, qty1), rng.randint(150, 260), idx)
                    add_batch(pid, mid, max(10, qty2), rng.randint(270, 390), idx + 2)

        phc_expired = [
            ("PHC-01", "MED-05", 140, -9, 1, "Not raised"),
            ("PHC-04", "MED-07", 50, -32, 3, "Replaced"),
            ("PHC-09", "MED-02", 85, -5, 0, "Not raised"),
        ]
        for pid, mid, qty, dte, sidx, claim_status in phc_expired:
            bid = add_batch(pid, mid, qty, dte, sidx)
            price = med_by_id[mid]["default_unit_price"]
            expired_claim_batches.append(
                (bid, pid, mid, SUPPLIERS[sidx % len(SUPPLIERS)], qty, round(qty * price, 2), claim_status)
            )

        conn.executemany(
            """
            INSERT INTO batches (id, workspace, facility_id, medicine_id, batch_code, quantity, expiry_date, unit_price, supplier_name)
            VALUES (?, 'demo', ?, ?, ?, ?, ?, ?, ?)
            """,
            batch_rows,
        )

        # 5. Verification timestamps (demo)
        stale_pairs = {
            ("PHC-01", "MED-02"): 11,
            ("PHC-05", "MED-04"): 10,
            ("PHC-07", "MED-05"): 14,
            ("PHC-10", "MED-01"): 9,
        }
        verification_rows: list[tuple[str, str, str]] = []
        for phc in phcs:
            pid = phc["id"]
            for med in medicines:
                mid = med["id"]
                age_days = stale_pairs.get((pid, mid), rng.randint(1, 5))
                vdate = (today - timedelta(days=age_days)).isoformat()
                verification_rows.append((pid, mid, vdate))

        conn.executemany(
            "INSERT INTO verifications (workspace, facility_id, medicine_id, last_verified) VALUES ('demo', ?, ?, ?)",
            verification_rows,
        )

        # 6. Seed supplier_claims for demo expired batches
        now_iso = today.isoformat()
        conn.executemany(
            """
            INSERT INTO supplier_claims (workspace, batch_id, facility_id, medicine_id, supplier_name, quantity, value_inr, status, updated_at)
            VALUES ('demo', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(b, f, m, s, q, v, st, now_iso) for (b, f, m, s, q, v, st) in expired_claim_batches],
        )

        # 7. Record demo mode metadata
        set_setting(conn, "data_mode", "sample")
        set_setting(conn, "district_name", config["district_name"])

        conn.commit()
        return {
            "facilities": len(SAMPLE_FACILITIES),
            "medicines": len(medicines),
            "batches": len(batch_rows),
            "consumption_rows": len(consumption_rows),
            "verifications": len(verification_rows),
            "seeded_claims": len(expired_claim_batches),
        }
    finally:
        conn.close()


if __name__ == "__main__":
    summary = seed_database()
    ensure_live_workspace_initialized()
    print("DawaSetu demo database seeded (and live workspace initialized):")
    for k, v in summary.items():
        print(f"  {k}: {v}")
