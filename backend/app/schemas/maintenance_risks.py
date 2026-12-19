"""Maintenance history and derived risk data; timestamps emitted in UTC."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

Days = Annotated[int, Field(strict=True, ge=1, le=36500)]


class PolicyWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calendar_days: Days
    usage_days: Days


class PolicyRead(PolicyWrite):
    model_config = ConfigDict(from_attributes=True)
    category: str
    updated_by: int
    updated_at: AwareDatetime

    @field_validator("updated_at", mode="before")
    @classmethod
    def stored_time(cls, value):
        return utc(value)


class EquipmentPolicyRead(BaseModel):
    equipment_id: int
    name: str
    category: str
    policy: PolicyRead | None


def utc(value):
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class RecordWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    serviced_at: AwareDatetime
    notes: Annotated[str, Field(strict=True, max_length=2000)] | None = None

    @field_validator("serviced_at", mode="before")
    @classmethod
    def require_text(cls, value):
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("ISO 8601 timestamp required")
        return value


class RecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    maintenance_id: int
    unit_id: int
    performed_by: int
    serviced_at: AwareDatetime
    notes: str | None
    created_at: AwareDatetime

    @field_validator("serviced_at", "created_at", mode="before")
    @classmethod
    def stored_time(cls, value):
        return utc(value)


class RecordPage(BaseModel):
    items: list[RecordRead]
    next_cursor: int | None


class RiskAssessment(BaseModel):
    unit_id: int
    equipment_name: str
    asset_tag: str
    category: str
    unit_status: str
    as_of: AwareDatetime
    maintenance_cycle: int = Field(ge=0)
    maintenance_started_at: AwareDatetime | None
    maintenance_id: int | None
    last_serviced_at: AwareDatetime | None
    calendar_days_since_service: int | None
    usage_days_since_service: int | None
    recent_damage: int | None
    historical_max_damage: int | None
    policy: PolicyRead | None
    level: Literal["low", "medium", "high"] | None
    reasons: tuple[str, ...]
    missing: tuple[str, ...]
    service_due: bool
    recommendation: str
