import pytest

from app.core.config import settings
from app.ingestion.mqtt_worker import delivery_key
from app.ingestion.mqtt_worker import ensure_stream_capacity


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


class FakeRedis:
    def __init__(self, group_info, stream_length, pending_message_id=None):
        self.group_info = group_info
        self.stream_length = stream_length
        self.pending_message_id = pending_message_id
        self.trim_calls = []

    def xinfo_groups(self, _stream):
        return [self.group_info]

    def xlen(self, _stream):
        return self.stream_length

    def xpending_range(self, *_args):
        if self.pending_message_id is None:
            return []
        return [{"message_id": self.pending_message_id}]

    def xtrim(self, _stream, minid, approximate):
        self.trim_calls.append((minid, approximate))
        self.stream_length = 1


def test_stream_capacity_trims_retained_acknowledged_entries(monkeypatch):
    monkeypatch.setattr(settings, "redis_stream_maxlen", 1_000_000)
    monkeypatch.setattr(settings, "redis_ingest_backpressure_threshold", 950_000)
    redis = FakeRedis(
        {
            "name": settings.redis_ingest_group,
            "pending": 0,
            "lag": 0,
            "last-delivered-id": "1000004-0",
        },
        stream_length=1_000_004,
    )

    ensure_stream_capacity(redis, record_count=2)

    assert redis.trim_calls == [("1000004-0", False)]
    assert redis.stream_length == 1


def test_stream_capacity_reclaims_legacy_entries_when_group_lag_is_unknown(monkeypatch):
    monkeypatch.setattr(settings, "redis_stream_maxlen", 1_000_000)
    monkeypatch.setattr(settings, "redis_ingest_backpressure_threshold", 950_000)
    redis = FakeRedis(
        {
            "name": settings.redis_ingest_group,
            "pending": 0,
            "lag": None,
            "last-delivered-id": "949999-0",
        },
        stream_length=949_999,
    )

    ensure_stream_capacity(redis, record_count=1)

    assert redis.trim_calls == [("949999-0", False)]
    assert redis.stream_length == 1


def test_stream_capacity_preserves_pending_entries_and_applies_backpressure(monkeypatch):
    monkeypatch.setattr(settings, "redis_stream_maxlen", 10)
    monkeypatch.setattr(settings, "redis_ingest_backpressure_threshold", 5)
    redis = FakeRedis(
        {
            "name": settings.redis_ingest_group,
            "pending": 2,
            "lag": 2,
            "last-delivered-id": "4-0",
        },
        stream_length=4,
        pending_message_id="2-0",
    )

    with pytest.raises(RuntimeError, match="backpressure threshold"):
        ensure_stream_capacity(redis, record_count=1)

    assert redis.trim_calls == []


def test_stream_capacity_fails_closed_when_consumer_group_is_missing():
    redis = FakeRedis(
        {"name": "another-group", "pending": 0, "lag": 0, "last-delivered-id": "0-0"},
        stream_length=0,
    )

    with pytest.raises(RuntimeError, match="does not exist"):
        ensure_stream_capacity(redis, record_count=1)
