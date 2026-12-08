import asyncio, csv
from pathlib import Path
from sqlalchemy import select
from app.db.session import SessionLocal
from app.models.entities import Station, TopicMapping

async def seed_file(db, path, classification):
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            station = await db.scalar(select(Station).where(Station.code == row["code"]))
            if not station:
                station = Station(code=row["code"], name=row["name"], classification=classification, technology=row.get("technology") or None, location=row.get("location") or None)
                db.add(station); await db.flush()
            topic = row.get("topic", "").strip()
            if topic:
                mapping = await db.scalar(select(TopicMapping).where(TopicMapping.topic == topic))
                if not mapping:
                    db.add(TopicMapping(topic=topic, station_id=station.id, message_type=row.get("message_type") or "power_data"))
                elif mapping.station_id != station.id:
                    print(f"WARNING: topic {topic} already belongs to another station; left unchanged")

async def main():
    root = Path(__file__).resolve().parents[1]
    async with SessionLocal() as db:
        await seed_file(db, root / "data_bilateral_stations.csv", "bilateral_consumer")
        await seed_file(db, root / "data_gencos_topics.csv", "genco")
        await db.commit()
    print("Registry seed complete. Review mappings and confirm them with the telemetry publisher before production.")

if __name__ == "__main__": asyncio.run(main())
