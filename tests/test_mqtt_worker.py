from app.ingestion.mqtt_worker import delivery_key


def test_delivery_key_is_stable_for_redelivery_and_scoped_to_record():
    payload = b'{"mw":"1.0"}'

    assert delivery_key("station/pd", 17, payload, 0) == delivery_key(
        "station/pd", 17, payload, 0
    )
    assert delivery_key("station/pd", 17, payload, 0) != delivery_key(
        "station/pd", 17, payload, 1
    )
    assert delivery_key("station/pd", 17, payload, 0) != delivery_key(
        "station/pd", 18, payload, 0
    )
    assert delivery_key("station/pd", 17, payload, 0) != delivery_key(
        "other/pd", 17, payload, 0
    )
