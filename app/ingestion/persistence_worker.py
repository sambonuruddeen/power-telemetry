import asyncio, json, logging
from datetime import datetime, timezone
from sqlalchemy import select
from redis.asyncio import Redis
from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Station, TopicMapping, Equipment, TelemetryReading, UnknownTopic, DeviceStatus
from app.core.redis import redis
from app.services.readings import canonical_reading

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("telemetry-persistor")

def parse_dt(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

async def persist(record: dict):
    received = parse_dt(record["received_at"])
    async with SessionLocal() as db:
        mapping = await db.scalar(select(TopicMapping).where(TopicMapping.topic == record["topic"], TopicMapping.active.is_(True)))
        station_id = mapping.station_id if mapping else None
        station_info = None
        station_public_id = None
        if station_id:
            station = await db.get(Station, station_id)
            if station:
                station_public_id = station.code
                station_info = {"station_code": station.code, "station_name": station.name, "classification": station.classification, "location": station.location}
        equipment_id = None
        equipment_external_id = record.get("equipment_external_id")
        if record.get("measurement_type") == "direct" and equipment_external_id is None:
            equipment_external_id = "main"
        if station_id and equipment_external_id:
            equipment = await db.scalar(select(Equipment).where(Equipment.station_id == station_id, Equipment.external_id == equipment_external_id))
            if not equipment:
                equipment = Equipment(station_id=station_id, external_id=equipment_external_id, equipment_type=record["equipment_type"])
                db.add(equipment); await db.flush()
            equipment_id = equipment.id
        if not mapping:
            unknown = await db.scalar(select(UnknownTopic).where(UnknownTopic.topic == record["topic"]))
            if unknown:
                unknown.last_seen_at = received; unknown.last_payload = record["raw_payload"]; unknown.message_count += 1
            else:
                db.add(UnknownTopic(topic=record["topic"], first_seen_at=received, last_seen_at=received, last_payload=record["raw_payload"], message_count=1))
        existing = await db.scalar(select(TelemetryReading.id).where(TelemetryReading.ingest_event_id == record["ingest_event_id"]))
        if not existing:
            row = TelemetryReading(ingest_event_id=record["ingest_event_id"], station_id=station_id, equipment_id=equipment_id, topic=record["topic"], source_id=record.get("source_id"), equipment_external_id=equipment_external_id, equipment_type=record["equipment_type"], measurement_type=record["measurement_type"], measurements=record["measurements"], source_time=record.get("source_time"), received_at=received, quality_flags=record.get("quality_flags", []), raw_payload=record["raw_payload"])
            db.add(row)
        came_online = False
        if station_id:
            status = await db.get(DeviceStatus, station_id)
            if status:
                came_online = status.status != "online"
                status.last_seen_at = received; status.status = "online"; status.last_topic = record["topic"]
            else:
                came_online = True
                db.add(DeviceStatus(station_id=station_id, last_seen_at=received, status="online", last_topic=record["topic"]))
        await db.commit()
        record["station_id"] = str(station_id) if station_id else None
        record["station_public_id"] = station_public_id
        record["equipment_id"] = str(equipment_id) if equipment_id else None
        record["equipment_external_id"] = equipment_external_id
        record["station"] = station_info
    if station_id and came_online:
        await redis.publish("telemetry:events", json.dumps({"event": "device.online", "data": {"station_id": station_public_id, "station": station_info, "received_at": record["received_at"]}}))
    if station_id:
        await redis.hset(f"telemetry:latest:station:{station_id}", (record.get("equipment_type", "equipment") + ":" + equipment_external_id) if equipment_external_id else "station", json.dumps(record))
        await redis.expire(f"telemetry:latest:station:{station_id}", 86400)
        if equipment_id: await redis.set(f"telemetry:latest:equipment:{equipment_id}", json.dumps(record), ex=86400)
    reading = canonical_reading(station_public_id, equipment_external_id, record["received_at"], record.get("measurements"))
    await redis.publish("telemetry:events", json.dumps({
        "event": "telemetry.updated",
        "data": reading,
        "meta": {"classification": station_info.get("classification")} if station_info else {},
    }))

async def run():
    try: await redis.xgroup_create(settings.redis_ingest_stream, settings.redis_ingest_group, id="0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc): raise
    log.info("Persistence worker listening on %s", settings.redis_ingest_stream)
    async def handle(messages):
        for message_id, fields in messages:
            try:
                record = json.loads(fields["record"])
                record["ingest_event_id"] = message_id
                await persist(record)
                await redis.xack(settings.redis_ingest_stream, settings.redis_ingest_group, message_id)
            except Exception:
                log.exception("Persistence failed for stream item %s", message_id)
                await asyncio.sleep(1)
    while True:
        # Reclaim entries abandoned by a crashed persistor after 30 seconds.
        try:
            _, pending, _ = await redis.xautoclaim(settings.redis_ingest_stream, settings.redis_ingest_group, settings.redis_ingest_consumer, min_idle_time=30000, start_id="0-0", count=100)
            if pending: await handle(pending)
        except Exception:
            log.exception("Could not reclaim pending Redis Stream entries")
        batches = await redis.xreadgroup(settings.redis_ingest_group, settings.redis_ingest_consumer, {settings.redis_ingest_stream: ">"}, count=250, block=5000)
        for _, messages in batches: await handle(messages)

if __name__ == "__main__": asyncio.run(run())
