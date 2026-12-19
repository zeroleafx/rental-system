"""Alert contracts; inspection writes remain in the rental module."""
from datetime import datetime, timezone
from typing import Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

AlertStatus = Literal['open', 'investigating', 'resolved']
AlertType = Literal['overlap', 'overdue', 'damage', 'service_due']
AlertSeverityFilter = Literal['low', 'medium', 'high']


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
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class AlertUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: AlertStatus
    expected_status: AlertStatus


class AlertPage(BaseModel):
    items: list[AlertRead]
    next_cursor: int | None
    total: int | None = None
