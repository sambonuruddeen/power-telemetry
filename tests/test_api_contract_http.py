import asyncio
import json
import uuid
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx

from app.api import routes
from app.core.config import settings
from app.db.session import get_session
from app.main import app


class ScalarRows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class Pipeline:
    def __init__(self, cached_hashes):
        self.cached_hashes = cached_hashes

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def hgetall(self, _key):
        return None

    async def execute(self):
        return self.cached_hashes


async def request_with_db(db, method, path, headers=None):
    async def override_session():
        yield db

    app.dependency_overrides[get_session] = override_session
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, headers=headers)


def test_http_station_catalog_contract():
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

    class Database:
        def __init__(self):
            self.results = [ScalarRows([station]), ScalarRows([unit])]

        async def scalars(self, _query):
            return self.results.pop(0)

    settings.api_keys = "contract-key:read,history"
    response = asyncio.run(request_with_db(
        Database(),
        "GET",
        "/api/v1/stations",
        {"X-API-Key": "contract-key"},
    ))
    app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"server_time", "stations"}
    assert set(body["stations"][0]) == {"id", "name", "type", "zone", "units"}
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", body["stations"][0]["id"])
    assert body["stations"][0]["type"] in {"gas", "hydro", "steam", "other"}
    assert set(body["stations"][0]["units"][0]) == {
        "id", "name", "capacity_mw", "nominal_kv",
    }
    assert isinstance(body["stations"][0]["units"][0]["capacity_mw"], (int, float))
    assert isinstance(body["stations"][0]["units"][0]["nominal_kv"], (int, float))
    assert re.search(r"[+-]\d{2}:?\d{2}$", body["server_time"])
    assert response.headers["etag"].startswith('"')
    assert response.headers["cache-control"] == "private, max-age=300, must-revalidate"


def test_http_fleet_latest_contract(monkeypatch):
    station_id = uuid.uuid4()
    unit_id = uuid.uuid4()
    station = SimpleNamespace(id=station_id, code="kashimbila", classification="genco")
    unit = SimpleNamespace(id=unit_id, station_id=station_id, external_id="unit1")
    record = {
        "equipment_id": str(unit_id),
        "received_at": "2026-12-07T14:05:00+01:00",
        "measurements": {"active_power_mw": 9.57, "voltage_kv": 6.43},
    }

    class Database:
        def __init__(self):
            self.results = [ScalarRows([station]), ScalarRows([unit]), ScalarRows([])]

        async def scalars(self, _query):
            return self.results.pop(0)

        async def execute(self, _query):
            return ScalarRows([])

    monkeypatch.setattr(routes.redis, "pipeline", lambda **_kwargs: Pipeline([{"unit": json.dumps(record)}]))
    settings.api_keys = "contract-key:read,history"
    response = asyncio.run(request_with_db(
        Database(),
        "GET",
        "/api/v1/readings/latest",
        {"X-API-Key": "contract-key"},
    ))
    app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"server_time", "readings"}
    assert set(body["readings"][0]) == {
        "station_id", "unit_id", "ts", "mw", "kv", "mvar", "pf", "hz",
    }
    reading = body["readings"][0]
    assert isinstance(reading["station_id"], str)
    assert isinstance(reading["unit_id"], str)
    assert re.search(r"[+-]\d{2}:?\d{2}$", reading["ts"])
    for field in ("mw", "kv", "mvar", "pf", "hz"):
        assert reading[field] is None or (
            isinstance(reading[field], (int, float)) and not isinstance(reading[field], bool)
        )
    assert -1 <= reading["pf"] <= 1 if reading["pf"] is not None else True
    assert response.headers["cache-control"] == "no-store"


def test_http_fleet_latest_includes_silent_unit_with_null_measurements(monkeypatch):
    station_id = uuid.uuid4()
    unit_id = uuid.uuid4()
    station = SimpleNamespace(id=station_id, code="kashimbila", classification="genco")
    unit = SimpleNamespace(id=unit_id, station_id=station_id, external_id="unit1")

    class Database:
        def __init__(self):
            self.results = [ScalarRows([station]), ScalarRows([unit]), ScalarRows([])]

        async def scalars(self, _query):
            return self.results.pop(0)

        async def execute(self, _query):
            return ScalarRows([])

    monkeypatch.setattr(routes.redis, "pipeline", lambda **_kwargs: Pipeline([{}]))
    settings.api_keys = "contract-key:read,history"
    response = asyncio.run(request_with_db(
        Database(),
        "GET",
        "/api/v1/readings/latest",
        {"X-API-Key": "contract-key"},
    ))
    app.dependency_overrides.clear()

    assert response.status_code == 200
    reading = response.json()["readings"][0]
    assert reading["unit_id"] == "unit1"
    assert reading["ts"] is None
    assert reading["mw"] is None
    assert reading["kv"] is None
    assert reading["mvar"] is None
    assert reading["pf"] is None
    assert reading["hz"] is None


def test_http_history_contract():
    station_id = uuid.uuid4()
    station = SimpleNamespace(
        id=station_id,
        code="kashimbila",
        classification="genco",
    )
    unit = SimpleNamespace(
        id=uuid.uuid4(),
        external_id="unit1",
        equipment_type="generator",
    )

    class Database:
        async def scalar(self, _query):
            return station

        async def scalars(self, _query):
            return ScalarRows([unit])

        async def execute(self, _query):
            return ScalarRows([])

    settings.api_keys = "contract-key:read,history"
    response = asyncio.run(request_with_db(
        Database(),
        "GET",
        "/api/v1/readings/history"
        "?station_id=kashimbila"
        "&from=2026-12-07T14:00:00%2B01:00"
        "&to=2026-12-07T14:02:00%2B01:00"
        "&resolution=1",
        {"X-API-Key": "contract-key"},
    ))
    app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "station_id", "from", "to", "resolution_min", "units",
    }
    assert set(body["units"][0]) == {"unit_id", "series"}
    assert set(body["units"][0]["series"]) == {"mw", "kv", "mvar", "pf", "hz"}
    assert body["resolution_min"] == 1
    assert body["station_id"] == "kashimbila"
    assert re.search(r"[+-]\d{2}:?\d{2}$", body["from"])
    assert re.search(r"[+-]\d{2}:?\d{2}$", body["to"])
    for values in body["units"][0]["series"].values():
        assert len(values) == 3
        assert all(value is None or (
            isinstance(value, (int, float)) and not isinstance(value, bool)
        ) for value in values)


def test_http_history_rejects_unlisted_resolution():
    class Database:
        async def scalar(self, _query):
            return SimpleNamespace(
                id=uuid.uuid4(),
                code="kashimbila",
                classification="genco",
            )

    settings.api_keys = "contract-key:read,history"
    response = asyncio.run(request_with_db(
        Database(),
        "GET",
        "/api/v1/readings/history"
        "?station_id=kashimbila"
        "&from=2026-12-07T14:00:00%2B01:00"
        "&to=2026-12-07T14:02:00%2B01:00"
        "&resolution=2",
        {"X-API-Key": "contract-key"},
    ))
    app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "resolution" in response.text
