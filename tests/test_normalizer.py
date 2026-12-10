from app.ingestion.normalizer import normalize_message
from app.services.readings import canonical_reading

def test_direct_station_payload():
    rows = normalize_message("mesl/inner-galaxy1/pd", {"name":"Inner_Galaxy1", "t":"18:38:25", "mw":"37.90", "v":"127.84", "a":"190.34", "mx":"18.42", "pf":"0.90", "f":"50.07"})
    assert len(rows) == 1
    assert rows[0]["measurements"]["active_power_mw"] == 37.9
    assert rows[0]["measurements"]["voltage_kv"] == 127.84

def test_gazaoua_direct_station_payload_uses_kv_without_scaling():
    rows = normalize_message(
        "mesl/gazaoua/pd",
        {"name": "Gazaoua", "t": "18:38:25", "mw": "37.90", "v": "127.84"},
    )

    assert len(rows) == 1
    assert rows[0]["measurement_type"] == "direct"
    assert rows[0]["equipment_external_id"] is None
    reading = canonical_reading("gazaoua", "main", rows[0]["received_at"], rows[0]["measurements"])
    assert reading["unit_id"] == "main"
    assert reading["mw"] == 37.9
    assert reading["kv"] == 127.84

def test_units_lines_transformers_and_nan():
    payload = {"id":"x", "t":"18:00:00", "units":[{"id":"gt1", "pd":{"mw":"1.5", "pf":"nan"}}]}
    rows = normalize_message("ps/x/pd", payload)
    assert rows[0]["equipment_type"] == "generator"
    assert rows[0]["measurements"]["power_factor"] is None

def test_transformer_and_out_of_range_flag():
    payload = {"id":"x", "transformers":[{"id":"t1", "td":{"mw":"1", "pf":"1.3"}}]}
    rows = normalize_message("x/pd", payload)
    assert rows[0]["equipment_type"] == "transformer"
    assert "power_factor_out_of_expected_range" in rows[0]["quality_flags"]

def test_line_payload_is_normalized():
    rows = normalize_message(
        "glml/ogun/pd",
        {"id": "glml", "lines": [{"id": "line1", "pd": {"mw": "2.5", "V": "33"}}]},
    )

    assert rows[0]["equipment_type"] == "line"
    assert rows[0]["equipment_external_id"] == "line1"
    assert rows[0]["measurements"] == {"active_power_mw": 2.5, "voltage_kv": 33.0}

def test_bilateral_transformer_harmonics_remain_normalized_metadata():
    payload = {
        "id": "pheonix",
        "t": "12:9:20",
        "transformers": [{"id": "pt1", "td": {
            "mw": "1.60", "A": "8.95", "V": "130.42", "mvar": "-1.23",
            "pf": "0.79", "f": "50.10", "tdd": "11.67", "thdv": "0.91",
            "thdia": "2.40", "thdib": "3.24", "thdic": "2.05",
        }}],
    }
    row = normalize_message("ndphc/pheonix/ogun/pd", payload)[0]

    assert row["equipment_type"] == "transformer"
    assert {key: row["measurements"][key] for key in (
        "total_demand_distortion", "voltage_thd", "current_thd_a",
        "current_thd_b", "current_thd_c",
    )} == {
        "total_demand_distortion": 11.67,
        "voltage_thd": 0.91,
        "current_thd_a": 2.4,
        "current_thd_b": 3.24,
        "current_thd_c": 2.05,
    }


def test_power_factor_aliases_reach_the_canonical_api_field():
    for key in ("PF", "Power Factor", "powerFactor", "cosphi", "cos_phi", "cos φ"):
        rows = normalize_message(
            "station/unit/pd",
            {"units": [{"id": "unit1", "pd": {key: "0.95"}}]},
        )

        assert rows[0]["measurements"]["power_factor"] == 0.95
        reading = canonical_reading("station", "unit1", rows[0]["received_at"], rows[0]["measurements"])
        assert reading["pf"] == 0.95

def test_non_json_error_payload_preserved():
    rows = normalize_message("mesl/foo/error", "DFW")
    assert rows[0]["measurement_type"] == "status"
    assert rows[0]["raw_payload"] == "DFW"

def test_error_message_is_not_dropped():
    rows = normalize_message("mesl/device/error", "DFW")
    assert rows[0]["quality_flags"] == ["non_json_payload"]
    assert rows[0]["measurements"]["message"] == "DFW"
