from datetime import datetime, timezone
from typing import Any

ALIASES = {
    "mw": "active_power_mw",
    "a": "current_a",
    "v": "voltage_kv",
    "mx": "reactive_power_mvar",
    "mvar": "reactive_power_mvar",
    "pf": "power_factor",
    "powerfactor": "power_factor",
    "cosphi": "power_factor",
    "cosφ": "power_factor",
    "f": "frequency_hz",
    "tdd": "total_demand_distortion",
    "thdv": "voltage_thd",
    "thdia": "current_thd_a",
    "thdib": "current_thd_b",
    "thdic": "current_thd_c",
}
COLLECTIONS = {"units": "generator", "lines": "line", "transformers": "transformer"}
VALUE_KEYS = ("pd", "td", "gd", "d")

def numeric(value: Any):
    if value is None: return None
    if isinstance(value, bool): return value
    if isinstance(value, (int, float)): return float(value)
    if isinstance(value, str):
        if value.strip().lower() in {"nan", "none", "null", ""}: return None
        try: return float(value.strip())
        except ValueError: return value
    return value

def normalize_measurements(raw: dict) -> tuple[dict, list[str]]:
    result, flags = {}, []
    for key, value in raw.items():
        raw_name = str(key).strip().casefold()
        compact_name = "".join(character for character in raw_name if character.isalnum() or character == "φ")
        name = ALIASES.get(compact_name, raw_name)
        val = numeric(value)
        result[name] = val
        if isinstance(val, (int, float)):
            if name == "power_factor" and abs(val) > 1.0: flags.append("power_factor_out_of_expected_range")
            if name == "frequency_hz" and not 45 <= val <= 55: flags.append("frequency_out_of_expected_range")
    return result, sorted(set(flags))

def normalize_message(topic: str, payload: Any, received_at: datetime | None = None) -> list[dict]:
    received_at = received_at or datetime.now(timezone.utc)
    if not isinstance(payload, dict):
        return [{"topic": topic, "source_id": None, "equipment_external_id": None, "equipment_type": "station", "measurement_type": "status", "measurements": {"message": str(payload)}, "source_time": None, "received_at": received_at.isoformat(), "quality_flags": ["non_json_payload"], "raw_payload": payload}]
    source_id = payload.get("id") or payload.get("name")
    source_time = payload.get("t")
    records = []
    collection_found = False
    for collection, equipment_type in COLLECTIONS.items():
        items = payload.get(collection)
        if isinstance(items, list):
            collection_found = True
            for item in items:
                if not isinstance(item, dict): continue
                external_id = str(item.get("id")) if item.get("id") is not None else None
                value_key = next((k for k in VALUE_KEYS if isinstance(item.get(k), dict)), None)
                raw_measurements = item.get(value_key, {}) if value_key else {}
                measurements, flags = normalize_measurements(raw_measurements)
                records.append({"topic": topic, "source_id": str(source_id) if source_id else None, "equipment_external_id": external_id, "equipment_type": equipment_type, "measurement_type": value_key or "unknown", "measurements": measurements, "source_time": str(source_time) if source_time is not None else None, "received_at": received_at.isoformat(), "quality_flags": flags, "raw_payload": payload})
    if not collection_found:
        direct = {k: v for k, v in payload.items() if k not in {"id", "name", "t", "status", "error"}}
        if direct:
            measurements, flags = normalize_measurements(direct)
            records.append({"topic": topic, "source_id": str(source_id) if source_id else None, "equipment_external_id": None, "equipment_type": "station", "measurement_type": "direct", "measurements": measurements, "source_time": str(source_time) if source_time is not None else None, "received_at": received_at.isoformat(), "quality_flags": flags, "raw_payload": payload})
        else:
            records.append({"topic": topic, "source_id": str(source_id) if source_id else None, "equipment_external_id": None, "equipment_type": "station", "measurement_type": "status", "measurements": {"status": payload.get("status", payload.get("error", "message"))}, "source_time": str(source_time) if source_time is not None else None, "received_at": received_at.isoformat(), "quality_flags": [], "raw_payload": payload})
    return records
