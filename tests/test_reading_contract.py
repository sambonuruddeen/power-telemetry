from datetime import datetime, timezone
from types import SimpleNamespace
import re

from app.api.routes import station_type
from app.services.readings import aligned_history_series, canonical_reading


def test_canonical_reading_projects_measurements_and_preserves_zero():
    reading = canonical_reading(
        "kashimbila",
        "unit1",
        datetime(2026, 12, 7, 13, 5, tzinfo=timezone.utc),
        {
            "active_power_mw": "0",
            "voltage_kv": 6.43,
            "reactive_power_mvar": "0.53",
            "power_factor": "-0.998",
            "frequency_hz": 50.02,
        },
    )

    assert reading == {
        "station_id": "kashimbila",
        "unit_id": "unit1",
        "ts": "2026-12-07T13:05:00+00:00",
        "mw": 0.0,
        "kv": 6.43,
        "mvar": 0.53,
        "pf": -0.998,
        "hz": 50.02,
    }
    for field in ("mw", "kv", "mvar", "pf", "hz"):
        assert isinstance(reading[field], (int, float)) and not isinstance(reading[field], bool)
    assert re.search(r"[+-]\d{2}:?\d{2}$", reading["ts"])


def test_naive_timestamp_is_projected_as_explicit_utc_offset():
    reading = canonical_reading(
        "kashimbila",
        "unit1",
        datetime(2026, 12, 7, 14, 5),
        {},
    )

    assert reading["ts"].endswith("+00:00")


def test_canonical_reading_uses_null_for_invalid_values_and_pf_out_of_range():
    reading = canonical_reading(
        "station",
        "unit1",
        "2026-12-07T14:05:00+01:00",
        {"active_power_mw": "nan", "power_factor": 1.2},
    )

    assert reading["mw"] is None
    assert reading["pf"] is None
    assert reading["ts"].endswith("+01:00")
    assert reading["kv"] is None


def test_canonical_reading_accepts_legacy_power_factor_key_spellings():
    for key in ("Power Factor", "powerFactor", "cosphi", "cos_phi", "cos φ"):
        reading = canonical_reading("station", "unit1", None, {key: "0.95"})
        assert reading["pf"] == 0.95


def test_canonical_reading_rejects_nonfinite_and_out_of_range_measurements():
    reading = canonical_reading(
        "station",
        "unit1",
        "2026-12-07T14:05:00+01:00",
        {
        "active_power_mw": "inf",
        "voltage_kv": True,
        "reactive_power_mvar": "nan",
        "power_factor": "-1.01",
        "frequency_hz": "50.02",
        },
    )

    assert reading["mw"] is None
    assert reading["kv"] is None
    assert reading["mvar"] is None
    assert reading["pf"] is None
    assert isinstance(reading["hz"], float)
    assert reading["hz"] == 50.02


def test_station_type_is_limited_to_documented_enum():
    assert station_type("gas") == "gas"
    assert station_type("hydro") == "hydro"
    assert station_type("steam") == "steam"
    assert station_type(None) == "other"
    assert station_type("nuclear") == "other"


def test_history_series_aligns_buckets_and_leaves_silent_buckets_null():
    start = datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 7, 14, 2, tzinfo=timezone.utc)
    unit = SimpleNamespace(id="equipment-id", external_id="unit1", equipment_type="generator")
    rows = [
        SimpleNamespace(equipment_id="equipment-id", equipment_external_id="unit1", received_at=start,
                        measurements={"active_power_mw": 4.0, "total_demand_distortion": 1.1}),
        SimpleNamespace(equipment_id="equipment-id", equipment_external_id="unit1",
                        received_at=datetime(2026, 12, 7, 14, 1, 30, tzinfo=timezone.utc),
                        measurements={"active_power_mw": 5.0}),
    ]

    result = aligned_history_series([unit], rows, start, end, 1, "station")

    assert result[0]["unit_id"] == "unit1"
    assert set(result[0]) == {"unit_id", "series"}
    assert result[0]["series"]["mw"] == [4.0, 5.0, None]
    assert set(result[0]["series"]) == {"mw", "kv", "mvar", "pf", "hz"}
    assert len(result[0]["series"]["hz"]) == 3
