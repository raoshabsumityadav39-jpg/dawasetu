"""
Deterministic synthetic sample data generator for DawaSetu.

Creates:
- 1 District Warehouse + 10 fictional PHCs within 40 km of one center point
- 7 essential medicines loaded from config.json
- 6 months (180 days) of daily consumption per PHC and medicine, including stockout days
- Batch-wise stock with realistic shortages, near-expiry surpluses, expired quarantine stock,
  supplier names, unit prices, and stale (>7 day) verification timestamps
- Zero patient data
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path

from database import DEFAULT_DB_PATH, clear_db, get_connection, init_db, load_config, set_setting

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


def seed_database(db_path: Path = DEFAULT_DB_PATH, reference_date: date | None = None) -> dict[str, int]:
    """
    Initialize and populate the SQLite database with rich synthetic data.
    Returns summary counts of inserted records.
    """
    today = reference_date or date.today()
    rng = random.Random(42)
    config = load_config()

    # Sanity-check that all PHCs sit within 40 km of the district center
    center = config["center"]
    for fac in SAMPLE_FACILITIES:
        dist = haversine_km(center["lat"], center["lon"], fac["lat"], fac["lon"])
        if dist > 40.0:
            raise ValueError(f"{fac['name']} is {dist:.1f} km from center (must be <= 40 km)")

    init_db(db_path)
    clear_db(db_path)

    conn = get_connection(db_path)
    try:
        # 1. Insert facilities
        conn.executemany(
            "INSERT INTO facilities (id, name, type, lat, lon, block) VALUES (?, ?, ?, ?, ?, ?)",
            [(f["id"], f["name"], f["type"], f["lat"], f["lon"], f["block"]) for f in SAMPLE_FACILITIES],
        )

        # 2. Insert medicines from config.json
        medicines = config["medicines"]
        med_by_id = {m["id"]: m for m in medicines}
        conn.executemany(
            "INSERT INTO medicines (id, name, unit, default_unit_price, surge_sensitivity) VALUES (?, ?, ?, ?, ?)",
            [
                (m["id"], m["name"], m["unit"], m["default_unit_price"], m["surge_sensitivity"])
                for m in medicines
            ],
        )

        # 3. Generate 6 months (180 days) of daily consumption per PHC and medicine
        phcs = [f for f in SAMPLE_FACILITIES if f["type"] == "phc"]
        consumption_rows: list[tuple[str, str, str, int, int]] = []
        expected_daily: dict[tuple[str, str], float] = {}

        # Specific PHC-medicine pairs that experienced recent stockout spells (demonstrates stockout exclusion)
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
                # Override PHC-01 ORS & PHC-02 ORS to clean memorable rates for demos
                if pid == "PHC-01" and mid == "MED-02":
                    mean_use = 3.0
                elif pid == "PHC-02" and mid == "MED-02":
                    mean_use = 12.0

                expected_daily[(pid, mid)] = mean_use
                has_heavy_stockouts = (pid, mid) in stockout_prone

                for days_ago in range(180, 0, -1):
                    d = today - timedelta(days=days_ago)
                    # Mild monsoon/seasonal wave over 6 months
                    seasonal = 1.0 + 0.15 * math.sin(2 * math.pi * days_ago / 180.0)
                    # Inject stockout spells: ~18% in last 60 days for stockout-prone pairs, ~3% otherwise
                    stockout_prob = 0.18 if (has_heavy_stockouts and days_ago <= 60) else 0.03
                    if rng.random() < stockout_prob:
                        consumption_rows.append((pid, mid, d.isoformat(), 0, 1))
                    else:
                        jitter = rng.uniform(0.8, 1.2)
                        qty = max(1, int(round(mean_use * seasonal * jitter)))
                        consumption_rows.append((pid, mid, d.isoformat(), qty, 0))

        conn.executemany(
            """
            INSERT INTO daily_consumption (facility_id, medicine_id, date, quantity_used, is_stockout)
            VALUES (?, ?, ?, ?, ?)
            """,
            consumption_rows,
        )

        # 4. Generate batch-wise stock for Warehouse and all 10 PHCs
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

        # --- District Warehouse stock ---
        # Mix of near-expiry (should go FEFO first), healthy stock, one <15d batch (blocked from transfer),
        # and one already-expired batch (Quarantine + Supplier claim).
        wh_specs = [
            # (med_id, qty, days_to_expiry, supplier_idx)
            ("MED-01", 4000, 50, 0),
            ("MED-01", 9000, 280, 1),
            ("MED-02", 250, 35, 1),     # Near-expiry ORS at warehouse -> pushed FEFO
            ("MED-02", 600, 240, 0),
            ("MED-03", 180, 42, 2),     # Near-expiry IV fluid
            ("MED-03", 500, 300, 2),
            ("MED-04", 220, 58, 4),     # Near-expiry ACT
            ("MED-04", 450, 260, 0),
            ("MED-05", 900, 11, 1),     # < 15 days left: engine must NOT transfer this!
            ("MED-05", 1800, 220, 1),
            ("MED-06", 140, 48, 3),     # Near-expiry Dengue NS1 kits
            ("MED-06", 300, 210, 3),
            ("MED-07", 260, 72, 3),     # 90-day alert bucket
            ("MED-07", 550, 290, 3),
            # Expired stock at warehouse -> Quarantine
            ("MED-06", 65, -14, 3),     # Expired Dengue NS1 kits (high value claim!)
            ("MED-03", 90, -25, 2),     # Expired IV fluid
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

        # --- Deliberate PHC scenarios so Dashboard shows Red, Orange, and Green clearly ---
        # Shortages (< 14 days cover):
        shortage_targets = {
            ("PHC-02", "MED-02"): (48, 300),    # Rampur: ~4 days cover of ORS (Red)
            ("PHC-02", "MED-06"): (18, 220),    # Rampur: ~3 days cover of Dengue NS1 (Red)
            ("PHC-05", "MED-03"): (35, 250),    # Surajpur: ~4 days cover of IV fluid (Red)
            ("PHC-05", "MED-04"): (30, 260),    # Surajpur: ~4 days cover of ACT (Red)
            ("PHC-05", "MED-06"): (22, 190),    # Surajpur: ~4 days cover of Dengue NS1 (Red)
            ("PHC-08", "MED-07"): (45, 240),    # Lakhanpur: ~4 days cover of Malaria RDT (Red)
            ("PHC-08", "MED-01"): (320, 310),   # Lakhanpur: ~5 days cover of Paracetamol (Red)
            ("PHC-08", "MED-02"): (65, 280),    # Lakhanpur: ~5 days cover of ORS (Red)
            ("PHC-03", "MED-05"): (75, 200),    # Sitapur: ~6 days cover of Chloroquine (Red)
        }

        # Expiry-risk surpluses (Orange): holding far more than they can use before expiry
        expiry_surplus_targets = {
            ("PHC-01", "MED-02"): (520, 58),    # Devgarh: uses ~3/day, 520 ORS expiring in 58d -> ~346 at risk!
            ("PHC-01", "MED-06"): (210, 44),    # Devgarh: uses ~2/day, 210 Dengue NS1 expiring in 44d
            ("PHC-04", "MED-04"): (360, 48),    # Kalighat: uses ~2.8/day, 360 ACT expiring in 48d
            ("PHC-04", "MED-03"): (280, 52),    # Kalighat: uses ~3.3/day, 280 IV fluid expiring in 52d
            ("PHC-07", "MED-07"): (420, 50),    # Chandpur: uses ~4/day, 420 Malaria RDT expiring in 50d
            ("PHC-07", "MED-05"): (650, 28),    # Chandpur: uses ~7/day, 650 Chloroquine expiring in 28d (30d alert)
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
                    # Add a small long-expiry reserve batch as well
                    add_batch(pid, mid, int(round(daily * 20)), 270, idx)
                else:
                    # Healthy PHC stock: ~45-65 days of cover across 1-2 long-expiry batches
                    days_cover = rng.randint(45, 68)
                    qty1 = int(round(daily * (days_cover * 0.6)))
                    qty2 = int(round(daily * (days_cover * 0.4)))
                    add_batch(pid, mid, max(10, qty1), rng.randint(150, 260), idx)
                    add_batch(pid, mid, max(10, qty2), rng.randint(270, 390), idx + 2)

        # Add a couple of expired batches at PHCs for Quarantine + Claims visibility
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
            INSERT INTO batches (id, facility_id, medicine_id, batch_code, quantity, expiry_date, unit_price, supplier_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            batch_rows,
        )

        # 5. Verification timestamps (last_verified)
        # Most pairs verified within the last 1-5 days; a few intentionally stale (> 7 days)
        # to trigger "Needs count" and block transfer approval until confirmed.
        stale_pairs = {
            ("PHC-01", "MED-02"): 11,  # Stale donor (Devgarh ORS) -> blocks PHC-to-PHC approval until confirmed
            ("PHC-05", "MED-04"): 10,  # Stale receiver (Surajpur ACT) -> blocks approval until confirmed
            ("PHC-07", "MED-05"): 14,  # Stale donor (Chandpur Chloroquine)
            ("PHC-10", "MED-01"): 9,   # Stale healthy PHC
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
            "INSERT INTO verifications (facility_id, medicine_id, last_verified) VALUES (?, ?, ?)",
            verification_rows,
        )

        # 6. Seed supplier_claims for expired batches (near-expiry claims default to 'Not raised' dynamically)
        now_iso = today.isoformat()
        conn.executemany(
            """
            INSERT INTO supplier_claims (batch_id, facility_id, medicine_id, supplier_name, quantity, value_inr, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(b, f, m, s, q, v, st, now_iso) for (b, f, m, s, q, v, st) in expired_claim_batches],
        )

        # 7. Record sample mode metadata so every screen displays the "Sample data" badge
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
    print("DawaSetu sample database seeded successfully:")
    for k, v in summary.items():
        print(f"  {k}: {v}")
