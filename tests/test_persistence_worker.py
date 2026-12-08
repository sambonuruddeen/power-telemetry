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
        self.scalar_results = [mapping, None, None]
        self.added = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def scalar(self, _query):
        return self.scalar_results.pop(0)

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

    async def commit(self):
        return None


class FakeRedis:
    def __init__(self):
        self.published = []
        self.hashes = {}

    async def publish(self, channel, value):
        self.published.append((channel, json.loads(value)))

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    async def expire(self, *_args):
        return True

    async def set(self, *_args, **_kwargs):
        return True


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

    equipment = next(row for row in db.added if isinstance(row, Equipment))
    reading_row = next(row for row in db.added if isinstance(row, TelemetryReading))
    telemetry_event = next(
        event for _, event in fake_redis.published if event["event"] == "telemetry.updated"
    )
    assert equipment.external_id == "main"
    assert equipment.equipment_type == "station"
    assert reading_row.equipment_id == equipment.id
    assert reading_row.equipment_external_id == "main"
    assert telemetry_event["data"]["unit_id"] == "main"
    assert telemetry_event["data"]["mw"] == 37.9
    assert json.loads(next(iter(fake_redis.hashes.values()))["station:main"])["equipment_id"] == str(equipment.id)
