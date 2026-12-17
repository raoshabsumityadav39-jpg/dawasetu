"""
Unit tests for DawaSetu's pure-Python logic engine (engine.py).

Covers every rule in the specification, including both mandatory test cases:
1. Baseline demand excluding stockout days (10 days, 5 stockout, 50 units -> 10/day).
2. PHC A (500 ORS expiring in 60d, 3/day) -> PHC B (40 ORS expiring in 1 yr, 10/day) => move 320 ORS.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from engine import (
    Batch,
    ConsumptionRecord,
    Facility,
    Medicine,
    PolicyConfig,
    TransferRecord,
    assess_network,
    classify_batch_expiry,
    compute_baseline_demand,
    compute_days_of_cover,
    compute_projected_impact,
    compute_surge_demand,
    generate_suggestions,
    is_shortage,
    max_absorbable_without_increasing_risk,
    needs_stock_count,
    simulate_fefo_expiry,
    validate_transfer_transition,
)

TODAY = date(2026, 12, 18)


def _ors() -> Medicine:
    return Medicine(id="MED-ORS", name="ORS", unit="packets", default_unit_price=8.0, surge_sensitivity=0.9)


def _constant_consumption(
    facility_id: str,
    medicine_id: str,
    daily_qty: int,
    days: int = 60,
) -> list[ConsumptionRecord]:
    return [
        ConsumptionRecord(
            facility_id=facility_id,
            medicine_id=medicine_id,
            date=TODAY - timedelta(days=i),
            quantity_used=daily_qty,
            is_stockout=False,
        )
        for i in range(1, days + 1)
    ]


# ---------------------------------------------------------------------------
# Rule 1: Baseline demand excludes stockout days (REQUIRED TEST CASE #1)
# ---------------------------------------------------------------------------

def test_baseline_demand_excludes_stockout_days():
    """Over 10 days, 5 were stockout days and 50 units were used on the other 5 => 10/day, not 5."""
    records = []
    for day_offset in range(1, 11):
        is_so = day_offset <= 5
        records.append(
            ConsumptionRecord(
                facility_id="PHC-A",
                medicine_id="MED-ORS",
                date=TODAY - timedelta(days=day_offset),
                quantity_used=0 if is_so else 10,
                is_stockout=is_so,
            )
        )
    baseline = compute_baseline_demand(records, reference_date=TODAY, window_days=60)
    assert baseline == pytest.approx(10.0)


def test_baseline_demand_only_uses_last_60_days():
    """Consumption older than 60 days must not pollute the 60-day baseline."""
    old_records = [
        ConsumptionRecord("PHC-A", "MED-ORS", TODAY - timedelta(days=d), 100, False)
        for d in range(61, 121)
    ]
    recent_records = [
        ConsumptionRecord("PHC-A", "MED-ORS", TODAY - timedelta(days=d), 12, False)
        for d in range(1, 61)
    ]
    baseline = compute_baseline_demand(old_records + recent_records, reference_date=TODAY, window_days=60)
    assert baseline == pytest.approx(12.0)


# ---------------------------------------------------------------------------
# Rule 2: Surge demand scaling
# ---------------------------------------------------------------------------

def test_surge_demand_scaling():
    assert compute_surge_demand(10.0, sensitivity=2.5, surge_level=0.0) == pytest.approx(10.0)
    assert compute_surge_demand(10.0, sensitivity=2.5, surge_level=0.5) == pytest.approx(22.5)
    assert compute_surge_demand(10.0, sensitivity=2.5, surge_level=1.0) == pytest.approx(35.0)
    # Clamping outside [0, 1]
    assert compute_surge_demand(10.0, sensitivity=1.0, surge_level=2.0) == pytest.approx(20.0)


# ---------------------------------------------------------------------------
# Rule 3 & 4: FEFO expiry risk, quarantine exclusion, days of cover & shortage
# ---------------------------------------------------------------------------

def test_fefo_expiry_risk_and_quarantine():
    batches = [
        # Already expired -> Quarantine, not usable, 0 usable risk
        Batch("B-EXP", "PHC-A", "MED-ORS", "EXP1", 100, TODAY - timedelta(days=5), 8.0, "Sup"),
        # Expiring in 60 days: at 3/day, uses 180 -> 320 at risk
        Batch("B-60", "PHC-A", "MED-ORS", "B60", 500, TODAY + timedelta(days=60), 8.0, "Sup"),
        # Expiring in 120 days: days 60..120 = 60 more days -> uses 180 of 200 -> 20 at risk
        Batch("B-120", "PHC-A", "MED-ORS", "B120", 200, TODAY + timedelta(days=120), 8.0, "Sup"),
    ]
    risks, total_unused = simulate_fefo_expiry(batches, daily_demand=3.0, reference_date=TODAY)
    by_id = {r.batch_id: r for r in risks}

    assert by_id["B-EXP"].usable is False
    assert by_id["B-60"].at_risk_units == 320
    assert by_id["B-120"].at_risk_units == 20
    assert total_unused == pytest.approx(340.0)


def test_days_of_cover_and_shortage():
    assert compute_days_of_cover(40, 10.0) == pytest.approx(4.0)
    assert is_shortage(40, 10.0, threshold_days=14.0) is True
    assert is_shortage(140, 10.0, threshold_days=14.0) is False


# ---------------------------------------------------------------------------
# Rule 5 & 6: MANDATORY TEST CASE (PHC A -> PHC B = move 320 ORS)
# ---------------------------------------------------------------------------

def test_mandatory_phc_to_phc_320_ors():
    """
    surge_level 0.
    PHC A: 500 ORS expiring in 60 days, uses 3/day.
    PHC B: 40 ORS expiring in 1 year, uses 10/day.
    Within 50 km, no warehouse stock, no other PHCs.
    Expected: move 320 ORS from A to B.
    """
    ors = _ors()
    phc_a = Facility("PHC-A", "PHC A", "phc", 22.75, 77.72)
    phc_b = Facility("PHC-B", "PHC B", "phc", 22.85, 77.80)  # ~13.8 km away (< 50 km)

    batches = [
        Batch("B-A", "PHC-A", ors.id, "ORS-A1", 500, TODAY + timedelta(days=60), 8.0, "MedLife"),
        Batch("B-B", "PHC-B", ors.id, "ORS-B1", 40, TODAY + timedelta(days=365), 8.0, "MedLife"),
    ]
    consumption = (
        _constant_consumption("PHC-A", ors.id, 3)
        + _constant_consumption("PHC-B", ors.id, 10)
    )
    verifications = {
        ("PHC-A", ors.id): TODAY - timedelta(days=2),
        ("PHC-B", ors.id): TODAY - timedelta(days=2),
    }

    suggestions = generate_suggestions(
        facilities=[phc_a, phc_b],
        medicines=[ors],
        batches=batches,
        consumption=consumption,
        verifications=verifications,
        transfers=[],
        reference_date=TODAY,
        surge_level=0.0,
    )

    assert len(suggestions) == 1
    s = suggestions[0]
    assert s.source_facility_id == "PHC-A"
    assert s.target_facility_id == "PHC-B"
    assert s.quantity == 320
    assert s.transfer_type == "phc_to_phc"
    assert s.needs_count is False
    assert "320 ORS" in s.reason
    assert "60 days" in s.reason
    assert "3/day" in s.reason
    assert "4 days of cover" in s.reason


# ---------------------------------------------------------------------------
# Rule 5 constraints: distance > 50km, <15d shelf life, receiver risk cap,
# warehouse FEFO priority, donor 30d floor, no double allocation
# ---------------------------------------------------------------------------

def test_phc_to_phc_respects_50km_limit():
    ors = _ors()
    phc_a = Facility("PHC-A", "PHC A", "phc", 22.75, 77.72)
    phc_far = Facility("PHC-FAR", "PHC Far", "phc", 23.40, 77.72)  # ~72 km (> 50 km)

    batches = [
        Batch("B-A", "PHC-A", ors.id, "ORS-A1", 500, TODAY + timedelta(days=60), 8.0, "MedLife"),
        Batch("B-F", "PHC-FAR", ors.id, "ORS-F1", 40, TODAY + timedelta(days=365), 8.0, "MedLife"),
    ]
    consumption = _constant_consumption("PHC-A", ors.id, 3) + _constant_consumption("PHC-FAR", ors.id, 10)
    verifications = {("PHC-A", ors.id): TODAY, ("PHC-FAR", ors.id): TODAY}

    suggestions = generate_suggestions(
        [phc_a, phc_far], [ors], batches, consumption, verifications, [], TODAY, surge_level=0.0
    )
    assert suggestions == []


def test_never_send_batch_under_15_days_or_expired():
    ors = _ors()
    wh = Facility("WH-1", "District Warehouse", "warehouse", 22.75, 77.72)
    phc = Facility("PHC-B", "PHC B", "phc", 22.80, 77.75)

    batches = [
        Batch("B-EXP", "WH-1", ors.id, "EXP", 300, TODAY - timedelta(days=2), 8.0, "MedLife"),
        Batch("B-14D", "WH-1", ors.id, "D14", 300, TODAY + timedelta(days=14), 8.0, "MedLife"),
        Batch("B-B", "PHC-B", ors.id, "B1", 20, TODAY + timedelta(days=200), 8.0, "MedLife"),
    ]
    consumption = _constant_consumption("PHC-B", ors.id, 10)
    verifications = {("PHC-B", ors.id): TODAY}

    suggestions = generate_suggestions(
        [wh, phc], [ors], batches, consumption, verifications, [], TODAY, surge_level=0.0
    )
    assert suggestions == []


def test_warehouse_sends_least_shelf_life_first_and_never_increases_receiver_risk():
    ors = _ors()
    wh = Facility("WH-1", "District Warehouse", "warehouse", 22.75, 77.72)
    phc = Facility("PHC-B", "PHC B", "phc", 22.80, 77.75)

    # PHC-B uses 10/day, has 30 units (3 days cover). Needs 270 more to reach 30d cover (300).
    # WH has 250 units expiring in 20 days -> PHC-B can only consume 200 of those before day 20!
    # So WH must send 200 (not 250) from B-20D, and then 70 from B-200D to reach 30d cover.
    batches = [
        Batch("B-200D", "WH-1", ors.id, "LONG", 500, TODAY + timedelta(days=200), 8.0, "MedLife"),
        Batch("B-20D", "WH-1", ors.id, "SHORT", 250, TODAY + timedelta(days=20), 8.0, "MedLife"),
        Batch("B-B", "PHC-B", ors.id, "B1", 30, TODAY + timedelta(days=250), 8.0, "MedLife"),
    ]
    consumption = _constant_consumption("PHC-B", ors.id, 10)
    verifications = {("PHC-B", ors.id): TODAY}

    suggestions = generate_suggestions(
        [wh, phc], [ors], batches, consumption, verifications, [], TODAY, surge_level=0.0
    )
    assert len(suggestions) == 2
    assert suggestions[0].batch_id == "B-20D"
    assert suggestions[0].quantity == 200  # Capped at 20d * 10/day so receiver gets 0 expiry risk
    assert suggestions[1].batch_id == "B-200D"
    assert suggestions[1].quantity == 70   # Tops up remaining gap to 300 (30 days cover)


def test_no_double_allocation_when_transfer_approved():
    """Once a transfer is Approved, reserved & incoming units must prevent re-suggesting them."""
    ors = _ors()
    phc_a = Facility("PHC-A", "PHC A", "phc", 22.75, 77.72)
    phc_b = Facility("PHC-B", "PHC B", "phc", 22.85, 77.80)

    batches = [
        Batch("B-A", "PHC-A", ors.id, "ORS-A1", 500, TODAY + timedelta(days=60), 8.0, "MedLife"),
        Batch("B-B", "PHC-B", ors.id, "ORS-B1", 40, TODAY + timedelta(days=365), 8.0, "MedLife"),
    ]
    consumption = _constant_consumption("PHC-A", ors.id, 3) + _constant_consumption("PHC-B", ors.id, 10)
    verifications = {("PHC-A", ors.id): TODAY, ("PHC-B", ors.id): TODAY}

    approved = [
        TransferRecord(
            id=1,
            batch_id="B-A",
            medicine_id=ors.id,
            source_facility_id="PHC-A",
            target_facility_id="PHC-B",
            quantity=320,
            status="Approved",
            expiry_date=TODAY + timedelta(days=60),
            unit_price=8.0,
        )
    ]

    suggestions = generate_suggestions(
        [phc_a, phc_b], [ors], batches, consumption, verifications, approved, TODAY, surge_level=0.0
    )
    assert suggestions == []


# ---------------------------------------------------------------------------
# Rule 7 & 8: Transfer transitions & 'Needs count' approval block
# ---------------------------------------------------------------------------

def test_needs_count_blocks_approval():
    assert needs_stock_count(TODAY - timedelta(days=7), TODAY) is False
    assert needs_stock_count(TODAY - timedelta(days=8), TODAY) is True
    assert needs_stock_count(None, TODAY) is True

    ok, msg = validate_transfer_transition("Pending", "Approved", needs_count=True)
    assert ok is False
    assert "Needs count" in msg

    ok2, _ = validate_transfer_transition("Pending", "Approved", needs_count=False)
    assert ok2 is True
    assert validate_transfer_transition("Approved", "Dispatched")[0] is True
    assert validate_transfer_transition("Dispatched", "Received")[0] is True
    assert validate_transfer_transition("Received", "Approved")[0] is False


# ---------------------------------------------------------------------------
# Rule 9: Expiry classification & Projected Impact
# ---------------------------------------------------------------------------

def test_expiry_alert_buckets():
    assert classify_batch_expiry(TODAY, TODAY) == "expired"
    assert classify_batch_expiry(TODAY - timedelta(days=1), TODAY) == "expired"
    assert classify_batch_expiry(TODAY + timedelta(days=30), TODAY) == "alert_30"
    assert classify_batch_expiry(TODAY + timedelta(days=45), TODAY) == "alert_60"
    assert classify_batch_expiry(TODAY + timedelta(days=89), TODAY) == "alert_90"
    assert classify_batch_expiry(TODAY + timedelta(days=91), TODAY) == "ok"


def test_projected_impact_before_vs_after():
    ors = _ors()
    phc_a = Facility("PHC-A", "PHC A", "phc", 22.75, 77.72)
    phc_b = Facility("PHC-B", "PHC B", "phc", 22.85, 77.80)
    batches = [
        Batch("B-A", "PHC-A", ors.id, "ORS-A1", 500, TODAY + timedelta(days=60), 8.0, "MedLife"),
        Batch("B-B", "PHC-B", ors.id, "ORS-B1", 40, TODAY + timedelta(days=365), 8.0, "MedLife"),
    ]
    consumption = _constant_consumption("PHC-A", ors.id, 3) + _constant_consumption("PHC-B", ors.id, 10)
    verifications = {("PHC-A", ors.id): TODAY, ("PHC-B", ors.id): TODAY}

    approved = [
        TransferRecord(
            id=1,
            batch_id="B-A",
            medicine_id=ors.id,
            source_facility_id="PHC-A",
            target_facility_id="PHC-B",
            quantity=320,
            status="Approved",
            expiry_date=TODAY + timedelta(days=60),
            unit_price=8.0,
        )
    ]

    impact = compute_projected_impact(
        [phc_a, phc_b], [ors], batches, consumption, verifications, approved, TODAY, surge_level=0.0
    )
    assert impact["before"]["shortage_count"] == 1
    assert impact["before"]["units_at_expiry_risk"] == 320
    assert impact["before"]["value_at_risk_inr"] == pytest.approx(320 * 8.0)

    assert impact["after_approvals"]["shortage_count"] == 0
    assert impact["after_approvals"]["units_at_expiry_risk"] == 0
    assert impact["after_approvals"]["value_at_risk_inr"] == pytest.approx(0.0)


def test_donor_always_keeps_at_least_30_days_of_cover():
    """Even if a donor has at-risk units, it must retain at least 30 days of cover."""
    ors = _ors()
    phc_a = Facility("PHC-A", "PHC A", "phc", 22.75, 77.72)
    phc_b = Facility("PHC-B", "PHC B", "phc", 22.80, 77.75)

    # PHC-A uses 10/day -> 30-day floor = 300 units.
    # Batch has 350 units expiring in 20 days -> at-risk = 350 - 200 = 150,
    # BUT donor must keep >= 300 units, so max transferable = 350 - 300 = 50!
    batches = [
        Batch("B-A", "PHC-A", ors.id, "ORS-A1", 350, TODAY + timedelta(days=20), 8.0, "MedLife"),
        Batch("B-B", "PHC-B", ors.id, "ORS-B1", 20, TODAY + timedelta(days=365), 8.0, "MedLife"),
    ]
    consumption = _constant_consumption("PHC-A", ors.id, 10) + _constant_consumption("PHC-B", ors.id, 10)
    verifications = {("PHC-A", ors.id): TODAY, ("PHC-B", ors.id): TODAY}

    suggestions = generate_suggestions(
        [phc_a, phc_b], [ors], batches, consumption, verifications, [], TODAY, surge_level=0.0
    )
    assert len(suggestions) == 1
    assert suggestions[0].quantity == 50


def test_cascading_fefo_risk_prevented_at_receiver():
    """Sending an earlier-expiring batch must not push receiver's existing batch past expiry."""
    # Receiver uses 10/day and already has 250 units expiring in 30 days (consumes days 0..25 -> 0 risk).
    # If we send a 20-day batch, receiver can only absorb 50 units (days 0..5),
    # pushing the 30-day batch to days 5..30 (still 0 risk). Any more than 50 would cause the 30-day batch to expire!
    existing = [Batch("B-EX", "PHC-B", "MED-ORS", "EX1", 250, TODAY + timedelta(days=30), 8.0, "Sup")]
    max_q = max_absorbable_without_increasing_risk(
        receiver_batches=existing,
        candidate_expiry=TODAY + timedelta(days=20),
        max_quantity=200,
        daily_demand=10.0,
        reference_date=TODAY,
    )
    assert max_q == 50

