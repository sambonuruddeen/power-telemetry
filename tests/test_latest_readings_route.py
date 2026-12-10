import asyncio
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import Response

from app.api import routes


class ScalarRows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class LatestDatabase:
    def __init__(self, stations, units, fallback_rows):
        self.results = [stations, units, fallback_rows]
        self.calls = 0

    async def scalars(self, _query):
        self.calls += 1
        return ScalarRows(self.results.pop(0))

    async def execute(self, _query):
        self.calls += 1
        return ScalarRows(self.results.pop(0))


class Pipeline:
    def __init__(self, cached_hashes):
        self.cached_hashes = cached_hashes
        self.keys = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def hgetall(self, key):
        self.keys.append(key)

    async def execute(self):
        return self.cached_hashes


def test_fleet_latest_batches_redis_and_queries_postgres_only_for_cache_misses(monkeypatch):
    station_id = uuid.uuid4()
    cached_unit_id = uuid.uuid4()
    missing_unit_id = uuid.uuid4()
    station = SimpleNamespace(id=station_id, code="gazaoua", classification="genco")
    cached_unit = SimpleNamespace(id=cached_unit_id, station_id=station_id, external_id="unit1")
    missing_unit = SimpleNamespace(id=missing_unit_id, station_id=station_id, external_id="unit2")
    cached_record = {
        "equipment_id": str(cached_unit_id),
        "received_at": "2026-12-07T14:05:00+00:00",
        "measurements": {"active_power_mw": 9.57},
    }
    fallback_row = SimpleNamespace(
        equipment_id=missing_unit_id,
        received_at=datetime(2026, 12, 7, 14, 4, tzinfo=timezone.utc),
        measurements={"active_power_mw": 8.5},
    )
    db = LatestDatabase([station], [cached_unit, missing_unit], [fallback_row])
    pipeline = Pipeline([{"station:unit1": json.dumps(cached_record)}])
    monkeypatch.setattr(routes.redis, "pipeline", lambda **_kwargs: pipeline)
    response = Response()

    result = asyncio.run(routes.fleet_latest(response, db=db))

    assert pipeline.keys == [f"telemetry:latest:station:{station_id}"]
    assert db.calls == 3
    assert response.headers["Cache-Control"] == "no-store"
    assert [reading["mw"] for reading in result["readings"]] == [9.57, 8.5]
    assert [reading["unit_id"] for reading in result["readings"]] == ["unit1", "unit2"]
    assert set(result) == {"server_time", "readings"}
    assert set(result["readings"][0]) == {"station_id", "unit_id", "ts", "mw", "kv", "mvar", "pf", "hz"}


class CatalogDatabase:
    def __init__(self, stations, equipment):
        self.results = [stations, equipment]

    async def scalars(self, _query):
        return ScalarRows(self.results.pop(0))


def test_station_catalog_has_only_documented_station_and_unit_fields():
    station_id = uuid.uuid4()
    station = SimpleNamespace(
        id=station_id,
        code="kashimbila",
        name="KASHIMBILA",
        technology="hydro",
        location="Taraba",
        classification="genco",
    )
    unit = SimpleNamespace(
        station_id=station_id,
        external_id="unit1",
        name="UNIT1",
        equipment_type="generator",
        capacity_mw=10,
        nominal_kv=6.6,
    )
    request = SimpleNamespace(headers={"if-none-match": ""})
    response = Response()

    result = asyncio.run(routes.list_stations(
        request,
        response,
        db=CatalogDatabase([station], [unit]),
    ))

    assert set(result) == {"server_time", "stations"}
    assert set(result["stations"][0]) == {"id", "name", "type", "zone", "units"}
    assert set(result["stations"][0]["units"][0]) == {
        "id", "name", "capacity_mw", "nominal_kv",
    }
    assert response.headers["Cache-Control"] == "private, max-age=300, must-revalidate"
