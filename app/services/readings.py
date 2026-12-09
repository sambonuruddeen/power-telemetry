from datetime import datetime, timedelta, timezone
import math
from typing import Any


READING_FIELDS = {
    "mw": ("active_power_mw", "mw"),
    "kv": ("voltage_kv", "kv"),
    "mvar": ("reactive_power_mvar", "mvar"),
    "pf": ("power_factor", "pf", "power factor", "powerfactor", "cosphi", "cos_phi", "cos φ"),
    "hz": ("frequency_hz", "hz", "f"),
    "tdd": ("total_demand_distortion", "tdd"),
    "thdv": ("voltage_thd", "thdv"),
    "thdia": ("current_thd_a", "thdia"),
    "thdib": ("current_thd_b", "thdib"),
    "thdic": ("current_thd_c", "thdic"),
}


def explicit_isoformat(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _measurement_value(measurements: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    for alias in aliases:
        if alias in measurements:
            return measurements[alias]

    # Read legacy records whose source key used different case or separators.
    compact = {
        "".join(character for character in str(key).casefold() if character.isalnum() or character == "φ"): value
        for key, value in measurements.items()
    }
    for alias in aliases:
        normalized_alias = "".join(character for character in alias.casefold() if character.isalnum() or character == "φ")
        if normalized_alias in compact:
            return compact[normalized_alias]
    return None


def canonical_reading(
    station_id: str | None,
    unit_id: str | None,
    ts: datetime | str | None,
    measurements: dict[str, Any] | None,
) -> dict[str, Any]:
    measurements = measurements or {}
    reading: dict[str, Any] = {
        "station_id": station_id,
        "unit_id": unit_id,
        "ts": explicit_isoformat(ts),
    }
    for field, aliases in READING_FIELDS.items():
        value = _measurement_value(measurements, aliases)
        number = _number(value)
        if field == "pf" and number is not None and not -1 <= number <= 1:
            number = None
        reading[field] = number
    return reading


def aligned_history_series(units, rows, start: datetime, end: datetime, resolution: int, station_id: str):
    step = timedelta(minutes=resolution)
    bucket_count = int((end - start) // step) + 1
    fields = tuple(READING_FIELDS)
    values_by_unit = {
        unit.id: {field: [None] * bucket_count for field in fields} for unit in units
    }
    for row in rows:
        bucket = min(int((row.received_at - start) // step), bucket_count - 1)
        target = values_by_unit[row.equipment_id]
        canonical = canonical_reading(station_id, row.equipment_external_id, row.received_at, row.measurements)
        for field in fields:
            target[field][bucket] = canonical[field]
    return [{
        "unit_id": unit.external_id,
        "equipment_type": unit.equipment_type,
        "series": values_by_unit[unit.id],
    } for unit in units]
