from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from typing import Any

class StationCreate(BaseModel):
    code: str = Field(pattern="^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str
    classification: str = Field(pattern="^(genco|bilateral_consumer)$")
    technology: str | None = None
    location: str | None = None
    installed_capacity_mw: float | None = None

class StationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    name: str
    classification: str
    technology: str | None
    location: str | None
    installed_capacity_mw: float | None
    active: bool

class TopicCreate(BaseModel):
    topic: str
    station_id: str
    message_type: str | None = None

class ReadingOut(BaseModel):
    id: str
    station_id: str | None
    equipment_id: str | None
    topic: str
    source_id: str | None
    equipment_external_id: str | None
    equipment_type: str
    measurement_type: str
    measurements: dict[str, Any]
    source_time: str | None
    received_at: datetime
    quality_flags: list[str]
