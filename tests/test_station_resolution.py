import asyncio
import uuid

import pytest
from fastapi import HTTPException

from app.api.routes import _resolve_station


class StationDatabase:
    def __init__(self, station=None):
        self.station = station
        self.scalar_calls = 0
        self.get_calls = 0

    async def scalar(self, _query):
        self.scalar_calls += 1
        return self.station

    async def get(self, _model, _station_id):
        self.get_calls += 1
        return self.station


def test_resolve_station_accepts_station_code():
    station = object()
    db = StationDatabase(station)

    assert asyncio.run(_resolve_station("kashimbila", db)) is station
    assert db.scalar_calls == 1
    assert db.get_calls == 0


def test_resolve_station_accepts_uuid():
    station_id = uuid.uuid4()
    station = object()
    db = StationDatabase(station)

    assert asyncio.run(_resolve_station(str(station_id), db)) is station
    assert db.get_calls == 1
    assert db.scalar_calls == 0


def test_resolve_station_returns_not_found_for_unknown_code():
    with pytest.raises(HTTPException) as error:
        asyncio.run(_resolve_station("unknown-station", StationDatabase()))

    assert error.value.status_code == 404
