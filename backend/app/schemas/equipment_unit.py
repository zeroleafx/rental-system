
from datetime import datetime, timezone
from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class UnitStatus(str, Enum):
    AVAILABLE = "available"
    MAINTENANCE = "maintenance"
    RETIRED = "retired"


class EquipmentUnitCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    equipment_id: int = Field(
        ge=1,
        le=2**63 - 1,
        strict=True,
    )

    asset_tag: str = Field(
        min_length=1,
        max_length=100,
    )


class EquipmentUnitStatusUpdate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    unit_status: UnitStatus


class EquipmentUnitRead(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    unit_id: int
    equipment_id: int
    asset_tag: str
    unit_status: UnitStatus
    maintenance_cycle: int = Field(ge=0)
    maintenance_started_at: AwareDatetime | None

    @field_validator("maintenance_started_at", mode="before")
    @classmethod
    def stored_time(cls, value):
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class EquipmentUnitError(BaseModel):

    error_code: str
    message: str
    details: dict | None = None
