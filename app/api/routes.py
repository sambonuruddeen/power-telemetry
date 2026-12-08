import hashlib, json, uuid, secrets
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select, desc, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_session
from app.models.entities import Station, TopicMapping, Equipment, TelemetryReading, DeviceStatus, UnknownTopic
from app.schemas.telemetry import StationCreate, StationOut, TopicCreate
from app.api.deps import require_scope
from app.core.redis import redis
from app.core.config import settings
from app.services.readings import aligned_history_series, canonical_reading

router = APIRouter()

@router.get("/health")
async def health():
    try: await redis.ping(); redis_ok = True
    except Exception: redis_ok = False
    return {"status": "ok" if redis_ok else "degraded", "redis": redis_ok, "timestamp": datetime.now(timezone.utc)}

@router.get("/organizations")
async def organizations(_=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    rows = (await db.execute(select(Station.classification, func.count(Station.id)).group_by(Station.classification))).all()
    return [{"classification": r[0], "station_count": r[1]} for r in rows]

@router.get("/stations")
async def list_stations(request: Request, response: Response, classification: str | None = None, location: str | None = None, search: str | None = None, _=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    q = select(Station).where(Station.active.is_(True))
    if classification: q = q.where(Station.classification == classification)
    if location: q = q.where(Station.location.ilike(f"%{location}%"))
    if search: q = q.where(Station.name.ilike(f"%{search}%"))
    stations = (await db.scalars(q.order_by(Station.name))).all()
    station_ids = [station.id for station in stations]
    bilateral_station_ids = [station.id for station in stations if station.classification == "bilateral_consumer"]
    equipment_rows = []
    if station_ids:
        equipment_filter = Equipment.equipment_type == "generator"
        if bilateral_station_ids:
            equipment_filter = or_(equipment_filter, Equipment.station_id.in_(bilateral_station_ids))
        equipment_rows = (await db.scalars(select(Equipment).where(
            Equipment.station_id.in_(station_ids), Equipment.active.is_(True), equipment_filter
        ).order_by(Equipment.station_id, Equipment.external_id))).all()
    units_by_station: dict[uuid.UUID, list[dict]] = {}
    for equipment in equipment_rows:
        units_by_station.setdefault(equipment.station_id, []).append({
            "id": equipment.external_id,
            "name": equipment.name or equipment.external_id,
            "equipment_type": equipment.equipment_type,
            "capacity_mw": equipment.capacity_mw,
            "nominal_kv": equipment.nominal_kv,
        })
    catalog = [{
        "id": station.code,
        "name": station.name,
        "classification": station.classification,
        "type": station_type(station.technology),
        "zone": station.location,
        "units": units_by_station.get(station.id, []),
    } for station in stations]
    serialized = json.dumps(catalog, sort_keys=True, separators=(",", ":"), default=str)
    etag = '"' + hashlib.sha256(serialized.encode()).hexdigest() + '"'
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "private, max-age=300, must-revalidate"
    if any(value.strip() in {etag, "*"} for value in request.headers.get("if-none-match", "").split(",")):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, max-age=300, must-revalidate"})
    return {"server_time": datetime.now(timezone.utc).isoformat(), "stations": catalog}


def station_type(technology: str | None) -> str:
    value = (technology or "").lower()
    return value if value in {"gas", "hydro", "steam"} else "other"

@router.post("/stations", response_model=StationOut, status_code=201)
async def create_station(data: StationCreate, _=Depends(require_scope("admin")), db: AsyncSession=Depends(get_session)):
    row = Station(**data.model_dump()); db.add(row)
    try: await db.commit(); await db.refresh(row)
    except Exception: await db.rollback(); raise HTTPException(409, "Station code already exists or data is invalid")
    return row

@router.post("/topics", status_code=201)
async def create_topic(data: TopicCreate, _=Depends(require_scope("admin")), db: AsyncSession=Depends(get_session)):
    try: sid = uuid.UUID(data.station_id)
    except ValueError: raise HTTPException(422, "station_id must be a UUID")
    if not await db.get(Station, sid): raise HTTPException(404, "Station not found")
    row = TopicMapping(topic=data.topic, station_id=sid, message_type=data.message_type)
    db.add(row)
    try: await db.commit()
    except Exception: await db.rollback(); raise HTTPException(409, "Topic is already registered")
    return {"id": str(row.id), "topic": row.topic, "station_id": str(row.station_id)}

@router.get("/stations/{station_id}")
async def station_detail(station_id: str, _=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    try: sid = uuid.UUID(station_id)
    except ValueError: raise HTTPException(422, "Invalid station id")
    station = await db.get(Station, sid)
    if not station: raise HTTPException(404, "Station not found")
    topics = (await db.scalars(select(TopicMapping).where(TopicMapping.station_id == sid))).all()
    return {"station": StationOut.model_validate(station), "topics": [{"topic": t.topic, "message_type": t.message_type, "active": t.active} for t in topics]}

@router.get("/stations/{station_id}/latest")
async def station_latest(station_id: str, _=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    try: sid = uuid.UUID(station_id)
    except ValueError: raise HTTPException(422, "Invalid station id")
    if not await db.get(Station, sid): raise HTTPException(404, "Station not found")
    latest_items = await redis.hgetall(f"telemetry:latest:station:{sid}")
    if latest_items:
        return {"station_id": station_id, "equipment": [json.loads(v) for v in latest_items.values()]}
    row = await db.scalar(select(TelemetryReading).where(TelemetryReading.station_id == sid).order_by(desc(TelemetryReading.received_at)).limit(1))
    if not row: return {"station_id": station_id, "status": "no_data"}
    return reading_dict(row)

def reading_dict(row):
    return {"id": str(row.id), "station_id": str(row.station_id) if row.station_id else None, "equipment_id": str(row.equipment_id) if row.equipment_id else None, "topic": row.topic, "source_id": row.source_id, "equipment_external_id": row.equipment_external_id, "equipment_type": row.equipment_type, "measurement_type": row.measurement_type, "measurements": row.measurements, "source_time": row.source_time, "received_at": row.received_at.isoformat(), "quality_flags": row.quality_flags}


@router.get("/readings/latest")
async def fleet_latest(response: Response, _=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    stations = (await db.scalars(select(Station).where(Station.active.is_(True)))).all()
    station_by_id = {station.id: station for station in stations}
    bilateral_station_ids = [station.id for station in stations if station.classification == "bilateral_consumer"]
    equipment_filter = Equipment.equipment_type == "generator"
    if bilateral_station_ids:
        equipment_filter = or_(equipment_filter, Equipment.station_id.in_(bilateral_station_ids))
    units = (await db.scalars(select(Equipment).where(
        Equipment.station_id.in_(list(station_by_id)), Equipment.active.is_(True), equipment_filter
    ).order_by(Equipment.station_id, Equipment.external_id))).all() if station_by_id else []

    latest_by_equipment: dict[str, dict] = {}
    for station in stations:
        try:
            cached = await redis.hgetall(f"telemetry:latest:station:{station.id}")
            for value in cached.values():
                record = json.loads(value)
                if record.get("equipment_id"):
                    latest_by_equipment[record["equipment_id"]] = record
        except Exception:
            continue

    if units:
        ranked = select(
            TelemetryReading.id.label("reading_id"),
            func.row_number().over(
                partition_by=TelemetryReading.equipment_id,
                order_by=desc(TelemetryReading.received_at),
            ).label("position"),
        ).where(TelemetryReading.equipment_id.in_([unit.id for unit in units])).subquery()
        rows = (await db.scalars(
            select(TelemetryReading).join(ranked, TelemetryReading.id == ranked.c.reading_id).where(ranked.c.position == 1)
        )).all()
        for row in rows:
            key = str(row.equipment_id)
            cached = latest_by_equipment.get(key)
            if not cached or row.received_at > datetime.fromisoformat(cached["received_at"].replace("Z", "+00:00")):
                latest_by_equipment[key] = {
                    "received_at": row.received_at.isoformat(),
                    "measurements": row.measurements,
                }

    server_time = datetime.now(timezone.utc).isoformat()
    readings = []
    for unit in units:
        station = station_by_id[unit.station_id]
        record = latest_by_equipment.get(str(unit.id))
        readings.append(canonical_reading(
            station.code,
            unit.external_id,
            record.get("received_at") if record else None,
            record.get("measurements") if record else None,
        ))
    return {
        "server_time": server_time,
        "station_classifications": {
            station.code: station.classification for station in stations
        },
        "readings": readings,
    }


@router.get("/readings/history")
async def fleet_history(
    station_id: str,
    start: datetime = Query(alias="from"),
    end: datetime = Query(alias="to"),
    resolution: int = 1,
    _=Depends(require_scope("history")),
    db: AsyncSession=Depends(get_session),
):
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "from and to must include an explicit timezone offset")
    if end <= start:
        raise HTTPException(422, "to must be later than from")
    if end - start > timedelta(days=31):
        raise HTTPException(422, "Maximum history range is 31 days per request")
    if resolution not in {1, 5, 15, 30, 60}:
        raise HTTPException(422, "resolution must be 1, 5, 15, 30 or 60 minutes")
    station = await db.scalar(select(Station).where(Station.code == station_id, Station.active.is_(True)))
    if not station:
        raise HTTPException(404, "Station not found")
    equipment_filters = [Equipment.station_id == station.id, Equipment.active.is_(True)]
    if station.classification != "bilateral_consumer":
        equipment_filters.append(Equipment.equipment_type == "generator")
    units = (await db.scalars(select(Equipment).where(
        *equipment_filters
    ).order_by(Equipment.external_id))).all()
    unit_ids = [unit.id for unit in units]
    rows = (await db.scalars(select(TelemetryReading).where(
        TelemetryReading.equipment_id.in_(unit_ids),
        TelemetryReading.received_at >= start,
        TelemetryReading.received_at <= end,
    ).order_by(TelemetryReading.received_at))).all() if unit_ids else []

    return {
        "station_id": station.code,
        "classification": station.classification,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "resolution_min": resolution,
        "units": aligned_history_series(units, rows, start, end, resolution, station.code),
    }

@router.get("/stations/{station_id}/history")
async def station_history(station_id: str, start: datetime = Query(alias="from"), end: datetime = Query(alias="to"), interval: str = "raw", limit: int = settings.history_default_limit, offset: int = 0, _=Depends(require_scope("history")), db: AsyncSession=Depends(get_session)):
    try: sid = uuid.UUID(station_id)
    except ValueError: raise HTTPException(422, "Invalid station id")
    if end <= start: raise HTTPException(422, "to must be later than from")
    if end - start > timedelta(days=31): raise HTTPException(422, "Maximum history range is 31 days per request")
    if interval not in {"raw", "1m", "5m", "1h"}: raise HTTPException(422, "interval must be raw, 1m, 5m or 1h; aggregates are not enabled yet")
    if interval != "raw": raise HTTPException(501, "Aggregate views are planned; raw telemetry is currently available")
    limit = min(max(limit, 1), settings.history_max_limit)
    q = select(TelemetryReading).where(TelemetryReading.station_id == sid, TelemetryReading.received_at >= start, TelemetryReading.received_at <= end).order_by(TelemetryReading.received_at).limit(limit).offset(offset)
    rows = (await db.scalars(q)).all()
    return {"data": [reading_dict(x) for x in rows], "pagination": {"limit": limit, "offset": offset, "returned": len(rows)}}

@router.get("/stations/{station_id}/status")
async def station_status(station_id: str, _=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    try: sid = uuid.UUID(station_id)
    except ValueError: raise HTTPException(422, "Invalid station id")
    row = await db.get(DeviceStatus, sid)
    if not row: return {"station_id": station_id, "status": "unknown", "last_seen_at": None}
    age = (datetime.now(timezone.utc) - row.last_seen_at).total_seconds()
    return {"station_id": station_id, "status": "online" if age <= settings.online_threshold_seconds else "offline", "last_seen_at": row.last_seen_at, "seconds_since_last_seen": round(age, 1), "last_topic": row.last_topic}

@router.get("/telemetry/summary")
async def summary(_=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    total = await db.scalar(select(func.count(Station.id)).where(Station.active.is_(True)))
    classes = (await db.execute(select(Station.classification, func.count(Station.id)).where(Station.active.is_(True)).group_by(Station.classification))).all()
    latest = (await db.scalars(select(TelemetryReading).order_by(desc(TelemetryReading.received_at)).limit(500))).all()
    return {"station_count": total or 0, "classification_counts": {k:v for k,v in classes}, "note": "Fleet active-power totals are intentionally omitted until latest-per-equipment aggregation and equipment inclusion rules are configured."}

@router.get("/admin/unknown-topics")
async def unknown_topics(_=Depends(require_scope("admin")), db: AsyncSession=Depends(get_session)):
    rows = (await db.scalars(select(UnknownTopic).order_by(desc(UnknownTopic.last_seen_at)).limit(500))).all()
    return [{"topic": r.topic, "first_seen_at": r.first_seen_at, "last_seen_at": r.last_seen_at, "message_count": r.message_count, "last_payload": r.last_payload} for r in rows]

@router.post("/ws-ticket")
async def create_ws_ticket(_=Depends(require_scope("read"))):
    ticket = secrets.token_urlsafe(32)
    await redis.setex(f"ws-ticket:{ticket}", settings.ws_ticket_ttl_seconds, "read")
    return {"ticket": ticket, "expires_in": settings.ws_ticket_ttl_seconds, "websocket_path": "/api/v1/ws"}
