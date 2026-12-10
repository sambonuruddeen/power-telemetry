import asyncio
import json
import uuid
from types import SimpleNamespace

from app.ingestion import persistence_worker
from app.ingestion.normalizer import normalize_message
from app.models.entities import Equipment, Station, TelemetryReading


class FakeDatabase:
    def __init__(self, mapping, station):
        self.mapping = mapping
        self.station = station
        self.scalar_results = [mapping, uuid.uuid4()]
        self.added = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def begin(self):
        return self

    def begin_nested(self):
        return self

    async def scalar(self, _query):
        return self.scalar_results.pop(0)

    async def execute(self, _query):
        return None

    async def get(self, model, _key):
        if model is Station:
            return self.station
        return None

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        for row in self.added:
            if isinstance(row, Equipment):
                row.id = uuid.uuid4()

class FakeRedis:
    def __init__(self):
        self.published = []
        self.hashes = {}
        self.pipelines = []

    def pipeline(self, transaction):
        pipeline = FakeRedisPipeline(transaction)
        self.pipelines.append(pipeline)
        return pipeline

    async def publish(self, channel, value):
        self.published.append((channel, json.loads(value)))

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    async def expire(self, *_args):
        return True

    async def set(self, *_args, **_kwargs):
        return True


class FakeRedisPipeline:
    def __init__(self, transaction):
        self.transaction = transaction
        self.commands = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def xack(self, *args):
        self.commands.append(("xack", args))

    def xdel(self, *args):
        self.commands.append(("xdel", args))

    def xadd(self, *args):
        self.commands.append(("xadd", args))

    def delete(self, *args):
        self.commands.append(("delete", args))

    async def execute(self):
        return []


def test_persist_creates_main_equipment_and_publishes_matching_reading(monkeypatch):
    station_id = uuid.uuid4()
    station = SimpleNamespace(
        id=station_id,
        code="gazaoua",
        name="Gazaoua",
        classification="genco",
        location="Niger",
    )
    mapping = SimpleNamespace(station_id=station_id)
    db = FakeDatabase(mapping, station)
    fake_redis = FakeRedis()
    monkeypatch.setattr(persistence_worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(persistence_worker, "redis", fake_redis)
    record = normalize_message(
        "mesl/gazaoua/pd",
        {"name": "Gazaoua", "t": "18:38:25", "mw": "37.90"},
    )[0]
    record["ingest_event_id"] = "0-1"

    asyncio.run(persistence_worker.persist(record))

    telemetry_event = next(
        event for _, event in fake_redis.published if event["event"] == "telemetry.updated"
    )
    assert record["equipment_external_id"] == "main"
    assert record["equipment_id"] is not None
    assert set(telemetry_event["data"]) == {
        "station_id", "unit_id", "ts", "mw", "kv", "mvar", "pf", "hz",
    }
    assert telemetry_event["data"]["unit_id"] == "main"
    assert telemetry_event["data"]["mw"] == 37.9
    assert json.loads(next(iter(fake_redis.hashes.values()))["station:main"])["equipment_id"] == record["equipment_id"]


def test_persist_batch_commits_and_publishes_without_changing_event_shape(monkeypatch):
    station_id = uuid.uuid4()
    station = SimpleNamespace(
        id=station_id,
        code="gazaoua",
        name="Gazaoua",
        classification="genco",
        location="Niger",
    )
    mapping = SimpleNamespace(station_id=station_id)
    db = FakeDatabase(mapping, station)
    fake_redis = FakeRedis()
    monkeypatch.setattr(persistence_worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(persistence_worker, "redis", fake_redis)
    record = normalize_message("mesl/gazaoua/pd", {"mw": "37.90"})[0]
    record["ingest_event_id"] = "stable-delivery-1"

    successful, failed = asyncio.run(
        persistence_worker.persist_batch([("stream-1", record)])
    )

    assert successful == ["stream-1"]
    assert failed == []
    telemetry_event = next(
        event for _, event in fake_redis.published if event["event"] == "telemetry.updated"
    )
    assert set(telemetry_event) == {"event", "data", "meta"}
    assert telemetry_event["data"]["mw"] == 37.9


def test_success_acknowledgement_and_cleanup_are_transactional(monkeypatch):
    fake_redis = FakeRedis()
    monkeypatch.setattr(persistence_worker, "redis", fake_redis)

    asyncio.run(persistence_worker.acknowledge_success("stream-1"))

    pipeline = fake_redis.pipelines[0]
    assert pipeline.transaction is True
    assert [name for name, _ in pipeline.commands] == ["xack", "xdel", "delete"]
    assert pipeline.commands[0][1] == (
        persistence_worker.settings.redis_ingest_stream,
        persistence_worker.settings.redis_ingest_group,
        "stream-1",
    )
    assert pipeline.commands[1][1] == (
        persistence_worker.settings.redis_ingest_stream,
        "stream-1",
    )
    assert pipeline.commands[2][1] == ("telemetry:attempts:stream-1",)


def test_dead_letter_move_is_atomic_and_keeps_dead_letter_stream_separate(monkeypatch):
    fake_redis = FakeRedis()
    monkeypatch.setattr(persistence_worker, "redis", fake_redis)

    asyncio.run(
        persistence_worker.move_to_dead_letter(
            "stream-1", {"record": '{"mw":1}'}, ValueError("invalid record"), 10
        )
    )

    pipeline = fake_redis.pipelines[0]
    assert pipeline.transaction is True
    assert [name for name, _ in pipeline.commands] == [
        "xadd",
        "xack",
        "xdel",
        "delete",
    ]
    assert pipeline.commands[0][1][0] == persistence_worker.settings.redis_ingest_dead_letter_stream
    assert pipeline.commands[0][1][1] == {
        "record": '{"mw":1}',
        "stream_id": "stream-1",
        "error": "invalid record",
        "attempts": "10",
    }
    assert pipeline.commands[1][1][0] == persistence_worker.settings.redis_ingest_stream
    assert pipeline.commands[2][1] == (
        persistence_worker.settings.redis_ingest_stream,
        "stream-1",
    )
