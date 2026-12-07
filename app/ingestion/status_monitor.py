import asyncio, logging, json
from datetime import datetime, timezone
from sqlalchemy import select
from app.core.config import settings
from app.core.redis import redis
from app.db.session import SessionLocal
from app.models.entities import DeviceStatus, Station

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("station-status-monitor")

async def run():
    while True:
        now = datetime.now(timezone.utc)
        cutoff = now.timestamp() - settings.online_threshold_seconds
        async with SessionLocal() as db:
            rows = (await db.scalars(select(DeviceStatus).where(DeviceStatus.status == "online"))).all()
            for row in rows:
                if row.last_seen_at.timestamp() < cutoff:
                    row.status = "offline"
                    station = await db.get(Station, row.station_id)
                    await redis.publish("telemetry:events", json.dumps({"event": "device.offline", "data": {"station_id": station.code if station else None, "station": {"station_code": station.code, "station_name": station.name, "classification": station.classification} if station else None, "last_seen_at": row.last_seen_at.isoformat()}}))
            await db.commit()
        await asyncio.sleep(10)

if __name__ == "__main__": asyncio.run(run())
