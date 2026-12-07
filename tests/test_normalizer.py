from app.ingestion.normalizer import normalize_message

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

def test_non_json_error_payload_preserved():
    rows = normalize_message("mesl/foo/error", "DFW")
    assert rows[0]["measurement_type"] == "status"
    assert rows[0]["raw_payload"] == "DFW"

def test_error_message_is_not_dropped():
    rows = normalize_message("mesl/device/error", "DFW")
    assert rows[0]["quality_flags"] == ["non_json_payload"]
    assert rows[0]["measurements"]["message"] == "DFW"
