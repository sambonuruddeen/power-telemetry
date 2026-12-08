from app.ingestion.normalizer import normalize_message
from app.services.readings import canonical_reading

def test_direct_station_payload():
    rows = normalize_message("mesl/inner-galaxy1/pd", {"name":"Inner_Galaxy1", "t":"18:38:25", "mw":"37.90", "v":"127.84", "a":"190.34", "mx":"18.42", "pf":"0.90", "f":"50.07"})
    assert len(rows) == 1
    assert rows[0]["measurements"]["active_power_mw"] == 37.9
    assert rows[0]["measurements"]["voltage_kv"] == 127.84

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

def test_bilateral_transformer_harmonics_reach_canonical_reading():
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
    reading = canonical_reading("phoenix-steel-ikorodu", "pt1", row["received_at"], row["measurements"])

    assert row["equipment_type"] == "transformer"
    assert {key: reading[key] for key in ("tdd", "thdv", "thdia", "thdib", "thdic")} == {
        "tdd": 11.67,
        "thdv": 0.91,
        "thdia": 2.4,
        "thdib": 3.24,
        "thdic": 2.05,
    }

def test_non_json_error_payload_preserved():
    rows = normalize_message("mesl/foo/error", "DFW")
    assert rows[0]["measurement_type"] == "status"
    assert rows[0]["raw_payload"] == "DFW"

def test_error_message_is_not_dropped():
    rows = normalize_message("mesl/device/error", "DFW")
    assert rows[0]["quality_flags"] == ["non_json_payload"]
    assert rows[0]["measurements"]["message"] == "DFW"
