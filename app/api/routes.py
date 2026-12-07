import json, uuid, secrets
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, desc, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_session
from app.models.entities import Station, TopicMapping, TelemetryReading, DeviceStatus, UnknownTopic
from app.schemas.telemetry import StationCreate, StationOut, TopicCreate
from app.api.deps import require_scope
from app.core.redis import redis
from app.core.config import settings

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

@router.get("/stations", response_model=list[StationOut])
async def list_stations(classification: str | None = None, location: str | None = None, search: str | None = None, _=Depends(require_scope("read")), db: AsyncSession=Depends(get_session)):
    q = select(Station).where(Station.active.is_(True))
    if classification: q = q.where(Station.classification == classification)
    if location: q = q.where(Station.location.ilike(f"%{location}%"))
    if search: q = q.where(Station.name.ilike(f"%{search}%"))
    return (await db.scalars(q.order_by(Station.name))).all()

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
