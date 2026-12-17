"""
DawaSetu Core Logic Engine (Pure Python — zero database or web framework dependencies).

Implements all 9 business rules in one readable, unit-tested module:
1. Baseline demand: 60-day average daily consumption, EXCLUDING stockout days.
2. Surge demand: baseline * (1 + sensitivity * surge_level), surge_level in [0, 1].
3. FEFO expiry risk: First-Expiry-First-Out simulation of unused units at expiry.
4. Days of cover: usable_stock / daily_demand; shortage if < 14 days.
5. Prioritized redistribution suggestions:
   (a) Warehouse -> PHC (least shelf life first, >= 15 days left, receiver can use before expiry)
   (b) PHC -> PHC (at-risk surplus -> shortage PHC within 50 km, donor keeps >= 30 days cover)
   (c) Fill remaining shortages up to 30 days of cover
   (d) Invariants: never increase receiver at-risk, never move expired stock, never double-allocate
6. Plain-language explanation for every suggestion.
7. Transfer lifecycle validation (Pending, Approved, Dispatched, Received, Rejected).
8. Data trust: last_verified > 7 days flags "Needs count" and blocks approval.
9. Expiry alerts (90/60/30 days), Quarantine for expired stock, Supplier Claims, and Projected Impact.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable

VALID_TRANSFER_STATUSES = ("Pending", "Approved", "Dispatched", "Received", "Rejected")
VALID_CLAIM_STATUSES = ("Not raised", "Raised", "Replaced")

ALLOWED_TRANSFER_TRANSITIONS: dict[str, set[str]] = {
    "Pending": {"Approved", "Rejected"},
    "Approved": {"Dispatched", "Rejected"},
    "Dispatched": {"Received"},
    "Received": set(),
    "Rejected": set(),
}


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PolicyConfig:
    baseline_window_days: int = 60
    shortage_threshold_days: float = 14.0
    target_cover_days: float = 30.0
    donor_min_cover_days: float = 30.0
    min_transfer_shelf_life_days: int = 15
    max_phc_transfer_km: float = 50.0
    verification_max_age_days: int = 7
    expiry_alert_days: tuple[int, ...] = (30, 60, 90)
    warehouse_near_expiry_days: int = 90

    @classmethod
    def from_dict(cls, data: dict) -> "PolicyConfig":
        thresholds = data.get("thresholds", data)
        alert_days = tuple(sorted(thresholds.get("expiry_alert_days", [30, 60, 90])))
        return cls(
            baseline_window_days=int(thresholds.get("baseline_window_days", 60)),
            shortage_threshold_days=float(thresholds.get("shortage_threshold_days", 14.0)),
            target_cover_days=float(thresholds.get("target_cover_days", 30.0)),
            donor_min_cover_days=float(thresholds.get("donor_min_cover_days", 30.0)),
            min_transfer_shelf_life_days=int(thresholds.get("min_transfer_shelf_life_days", 15)),
            max_phc_transfer_km=float(thresholds.get("max_phc_transfer_km", 50.0)),
            verification_max_age_days=int(thresholds.get("verification_max_age_days", 7)),
            expiry_alert_days=alert_days,
            warehouse_near_expiry_days=max(alert_days) if alert_days else 90,
        )


@dataclass(frozen=True)
class Facility:
    id: str
    name: str
    type: str  # "warehouse" or "phc"
    lat: float
    lon: float
    block: str = ""


@dataclass(frozen=True)
class Medicine:
    id: str
    name: str
    unit: str
    default_unit_price: float
    surge_sensitivity: float


@dataclass(frozen=True)
class Batch:
    id: str
    facility_id: str
    medicine_id: str
    batch_code: str
    quantity: int
    expiry_date: date
    unit_price: float
    supplier_name: str


@dataclass(frozen=True)
class ConsumptionRecord:
    facility_id: str
    medicine_id: str
    date: date
    quantity_used: int
    is_stockout: bool = False


@dataclass(frozen=True)
class TransferRecord:
    id: int
    batch_id: str
    medicine_id: str
    source_facility_id: str
    target_facility_id: str
    quantity: int
    status: str
    expiry_date: date | None = None
    unit_price: float = 0.0
    batch_code: str = ""
    supplier_name: str = ""


@dataclass(frozen=True)
class BatchRisk:
    batch_id: str
    quantity: int
    days_to_expiry: int
    usable: bool
    consumable_units: float
    at_risk_units: int
    value_at_risk_inr: float


@dataclass(frozen=True)
class StockAssessment:
    facility_id: str
    medicine_id: str
    baseline_demand: float
    daily_demand: float
    usable_stock: int
    quarantined_stock: int
    days_of_cover: float | None  # None means infinite (0 demand with stock)
    is_shortage: bool
    units_at_expiry_risk: int
    value_at_risk_inr: float
    needs_count: bool
    last_verified: date | None
    batch_risks: list[BatchRisk] = field(default_factory=list)


@dataclass(frozen=True)
class Suggestion:
    batch_id: str
    batch_code: str
    medicine_id: str
    medicine_name: str
    unit: str
    source_facility_id: str
    source_facility_name: str
    target_facility_id: str
    target_facility_name: str
    quantity: int
    distance_km: float
    days_to_expiry: int
    transfer_type: str  # "warehouse_to_phc" or "phc_to_phc"
    reason: str
    needs_count: bool
    needs_count_facilities: list[str]
    unit_price: float


# ---------------------------------------------------------------------------
# Helpers: Distance & Formatting
# ---------------------------------------------------------------------------

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def _fmt_num(val: float) -> str:
    """Format a number cleanly for plain-language reasons (e.g., 3.0 -> '3', 4.5 -> '4.5')."""
    if abs(val - round(val)) < 0.05:
        return str(int(round(val)))
    return f"{val:.1f}"


# ---------------------------------------------------------------------------
# Rule 1: Baseline Demand (excluding stockout days)
# ---------------------------------------------------------------------------

def compute_baseline_demand(
    records: Iterable[ConsumptionRecord],
    reference_date: date,
    window_days: int = 60,
) -> float:
    """
    Average daily consumption over the last `window_days` days, EXCLUDING stockout days.
    If consumption records end yesterday (typical daily batch), includes days 1..window_days ago.
    If today's record is present, includes days 0..(window_days - 1) ago.
    """
    valid = [r for r in records if r.date <= reference_date]
    if not valid:
        return 0.0

    has_today = any(r.date == reference_date for r in valid)
    max_age = window_days - 1 if has_today else window_days
    in_window = [r for r in valid if 0 <= (reference_date - r.date).days <= max_age]
    non_stockout = [r for r in in_window if not r.is_stockout]

    if not non_stockout:
        return 0.0
    return sum(r.quantity_used for r in non_stockout) / len(non_stockout)


# ---------------------------------------------------------------------------
# Rule 2: Surge-Adjusted Demand
# ---------------------------------------------------------------------------

def compute_surge_demand(baseline: float, sensitivity: float, surge_level: float) -> float:
    """Scale baseline demand by medicine sensitivity and surge slider (0.0 to 1.0)."""
    clamped_surge = max(0.0, min(1.0, float(surge_level)))
    return max(0.0, baseline) * (1.0 + max(0.0, sensitivity) * clamped_surge)


# ---------------------------------------------------------------------------
# Rule 3: FEFO Expiry Risk
# ---------------------------------------------------------------------------

def simulate_fefo_expiry(
    batches: Iterable[Batch],
    daily_demand: float,
    reference_date: date,
) -> tuple[list[BatchRisk], float]:
    """
    First-Expiry-First-Out (FEFO) simulation.
    - Expired batches (days_to_expiry <= 0) are quarantined and NOT counted as usable.
    - Usable batches are consumed in ascending expiry_date order.
    Returns (list of BatchRisk, exact total float unused units across usable batches).
    """
    risks: list[BatchRisk] = []
    usable_batches: list[tuple[int, Batch]] = []

    for b in batches:
        if b.quantity <= 0:
            continue
        dte = (b.expiry_date - reference_date).days
        if dte <= 0:
            # Expired stock goes to Quarantine; never usable.
            risks.append(
                BatchRisk(
                    batch_id=b.id,
                    quantity=b.quantity,
                    days_to_expiry=dte,
                    usable=False,
                    consumable_units=0.0,
                    at_risk_units=0,
                    value_at_risk_inr=0.0,
                )
            )
        else:
            usable_batches.append((dte, b))

    # Sort earliest expiry first (FEFO)
    usable_batches.sort(key=lambda item: (item[0], item[1].id))

    current_day = 0.0
    total_unused_exact = 0.0

    for dte, b in usable_batches:
        if daily_demand <= 0:
            consumable = 0.0
        else:
            available_days = max(0.0, float(dte) - current_day)
            consumable = min(float(b.quantity), available_days * daily_demand)
            current_day += consumable / daily_demand

        unused_exact = max(0.0, float(b.quantity) - consumable)
        total_unused_exact += unused_exact
        unused_int = int(round(unused_exact))
        risks.append(
            BatchRisk(
                batch_id=b.id,
                quantity=b.quantity,
                days_to_expiry=dte,
                usable=True,
                consumable_units=consumable,
                at_risk_units=unused_int,
                value_at_risk_inr=round(unused_int * b.unit_price, 2),
            )
        )

    return risks, total_unused_exact


def max_absorbable_without_increasing_risk(
    receiver_batches: list[Batch],
    candidate_expiry: date,
    max_quantity: int,
    daily_demand: float,
    reference_date: date,
    unit_price: float = 0.0,
) -> int:
    """
    Find the maximum integer quantity in [0, max_quantity] of a batch expiring on
    `candidate_expiry` that a receiver can accept WITHOUT increasing its total
    FEFO at-risk quantity (Rule 5d).

    Uses binary search over exact FEFO simulation, which also guards against
    cascading expiry pushback onto the receiver's existing later-expiring batches.
    """
    if max_quantity <= 0 or daily_demand <= 0:
        return 0
    if (candidate_expiry - reference_date).days <= 0:
        return 0

    _, base_risk = simulate_fefo_expiry(receiver_batches, daily_demand, reference_date)

    def risk_with(qty: int) -> float:
        if qty <= 0:
            return base_risk
        probe = Batch(
            id="__probe__",
            facility_id="__probe__",
            medicine_id="__probe__",
            batch_code="__probe__",
            quantity=qty,
            expiry_date=candidate_expiry,
            unit_price=unit_price,
            supplier_name="",
        )
        _, new_risk = simulate_fefo_expiry([*receiver_batches, probe], daily_demand, reference_date)
        return new_risk

    # Fast path: can receiver absorb the full max_quantity cleanly?
    if risk_with(max_quantity) <= base_risk + 1e-6:
        return max_quantity

    lo, hi = 0, max_quantity
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if risk_with(mid) <= base_risk + 1e-6:
            lo = mid
        else:
            hi = mid - 1
    return lo


# ---------------------------------------------------------------------------
# Rule 4: Days of Cover & Shortage Detection
# ---------------------------------------------------------------------------

def compute_days_of_cover(usable_stock: int, daily_demand: float) -> float | None:
    """Days of cover = usable_stock / daily_demand. Returns None if demand is 0 and stock > 0."""
    if daily_demand <= 0:
        return None if usable_stock > 0 else 0.0
    return usable_stock / daily_demand


def is_shortage(usable_stock: int, daily_demand: float, threshold_days: float = 14.0) -> bool:
    """A PHC is in shortage when demand > 0 and days of cover < threshold_days (default 14)."""
    if daily_demand <= 0:
        return False
    return (usable_stock / daily_demand) < threshold_days


# ---------------------------------------------------------------------------
# Rule 7 & Rule 8: Transfer Lifecycle & Data Trust
# ---------------------------------------------------------------------------

def needs_stock_count(
    last_verified: date | None,
    reference_date: date,
    max_age_days: int = 7,
) -> bool:
    """Returns True ('Needs count') if last_verified is missing or older than 7 days."""
    if last_verified is None:
        return True
    return (reference_date - last_verified).days > max_age_days


def validate_transfer_transition(
    current_status: str,
    new_status: str,
    needs_count: bool = False,
) -> tuple[bool, str]:
    """
    Validate a transfer status change and enforce the 'Needs count' approval lock.
    Returns (is_valid, error_message).
    """
    if current_status not in ALLOWED_TRANSFER_TRANSITIONS:
        return False, f"Unknown current status: {current_status}"
    if new_status not in VALID_TRANSFER_STATUSES:
        return False, f"Unknown target status: {new_status}"
    if new_status not in ALLOWED_TRANSFER_TRANSITIONS[current_status]:
        return False, f"Cannot change transfer from '{current_status}' to '{new_status}'."
    if new_status == "Approved" and needs_count:
        return (
            False,
            "Approval blocked: stock count is older than 7 days ('Needs count'). "
            "Confirm the PHC stock count first.",
        )
    return True, ""


# ---------------------------------------------------------------------------
# Rule 9: Expiry Classification & Quarantine
# ---------------------------------------------------------------------------

def classify_batch_expiry(
    expiry_date: date,
    reference_date: date,
    alert_days: tuple[int, ...] = (30, 60, 90),
) -> str:
    """
    Classify a batch into:
    - 'expired'   (<= 0 days left -> Quarantine)
    - 'alert_30'  (1..30 days left)
    - 'alert_60'  (31..60 days left)
    - 'alert_90'  (61..90 days left)
    - 'ok'        (> 90 days left)
    """
    dte = (expiry_date - reference_date).days
    if dte <= 0:
        return "expired"
    for window in sorted(alert_days):
        if dte <= window:
            return f"alert_{window}"
    return "ok"


# ---------------------------------------------------------------------------
# Effective Stock Accounting (handles Reserved + Incoming without double counting)
# ---------------------------------------------------------------------------

def build_effective_batches(
    batches: list[Batch],
    transfers: list[TransferRecord],
) -> tuple[dict[tuple[str, str], list[Batch]], dict[str, int]]:
    """
    Apply active transfers to compute effective per-(facility, medicine) batches
    and remaining available quantity per real batch_id:
    - 'Approved': reserves units (deducts from source batch availability, adds incoming batch to target).
    - 'Dispatched': already deducted from source batch in DB, still incoming at target.
    - 'Received' / 'Rejected' / 'Pending': no virtual adjustment needed.
    """
    batch_by_id = {b.id: b for b in batches}
    reserved_by_batch: dict[str, int] = {}

    for t in transfers:
        if t.status == "Approved":
            reserved_by_batch[t.batch_id] = reserved_by_batch.get(t.batch_id, 0) + t.quantity

    effective_by_fm: dict[tuple[str, str], list[Batch]] = {}
    available_by_batch: dict[str, int] = {}

    for b in batches:
        rem = max(0, b.quantity - reserved_by_batch.get(b.id, 0))
        available_by_batch[b.id] = rem
        if rem > 0:
            adj = Batch(
                id=b.id,
                facility_id=b.facility_id,
                medicine_id=b.medicine_id,
                batch_code=b.batch_code,
                quantity=rem,
                expiry_date=b.expiry_date,
                unit_price=b.unit_price,
                supplier_name=b.supplier_name,
            )
            effective_by_fm.setdefault((b.facility_id, b.medicine_id), []).append(adj)

    # Add incoming (Approved or Dispatched) units to receivers so incoming units count
    # toward days of cover and FEFO expiry calculations (Rule 5d).
    for t in transfers:
        if t.status in ("Approved", "Dispatched") and t.quantity > 0:
            src_batch = batch_by_id.get(t.batch_id)
            exp = t.expiry_date or (src_batch.expiry_date if src_batch else None)
            if exp is None:
                continue
            price = t.unit_price or (src_batch.unit_price if src_batch else 0.0)
            bcode = t.batch_code or (src_batch.batch_code if src_batch else f"IN-{t.id}")
            supplier = t.supplier_name or (src_batch.supplier_name if src_batch else "")
            incoming_batch = Batch(
                id=f"incoming-{t.id}",
                facility_id=t.target_facility_id,
                medicine_id=t.medicine_id,
                batch_code=bcode,
                quantity=t.quantity,
                expiry_date=exp,
                unit_price=price,
                supplier_name=supplier,
            )
            effective_by_fm.setdefault((t.target_facility_id, t.medicine_id), []).append(incoming_batch)

    return effective_by_fm, available_by_batch


# ---------------------------------------------------------------------------
# Full Assessment across Facilities & Medicines
# ---------------------------------------------------------------------------

def assess_network(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[Batch],
    consumption: list[ConsumptionRecord],
    verifications: dict[tuple[str, str], date],
    transfers: list[TransferRecord],
    reference_date: date,
    surge_level: float = 0.0,
    policy: PolicyConfig | None = None,
) -> dict[tuple[str, str], StockAssessment]:
    """Evaluate demand, cover, shortage, expiry risk, and data trust for every (facility, medicine)."""
    policy = policy or PolicyConfig()
    med_by_id = {m.id: m for m in medicines}

    # Index consumption by (facility_id, medicine_id)
    cons_by_fm: dict[tuple[str, str], list[ConsumptionRecord]] = {}
    for c in consumption:
        cons_by_fm.setdefault((c.facility_id, c.medicine_id), []).append(c)

    effective_by_fm, _ = build_effective_batches(batches, transfers)
    assessments: dict[tuple[str, str], StockAssessment] = {}

    for fac in facilities:
        for med in medicines:
            key = (fac.id, med.id)
            fm_batches = effective_by_fm.get(key, [])

            if fac.type == "warehouse":
                baseline = 0.0
                daily = 0.0
            else:
                baseline = compute_baseline_demand(
                    cons_by_fm.get(key, []),
                    reference_date=reference_date,
                    window_days=policy.baseline_window_days,
                )
                daily = compute_surge_demand(baseline, med.surge_sensitivity, surge_level)

            usable_stock = sum(b.quantity for b in fm_batches if (b.expiry_date - reference_date).days > 0)
            quarantined_stock = sum(b.quantity for b in fm_batches if (b.expiry_date - reference_date).days <= 0)

            if fac.type == "warehouse":
                # Warehouse holds buffer stock (no patient consumption); track near-expiry <= 90d separately.
                batch_risks = []
                units_at_risk = 0
                value_at_risk = 0.0
                for b in sorted(fm_batches, key=lambda x: (x.expiry_date, x.id)):
                    dte = (b.expiry_date - reference_date).days
                    usable = dte > 0
                    # Warehouse batches expiring within alert window and still sitting unallocated are at risk
                    wh_risk = b.quantity if (usable and dte <= policy.warehouse_near_expiry_days) else 0
                    val_risk = round(wh_risk * b.unit_price, 2)
                    units_at_risk += wh_risk
                    value_at_risk += val_risk
                    batch_risks.append(
                        BatchRisk(
                            batch_id=b.id,
                            quantity=b.quantity,
                            days_to_expiry=dte,
                            usable=usable,
                            consumable_units=0.0,
                            at_risk_units=wh_risk,
                            value_at_risk_inr=val_risk,
                        )
                    )
                doc = None
                short = False
                last_ver = verifications.get(key)
                stale = False
            else:
                batch_risks, _ = simulate_fefo_expiry(fm_batches, daily, reference_date)
                units_at_risk = sum(r.at_risk_units for r in batch_risks if r.usable)
                value_at_risk = round(sum(r.value_at_risk_inr for r in batch_risks if r.usable), 2)
                doc = compute_days_of_cover(usable_stock, daily)
                short = is_shortage(usable_stock, daily, policy.shortage_threshold_days)
                last_ver = verifications.get(key)
                stale = needs_stock_count(last_ver, reference_date, policy.verification_max_age_days)

            assessments[key] = StockAssessment(
                facility_id=fac.id,
                medicine_id=med.id,
                baseline_demand=round(baseline, 3),
                daily_demand=round(daily, 3),
                usable_stock=usable_stock,
                quarantined_stock=quarantined_stock,
                days_of_cover=round(doc, 2) if doc is not None else None,
                is_shortage=short,
                units_at_expiry_risk=units_at_risk,
                value_at_risk_inr=round(value_at_risk, 2),
                needs_count=stale,
                last_verified=last_ver,
                batch_risks=batch_risks,
            )

    return assessments


# ---------------------------------------------------------------------------
# Rule 5 & Rule 6: Prioritized Redistribution Suggestions
# ---------------------------------------------------------------------------

def generate_suggestions(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[Batch],
    consumption: list[ConsumptionRecord],
    verifications: dict[tuple[str, str], date],
    transfers: list[TransferRecord],
    reference_date: date,
    surge_level: float = 0.0,
    policy: PolicyConfig | None = None,
) -> list[Suggestion]:
    """
    Generate redistribution suggestions strictly in order:
      5a. Warehouse -> PHC: send near-expiry batches (least shelf life first, >= 15 days left)
          only to PHCs that can consume them before expiry without increasing receiver at-risk.
      5b. PHC -> PHC: move at-risk units from surplus PHCs (keeping >= 30 days cover, batch >= 15d)
          to shortage PHCs within 50 km, without increasing receiver at-risk.
      5c. Fill remaining shortages up to 30 days of cover (warehouse first, least shelf life first,
          then surplus PHCs within 50 km if warehouse cannot cover).
      5d. Never increase receiver at-risk, never move expired stock, never double-allocate.
    """
    policy = policy or PolicyConfig()
    fac_by_id = {f.id: f for f in facilities}
    warehouses = [f for f in facilities if f.type == "warehouse"]
    phcs = [f for f in facilities if f.type == "phc"]

    # Index consumption
    cons_by_fm: dict[tuple[str, str], list[ConsumptionRecord]] = {}
    for c in consumption:
        cons_by_fm.setdefault((c.facility_id, c.medicine_id), []).append(c)

    # Effective stock after existing Approved & Dispatched transfers
    effective_by_fm, available_by_batch = build_effective_batches(batches, transfers)
    batch_by_id = {b.id: b for b in batches}

    # Mutable working state so no batch unit is ever allocated twice in the same run
    working_batch_qty: dict[str, int] = dict(available_by_batch)
    working_phc_batches: dict[tuple[str, str], list[Batch]] = {
        k: [b for b in v if (b.expiry_date - reference_date).days > 0 and b.quantity > 0]
        for k, v in effective_by_fm.items()
    }

    suggestions: list[Suggestion] = []

    def phc_demand(phc_id: str, med: Medicine) -> float:
        base = compute_baseline_demand(
            cons_by_fm.get((phc_id, med.id), []),
            reference_date=reference_date,
            window_days=policy.baseline_window_days,
        )
        return compute_surge_demand(base, med.surge_sensitivity, surge_level)

    def phc_usable_stock(phc_id: str, med_id: str) -> int:
        return sum(b.quantity for b in working_phc_batches.get((phc_id, med_id), []))

    def phc_cover(phc_id: str, med_id: str, demand: float) -> float:
        if demand <= 0:
            return float("inf")
        return phc_usable_stock(phc_id, med_id) / demand

    def check_trust(src_id: str, tgt_id: str, med_id: str) -> tuple[bool, list[str]]:
        stale_names: list[str] = []
        for fid in (src_id, tgt_id):
            fac = fac_by_id[fid]
            if fac.type == "phc":
                if needs_stock_count(verifications.get((fid, med_id)), reference_date, policy.verification_max_age_days):
                    stale_names.append(fac.name)
        return (len(stale_names) > 0), stale_names

    def commit_working_transfer(
        src_batch: Batch,
        target_id: str,
        qty: int,
    ) -> None:
        """Update working source/receiver state immediately to guarantee no double allocation."""
        working_batch_qty[src_batch.id] = max(0, working_batch_qty.get(src_batch.id, 0) - qty)

        # If source is a PHC, also reduce its working batch list
        if fac_by_id[src_batch.facility_id].type == "phc":
            src_key = (src_batch.facility_id, src_batch.medicine_id)
            updated_src: list[Batch] = []
            for b in working_phc_batches.get(src_key, []):
                if b.id == src_batch.id:
                    new_q = b.quantity - qty
                    if new_q > 0:
                        updated_src.append(
                            Batch(
                                id=b.id,
                                facility_id=b.facility_id,
                                medicine_id=b.medicine_id,
                                batch_code=b.batch_code,
                                quantity=new_q,
                                expiry_date=b.expiry_date,
                                unit_price=b.unit_price,
                                supplier_name=b.supplier_name,
                            )
                        )
                else:
                    updated_src.append(b)
            working_phc_batches[src_key] = updated_src

        # Add virtual incoming batch to target PHC
        tgt_key = (target_id, src_batch.medicine_id)
        incoming = Batch(
            id=f"sugg-{len(suggestions)}-{src_batch.id}",
            facility_id=target_id,
            medicine_id=src_batch.medicine_id,
            batch_code=src_batch.batch_code,
            quantity=qty,
            expiry_date=src_batch.expiry_date,
            unit_price=src_batch.unit_price,
            supplier_name=src_batch.supplier_name,
        )
        working_phc_batches.setdefault(tgt_key, []).append(incoming)

    for med in medicines:
        demands = {p.id: phc_demand(p.id, med) for p in phcs}

        # Track which PHCs initially have a shortage (< 14 days cover)
        started_in_shortage = {
            p.id for p in phcs if demands[p.id] > 0 and phc_cover(p.id, med.id, demands[p.id]) < policy.shortage_threshold_days
        }

        # ------------------------------------------------------------------
        # STEP 5a: Warehouse -> PHC (near-expiry warehouse batches first, FEFO)
        # Never send a batch with < 15 days of shelf life left.
        # Only send to PHCs that can consume them before expiry without increasing risk.
        # ------------------------------------------------------------------
        wh_batches = [
            b
            for b in batches
            if b.medicine_id == med.id
            and fac_by_id[b.facility_id].type == "warehouse"
            and working_batch_qty.get(b.id, 0) > 0
            and (b.expiry_date - reference_date).days >= policy.min_transfer_shelf_life_days
        ]
        # Least shelf life first (FEFO)
        wh_batches.sort(key=lambda b: (b.expiry_date, b.id))

        near_expiry_wh = [
            b for b in wh_batches if (b.expiry_date - reference_date).days <= policy.warehouse_near_expiry_days
        ]

        for wb in near_expiry_wh:
            avail = working_batch_qty.get(wb.id, 0)
            if avail <= 0:
                continue
            dte = (wb.expiry_date - reference_date).days

            # Prioritize PHCs with shortage (lowest cover first)
            candidate_targets = sorted(
                [p for p in phcs if demands[p.id] > 0 and phc_cover(p.id, med.id, demands[p.id]) < policy.shortage_threshold_days],
                key=lambda p: phc_cover(p.id, med.id, demands[p.id]),
            )
            for tgt in candidate_targets:
                avail = working_batch_qty.get(wb.id, 0)
                if avail <= 0:
                    break
                tgt_demand = demands[tgt.id]
                cur_stock = phc_usable_stock(tgt.id, med.id)
                cur_cover = cur_stock / tgt_demand
                target_units = int(math.ceil(policy.target_cover_days * tgt_demand))
                gap = max(0, target_units - cur_stock)
                if gap <= 0:
                    continue

                max_abs = max_absorbable_without_increasing_risk(
                    working_phc_batches.get((tgt.id, med.id), []),
                    candidate_expiry=wb.expiry_date,
                    max_quantity=min(avail, gap),
                    daily_demand=tgt_demand,
                    reference_date=reference_date,
                    unit_price=wb.unit_price,
                )
                if max_abs <= 0:
                    continue

                wh_fac = fac_by_id[wb.facility_id]
                dist = round(haversine_km(wh_fac.lat, wh_fac.lon, tgt.lat, tgt.lon), 1)
                stale, stale_names = check_trust(wh_fac.id, tgt.id, med.id)
                reason = (
                    f"{wh_fac.name} has {avail} {med.name} expiring in {dte} days (sent FEFO). "
                    f"{tgt.name} has {_fmt_num(cur_cover)} days of cover and can use {max_abs} before expiry."
                )
                suggestions.append(
                    Suggestion(
                        batch_id=wb.id,
                        batch_code=wb.batch_code,
                        medicine_id=med.id,
                        medicine_name=med.name,
                        unit=med.unit,
                        source_facility_id=wh_fac.id,
                        source_facility_name=wh_fac.name,
                        target_facility_id=tgt.id,
                        target_facility_name=tgt.name,
                        quantity=max_abs,
                        distance_km=dist,
                        days_to_expiry=dte,
                        transfer_type="warehouse_to_phc",
                        reason=reason,
                        needs_count=stale,
                        needs_count_facilities=stale_names,
                        unit_price=wb.unit_price,
                    )
                )
                commit_working_transfer(wb, tgt.id, max_abs)

        # ------------------------------------------------------------------
        # STEP 5b: PHC -> PHC (move at-risk units from surplus PHC to shortage PHC <= 50 km)
        # Donor must keep at least 30 days of cover. Never send batch with < 15 days left.
        # ------------------------------------------------------------------
        # Evaluate each PHC's at-risk batches (earliest expiry first)
        donor_candidates: list[tuple[int, Facility, Batch, int]] = []
        for donor in phcs:
            d_demand = demands[donor.id]
            d_batches = working_phc_batches.get((donor.id, med.id), [])
            if not d_batches:
                continue
            d_risks, _ = simulate_fefo_expiry(d_batches, d_demand, reference_date)
            risk_map = {r.batch_id: r.at_risk_units for r in d_risks if r.usable and r.at_risk_units > 0}
            for b in d_batches:
                if b.id not in batch_by_id:
                    continue  # Never re-transfer virtual incoming units that aren't physically at donor yet
                at_risk = risk_map.get(b.id, 0)
                dte = (b.expiry_date - reference_date).days
                if at_risk > 0 and dte >= policy.min_transfer_shelf_life_days and working_batch_qty.get(b.id, 0) > 0:
                    donor_candidates.append((dte, donor, b, at_risk))

        # Rescue soonest-expiring at-risk batches first
        donor_candidates.sort(key=lambda item: (item[0], item[1].id, item[2].id))

        for dte, donor, dbatch, initial_at_risk in donor_candidates:
            donor_demand = demands[donor.id]
            remaining_at_risk = initial_at_risk

            # Find shortage PHCs within 50 km, ordered by most urgent shortage (lowest cover) then nearest
            shortage_targets = []
            for tgt in phcs:
                if tgt.id == donor.id or demands[tgt.id] <= 0:
                    continue
                if phc_cover(tgt.id, med.id, demands[tgt.id]) >= policy.shortage_threshold_days:
                    continue
                dist = haversine_km(donor.lat, donor.lon, tgt.lat, tgt.lon)
                if dist <= policy.max_phc_transfer_km:
                    shortage_targets.append((phc_cover(tgt.id, med.id, demands[tgt.id]), dist, tgt))

            shortage_targets.sort(key=lambda item: (item[0], item[1]))

            for _, dist, tgt in shortage_targets:
                if remaining_at_risk <= 0:
                    break
                batch_avail = working_batch_qty.get(dbatch.id, 0)
                if batch_avail <= 0:
                    break

                # Donor must keep at least 30 days of cover
                donor_total = phc_usable_stock(donor.id, med.id)
                donor_floor = int(math.ceil(policy.donor_min_cover_days * donor_demand))
                donor_surplus = max(0, donor_total - donor_floor)
                if donor_surplus <= 0:
                    break

                # Re-verify current shortage (may have been resolved by an earlier donor)
                tgt_demand = demands[tgt.id]
                cur_tgt_cover = phc_cover(tgt.id, med.id, tgt_demand)
                if cur_tgt_cover >= policy.shortage_threshold_days:
                    continue

                send_cap = min(remaining_at_risk, donor_surplus, batch_avail)
                max_abs = max_absorbable_without_increasing_risk(
                    working_phc_batches.get((tgt.id, med.id), []),
                    candidate_expiry=dbatch.expiry_date,
                    max_quantity=send_cap,
                    daily_demand=tgt_demand,
                    reference_date=reference_date,
                    unit_price=dbatch.unit_price,
                )
                if max_abs <= 0:
                    continue

                stale, stale_names = check_trust(donor.id, tgt.id, med.id)
                reason = (
                    f"{donor.name} has {remaining_at_risk} {med.name} that expire in {dte} days "
                    f"but uses {_fmt_num(donor_demand)}/day. "
                    f"{tgt.name} has {_fmt_num(cur_tgt_cover)} days of cover."
                )
                suggestions.append(
                    Suggestion(
                        batch_id=dbatch.id,
                        batch_code=dbatch.batch_code,
                        medicine_id=med.id,
                        medicine_name=med.name,
                        unit=med.unit,
                        source_facility_id=donor.id,
                        source_facility_name=donor.name,
                        target_facility_id=tgt.id,
                        target_facility_name=tgt.name,
                        quantity=max_abs,
                        distance_km=round(dist, 1),
                        days_to_expiry=dte,
                        transfer_type="phc_to_phc",
                        reason=reason,
                        needs_count=stale,
                        needs_count_facilities=stale_names,
                        unit_price=dbatch.unit_price,
                    )
                )
                commit_working_transfer(dbatch, tgt.id, max_abs)
                remaining_at_risk -= max_abs

        # ------------------------------------------------------------------
        # STEP 5c: Fill remaining shortages up to 30 days of cover
        # First from remaining warehouse batches (least shelf life first, >= 15d),
        # then from nearby surplus PHCs (<= 50 km, keeping >= 30d cover) if still in shortage.
        # ------------------------------------------------------------------
        # 5c-i: Warehouse replenishment for PHCs that started in shortage and are still < 30 days cover
        remaining_wh_batches = [
            b
            for b in wh_batches
            if working_batch_qty.get(b.id, 0) > 0
        ]
        remaining_wh_batches.sort(key=lambda b: (b.expiry_date, b.id))

        short_phcs_for_wh = sorted(
            [
                p
                for p in phcs
                if p.id in started_in_shortage
                and demands[p.id] > 0
                and phc_cover(p.id, med.id, demands[p.id]) < policy.target_cover_days
            ],
            key=lambda p: phc_cover(p.id, med.id, demands[p.id]),
        )

        for tgt in short_phcs_for_wh:
            tgt_demand = demands[tgt.id]
            target_units = int(math.ceil(policy.target_cover_days * tgt_demand))

            for wb in remaining_wh_batches:
                avail = working_batch_qty.get(wb.id, 0)
                if avail <= 0:
                    continue
                cur_stock = phc_usable_stock(tgt.id, med.id)
                gap = max(0, target_units - cur_stock)
                if gap <= 0:
                    break

                max_abs = max_absorbable_without_increasing_risk(
                    working_phc_batches.get((tgt.id, med.id), []),
                    candidate_expiry=wb.expiry_date,
                    max_quantity=min(avail, gap),
                    daily_demand=tgt_demand,
                    reference_date=reference_date,
                    unit_price=wb.unit_price,
                )
                if max_abs <= 0:
                    continue

                wh_fac = fac_by_id[wb.facility_id]
                dist = round(haversine_km(wh_fac.lat, wh_fac.lon, tgt.lat, tgt.lon), 1)
                dte = (wb.expiry_date - reference_date).days
                cur_cover = cur_stock / tgt_demand
                stale, stale_names = check_trust(wh_fac.id, tgt.id, med.id)
                reason = (
                    f"{wh_fac.name} tops up {tgt.name} ({_fmt_num(cur_cover)} days of cover) "
                    f"toward {int(policy.target_cover_days)} days using batch expiring in {dte} days."
                )
                suggestions.append(
                    Suggestion(
                        batch_id=wb.id,
                        batch_code=wb.batch_code,
                        medicine_id=med.id,
                        medicine_name=med.name,
                        unit=med.unit,
                        source_facility_id=wh_fac.id,
                        source_facility_name=wh_fac.name,
                        target_facility_id=tgt.id,
                        target_facility_name=tgt.name,
                        quantity=max_abs,
                        distance_km=dist,
                        days_to_expiry=dte,
                        transfer_type="warehouse_to_phc",
                        reason=reason,
                        needs_count=stale,
                        needs_count_facilities=stale_names,
                        unit_price=wb.unit_price,
                    )
                )
                commit_working_transfer(wb, tgt.id, max_abs)

        # 5c-ii: If any PHC is STILL in shortage (< 14d cover) because warehouse ran out,
        # top it up toward 30d cover from nearby surplus PHCs (<= 50 km, donor keeps >= 30d cover).
        still_short = sorted(
            [
                p
                for p in phcs
                if demands[p.id] > 0 and phc_cover(p.id, med.id, demands[p.id]) < policy.shortage_threshold_days
            ],
            key=lambda p: phc_cover(p.id, med.id, demands[p.id]),
        )
        for tgt in still_short:
            tgt_demand = demands[tgt.id]
            target_units = int(math.ceil(policy.target_cover_days * tgt_demand))

            nearby_donors = []
            for donor in phcs:
                if donor.id == tgt.id:
                    continue
                dist = haversine_km(donor.lat, donor.lon, tgt.lat, tgt.lon)
                if dist > policy.max_phc_transfer_km:
                    continue
                donor_floor = int(math.ceil(policy.donor_min_cover_days * demands[donor.id]))
                surplus = phc_usable_stock(donor.id, med.id) - donor_floor
                if surplus > 0:
                    nearby_donors.append((dist, -surplus, donor))

            nearby_donors.sort(key=lambda item: (item[0], item[1]))
            for dist, _, donor in nearby_donors:
                cur_stock = phc_usable_stock(tgt.id, med.id)
                gap = max(0, target_units - cur_stock)
                if gap <= 0:
                    break

                donor_floor = int(math.ceil(policy.donor_min_cover_days * demands[donor.id]))
                donor_batches = sorted(
                    [
                        b
                        for b in working_phc_batches.get((donor.id, med.id), [])
                        if b.id in batch_by_id
                        and working_batch_qty.get(b.id, 0) > 0
                        and (b.expiry_date - reference_date).days >= policy.min_transfer_shelf_life_days
                    ],
                    key=lambda b: (b.expiry_date, b.id),
                )
                for dbatch in donor_batches:
                    cur_stock = phc_usable_stock(tgt.id, med.id)
                    gap = max(0, target_units - cur_stock)
                    donor_surplus = max(0, phc_usable_stock(donor.id, med.id) - donor_floor)
                    avail = working_batch_qty.get(dbatch.id, 0)
                    cap = min(gap, donor_surplus, avail)
                    if cap <= 0:
                        break

                    max_abs = max_absorbable_without_increasing_risk(
                        working_phc_batches.get((tgt.id, med.id), []),
                        candidate_expiry=dbatch.expiry_date,
                        max_quantity=cap,
                        daily_demand=tgt_demand,
                        reference_date=reference_date,
                        unit_price=dbatch.unit_price,
                    )
                    if max_abs <= 0:
                        continue

                    dte = (dbatch.expiry_date - reference_date).days
                    cur_cover = cur_stock / tgt_demand
                    donor_cover = phc_cover(donor.id, med.id, demands[donor.id])
                    stale, stale_names = check_trust(donor.id, tgt.id, med.id)
                    reason = (
                        f"{donor.name} has surplus stock ({_fmt_num(donor_cover)} days of cover) "
                        f"{round(dist, 1)} km away. {tgt.name} has {_fmt_num(cur_cover)} days of cover."
                    )
                    suggestions.append(
                        Suggestion(
                            batch_id=dbatch.id,
                            batch_code=dbatch.batch_code,
                            medicine_id=med.id,
                            medicine_name=med.name,
                            unit=med.unit,
                            source_facility_id=donor.id,
                            source_facility_name=donor.name,
                            target_facility_id=tgt.id,
                            target_facility_name=tgt.name,
                            quantity=max_abs,
                            distance_km=round(dist, 1),
                            days_to_expiry=dte,
                            transfer_type="phc_to_phc",
                            reason=reason,
                            needs_count=stale,
                            needs_count_facilities=stale_names,
                            unit_price=dbatch.unit_price,
                        )
                    )
                    commit_working_transfer(dbatch, tgt.id, max_abs)

    return suggestions


# ---------------------------------------------------------------------------
# Projected Impact (Before vs After Approvals)
# ---------------------------------------------------------------------------

def _summarize_assessments(
    facilities: list[Facility],
    assessments: dict[tuple[str, str], StockAssessment],
) -> dict[str, float | int]:
    phc_ids = {f.id for f in facilities if f.type == "phc"}
    shortage_pairs = [a for (fid, _), a in assessments.items() if fid in phc_ids and a.is_shortage]
    shortage_phcs = {a.facility_id for a in shortage_pairs}
    total_units_at_risk = sum(a.units_at_expiry_risk for a in assessments.values())
    total_value_at_risk = round(sum(a.value_at_risk_inr for a in assessments.values()), 2)
    phc_units_at_risk = sum(a.units_at_expiry_risk for (fid, _), a in assessments.items() if fid in phc_ids)
    phc_value_at_risk = round(sum(a.value_at_risk_inr for (fid, _), a in assessments.items() if fid in phc_ids), 2)
    return {
        "shortage_count": len(shortage_pairs),
        "shortage_phc_count": len(shortage_phcs),
        "units_at_expiry_risk": total_units_at_risk,
        "value_at_risk_inr": total_value_at_risk,
        "phc_units_at_expiry_risk": phc_units_at_risk,
        "phc_value_at_risk_inr": phc_value_at_risk,
    }


def _reconstruct_before_batches(
    batches: list[Batch],
    transfers: list[TransferRecord],
) -> list[Batch]:
    """
    Reconstruct the pre-approval inventory snapshot by undoing physical stock changes
    from already Dispatched / Received transfers (Approved transfers haven't changed
    DB batch rows yet, so ignoring them naturally gives the pre-approval state).
    """
    qty_delta_by_batch: dict[str, int] = {}
    received_deductions: dict[tuple[str, str, str, date], int] = {}

    for t in transfers:
        if t.status in ("Dispatched", "Received"):
            # Add back to source batch
            qty_delta_by_batch[t.batch_id] = qty_delta_by_batch.get(t.batch_id, 0) + t.quantity
        if t.status == "Received" and t.expiry_date is not None:
            # Remove from receiver batch that received this transfer
            key = (t.target_facility_id, t.medicine_id, t.batch_code, t.expiry_date)
            received_deductions[key] = received_deductions.get(key, 0) + t.quantity

    restored: list[Batch] = []
    for b in batches:
        new_qty = b.quantity + qty_delta_by_batch.get(b.id, 0)
        rkey = (b.facility_id, b.medicine_id, b.batch_code, b.expiry_date)
        if rkey in received_deductions and received_deductions[rkey] > 0:
            take = min(new_qty, received_deductions[rkey])
            new_qty -= take
            received_deductions[rkey] -= take
        if new_qty > 0:
            restored.append(
                Batch(
                    id=b.id,
                    facility_id=b.facility_id,
                    medicine_id=b.medicine_id,
                    batch_code=b.batch_code,
                    quantity=new_qty,
                    expiry_date=b.expiry_date,
                    unit_price=b.unit_price,
                    supplier_name=b.supplier_name,
                )
            )
    return restored


def compute_projected_impact(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[Batch],
    consumption: list[ConsumptionRecord],
    verifications: dict[tuple[str, str], date],
    transfers: list[TransferRecord],
    reference_date: date,
    surge_level: float = 0.0,
    policy: PolicyConfig | None = None,
) -> dict[str, dict[str, float | int]]:
    """
    Compute projected Before vs After Approvals metrics:
    - before: inventory state before any approved/dispatched/received transfers
    - after_approvals: inventory state including all Approved, Dispatched, and Received transfers
    - projected_if_all_approved: state if all remaining suggested transfers were also approved
    """
    policy = policy or PolicyConfig()

    # 1. Before approvals (raw stock before executed/approved transfers)
    before_batches = _reconstruct_before_batches(batches, transfers)
    before_assess = assess_network(
        facilities, medicines, before_batches, consumption, verifications, [], reference_date, surge_level, policy
    )

    # 2. After current approvals (current DB batches + active Approved/Dispatched transfers)
    after_assess = assess_network(
        facilities, medicines, batches, consumption, verifications, transfers, reference_date, surge_level, policy
    )

    # 3. Projected if all pending suggestions were also approved
    pending_suggestions = generate_suggestions(
        facilities, medicines, batches, consumption, verifications, transfers, reference_date, surge_level, policy
    )
    batch_by_id = {b.id: b for b in batches}
    simulated_transfers = list(transfers)
    next_id = max((t.id for t in transfers), default=0) + 1
    for s in pending_suggestions:
        sb = batch_by_id.get(s.batch_id)
        simulated_transfers.append(
            TransferRecord(
                id=next_id,
                batch_id=s.batch_id,
                medicine_id=s.medicine_id,
                source_facility_id=s.source_facility_id,
                target_facility_id=s.target_facility_id,
                quantity=s.quantity,
                status="Approved",
                expiry_date=sb.expiry_date if sb else reference_date + timedelta(days=s.days_to_expiry),
                unit_price=s.unit_price,
                batch_code=s.batch_code,
                supplier_name=sb.supplier_name if sb else "",
            )
        )
        next_id += 1

    all_approved_assess = assess_network(
        facilities, medicines, batches, consumption, verifications, simulated_transfers, reference_date, surge_level, policy
    )

    return {
        "before": _summarize_assessments(facilities, before_assess),
        "after_approvals": _summarize_assessments(facilities, after_assess),
        "projected_if_all_approved": _summarize_assessments(facilities, all_approved_assess),
    }
