"""Proposed request/response contracts; no global FastAPI changes."""
from datetime import datetime, timezone
import re
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, field_validator

PositiveId = Annotated[int, Field(strict=True, ge=1, le=2**63-1)]
Damage = Annotated[int, Field(strict=True, ge=0, le=3)]
Days = Annotated[int, Field(strict=True, ge=0, le=2**63-1)]
AlertStatus = Literal['open', 'investigating', 'resolved']
AlertType = Literal['overlap', 'overdue', 'damage', 'service_due']


def utc_from_db(value: datetime) -> datetime:
    # SQLite DateTime drops tzinfo. This assumes the team's UTC storage contract.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class InspectionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    unit_id: PositiveId
    rental_id: PositiveId | None = None
    inspected_at: AwareDatetime
    damage_level: Damage
    notes: str = Field(default='', max_length=2000)
    usage_days_since_service: Days

    @field_validator('inspected_at', mode='before')
    @classmethod
    def timestamp_string(cls, value):
        if not isinstance(value, datetime) and (not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})', value)):
            raise ValueError('使用含時區的 ISO 8601 時間')
        return value

    @field_validator('inspected_at')
    @classmethod
    def representable_utc(cls, value):
        try:
            return value.astimezone(timezone.utc)
        except (OverflowError, ValueError) as exc:
            raise ValueError('時間超出 UTC 可表示範圍') from exc


class InspectionRead(InspectionCreate):
    model_config = ConfigDict(from_attributes=True, extra='forbid')
    inspection_id: int

    @field_validator('inspected_at', mode='before')
    @classmethod
    def normalize_stored(cls, value):
        return utc_from_db(value) if isinstance(value, datetime) else value


class AlertRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    alert_id: int
    unit_id: int | None
    rental_id: int | None
    alert_type: AlertType
    severity: str
    status: AlertStatus
    message: str
    created_at: AwareDatetime

    @field_validator('created_at', mode='before')
    @classmethod
    def normalize_stored(cls, value):
        return utc_from_db(value) if isinstance(value, datetime) else value


class AlertUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: AlertStatus


class AlertPage(BaseModel):
    items: list[AlertRead]
    next_before_id: int | None
