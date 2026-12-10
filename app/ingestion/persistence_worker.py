import asyncio, json, logging
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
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

async def _persist_record(db, record: dict):
    received = parse_dt(record["received_at"])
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
        equipment_id = await db.scalar(
            pg_insert(Equipment)
            .values(station_id=station_id, external_id=equipment_external_id, equipment_type=record["equipment_type"])
            .on_conflict_do_nothing(index_elements=["station_id", "external_id"])
            .returning(Equipment.id)
        )
        if equipment_id is None:
            equipment_id = await db.scalar(select(Equipment.id).where(Equipment.station_id == station_id, Equipment.external_id == equipment_external_id))

    if not mapping:
        await db.execute(
            pg_insert(UnknownTopic)
            .values(topic=record["topic"], first_seen_at=received, last_seen_at=received, last_payload=record["raw_payload"], message_count=1)
            .on_conflict_do_update(
                index_elements=["topic"],
                set_={"last_seen_at": received, "last_payload": record["raw_payload"], "message_count": UnknownTopic.message_count + 1},
            )
        )

    await db.execute(
        pg_insert(TelemetryReading)
        .values(
            ingest_event_id=record["ingest_event_id"],
            station_id=station_id,
            equipment_id=equipment_id,
            topic=record["topic"],
            source_id=record.get("source_id"),
            equipment_external_id=equipment_external_id,
            equipment_type=record["equipment_type"],
            measurement_type=record["measurement_type"],
            measurements=record["measurements"],
            source_time=record.get("source_time"),
            received_at=received,
            quality_flags=record.get("quality_flags", []),
            raw_payload=record["raw_payload"],
        )
        .on_conflict_do_nothing(index_elements=["ingest_event_id"])
    )

    came_online = False
    if station_id:
        status = await db.get(DeviceStatus, station_id)
        came_online = status is None or status.status != "online"
        await db.execute(
            pg_insert(DeviceStatus)
            .values(station_id=station_id, last_seen_at=received, status="online", last_topic=record["topic"])
            .on_conflict_do_update(
                index_elements=["station_id"],
                set_={"last_seen_at": received, "status": "online", "last_topic": record["topic"]},
            )
        )

    record["station_id"] = str(station_id) if station_id else None
    record["station_public_id"] = station_public_id
    record["equipment_id"] = str(equipment_id) if equipment_id else None
    record["equipment_external_id"] = equipment_external_id
    record["station"] = station_info
    return station_id, station_public_id, equipment_id, equipment_external_id, station_info, came_online, record


async def _publish_result(result):
    station_id, station_public_id, equipment_id, equipment_external_id, station_info, came_online, record = result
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


async def persist(record: dict):
    async with SessionLocal() as db:
        async with db.begin():
            result = await _persist_record(db, record)
    await _publish_result(result)


async def persist_batch(items: list[tuple[str, dict]]) -> tuple[list[str], list[tuple[str, dict, Exception]]]:
    successful_ids = []
    failed_items = []
    results = []
    try:
        async with SessionLocal() as db:
            async with db.begin():
                for stream_id, record in items:
                    try:
                        async with db.begin_nested():
                            result = await _persist_record(db, record)
                        results.append((stream_id, record, result))
                    except Exception as exc:
                        log.exception("Persistence failed for stream item %s", stream_id)
                        failed_items.append((stream_id, record, exc))
    except Exception as exc:
        log.exception("Persistence batch transaction failed")
        return [], [(stream_id, record, exc) for stream_id, record in items]
    for stream_id, record, result in results:
        try:
            await _publish_result(result)
            successful_ids.append(stream_id)
        except Exception as exc:
            log.exception("Redis publication failed for stream item %s", stream_id)
            failed_items.append((stream_id, record, exc))
    return successful_ids, failed_items


async def acknowledge_success(message_id: str):
    async with redis.pipeline(transaction=True) as pipe:
        pipe.xack(settings.redis_ingest_stream, settings.redis_ingest_group, message_id)
        pipe.xdel(settings.redis_ingest_stream, message_id)
        pipe.delete(f"telemetry:attempts:{message_id}")
        await pipe.execute()


async def move_to_dead_letter(message_id: str, fields: dict, exc: Exception, attempts: int):
    async with redis.pipeline(transaction=True) as pipe:
        pipe.xadd(
            settings.redis_ingest_dead_letter_stream,
            {
                **fields,
                "stream_id": message_id,
                "error": str(exc)[:1000],
                "attempts": str(attempts),
            },
        )
        pipe.xack(settings.redis_ingest_stream, settings.redis_ingest_group, message_id)
        pipe.xdel(settings.redis_ingest_stream, message_id)
        pipe.delete(f"telemetry:attempts:{message_id}")
        await pipe.execute()


async def run():
    try: await redis.xgroup_create(settings.redis_ingest_stream, settings.redis_ingest_group, id="0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc): raise
    log.info("Persistence worker listening on %s", settings.redis_ingest_stream)
    async def fail_item(message_id, fields, exc):
        log.error("Persistence failed for stream item %s: %s", message_id, exc, exc_info=True)
        attempts_key = f"telemetry:attempts:{message_id}"
        attempts = await redis.incr(attempts_key)
        await redis.expire(attempts_key, 86400)
        if attempts >= settings.redis_ingest_max_attempts:
            await move_to_dead_letter(message_id, fields, exc, attempts)
            log.error("Moved stream item %s to dead-letter stream after %s attempts", message_id, attempts)

    async def handle(messages):
        items = []
        parse_failures = []
        for message_id, fields in messages:
            try:
                record = json.loads(fields["record"])
                record["ingest_event_id"] = fields.get("dedupe_key", message_id)
                items.append((message_id, record))
            except Exception as exc:
                parse_failures.append((message_id, fields, exc))

        successful_ids, failed_items = await persist_batch(items) if items else ([], [])
        for message_id in successful_ids:
            await acknowledge_success(message_id)
        for message_id, record, exc in failed_items:
            await fail_item(message_id, {"record": json.dumps(record)}, exc)
        for message_id, fields, exc in parse_failures:
            await fail_item(message_id, fields, exc)
        if failed_items or parse_failures:
            await asyncio.sleep(1)
    while True:
        # Reclaim entries abandoned by a crashed persistor after 30 seconds.
        try:
            _, pending, _ = await redis.xautoclaim(settings.redis_ingest_stream, settings.redis_ingest_group, settings.redis_ingest_consumer, min_idle_time=30000, start_id="0-0", count=settings.redis_ingest_batch_size)
            if pending: await handle(pending)
        except Exception:
            log.exception("Could not reclaim pending Redis Stream entries")
        batches = await redis.xreadgroup(settings.redis_ingest_group, settings.redis_ingest_consumer, {settings.redis_ingest_stream: ">"}, count=settings.redis_ingest_batch_size, block=5000)
        for _, messages in batches: await handle(messages)

if __name__ == "__main__": asyncio.run(run())
