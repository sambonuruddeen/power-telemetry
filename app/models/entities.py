import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Boolean, DateTime, Float, ForeignKey, JSON, Index, UniqueConstraint, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from app.db.base import Base

def uid(): return uuid.uuid4()

class Station(Base):
    __tablename__ = "stations"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    code: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    classification: Mapped[str] = mapped_column(String(30), default="genco", index=True)
    technology: Mapped[str | None] = mapped_column(String(80), nullable=True)
    location: Mapped[str | None] = mapped_column(String(160), nullable=True)
    installed_capacity_mw: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    topics: Mapped[list["TopicMapping"]] = relationship(back_populates="station")

class TopicMapping(Base):
    __tablename__ = "topic_mappings"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    topic: Mapped[str] = mapped_column(String(500), unique=True, index=True)
    station_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stations.id", ondelete="CASCADE"), index=True)
    message_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    station: Mapped[Station] = relationship(back_populates="topics")

class Equipment(Base):
    __tablename__ = "equipment"
    __table_args__ = (UniqueConstraint("station_id", "external_id", name="uq_station_equipment_external"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    station_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stations.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(120))
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    equipment_type: Mapped[str] = mapped_column(String(50), default="meter")
    capacity_mw: Mapped[float | None] = mapped_column(Float, nullable=True)
    nominal_kv: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class TelemetryReading(Base):
    __tablename__ = "telemetry_readings"
    __table_args__ = (Index("ix_telemetry_station_received", "station_id", "received_at"), Index("ix_telemetry_equipment_received", "equipment_id", "received_at"))
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    station_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stations.id", ondelete="SET NULL"), nullable=True, index=True)
    equipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), nullable=True, index=True)
    ingest_event_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    topic: Mapped[str] = mapped_column(String(500), index=True)
    source_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    equipment_external_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    equipment_type: Mapped[str] = mapped_column(String(50), default="station")
    measurement_type: Mapped[str] = mapped_column(String(50), default="direct")
    measurements: Mapped[dict] = mapped_column(JSON)
    source_time: Mapped[str | None] = mapped_column(String(80), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    quality_flags: Mapped[list] = mapped_column(JSON, default=list)
    raw_payload: Mapped[dict | str] = mapped_column(JSON)

class UnknownTopic(Base):
    __tablename__ = "unknown_topics"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    topic: Mapped[str] = mapped_column(String(500), unique=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_payload: Mapped[dict | str] = mapped_column(JSON)
    message_count: Mapped[int] = mapped_column(default=1)

class DeviceStatus(Base):
    __tablename__ = "device_status"
    station_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stations.id", ondelete="CASCADE"), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20), default="unknown")
    last_topic: Mapped[str] = mapped_column(String(500))
