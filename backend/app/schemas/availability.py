
from datetime import datetime, timezone

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class AvailabilityQuery(BaseModel):

    model_config = ConfigDict(extra="forbid")

    start_at: datetime
    end_at: datetime

    quantity: int = Field(
        default=1,
        ge=1,
        le=1000,
    )

    @field_validator("start_at", "end_at")
    @classmethod
    def validate_timezone(cls, value: datetime):

        if (
            value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError(
                "租借時間必須包含時區"
            )

        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_time_range(self):

        if self.start_at >= self.end_at:
            raise ValueError(
                "租借結束時間必須晚於開始時間"
            )

        return self


class AvailabilityRead(BaseModel):

    equipment_id: int

    start_at: datetime
    end_at: datetime

    total_units: int
    available_quantity: int
    requested_quantity: int

    can_rent: bool

    rental_days: int
    rental_hours: int
    estimated_unit_amount: int
    daily_rate: int
    estimated_total_amount: int


class AvailabilityError(BaseModel):

    error_code: str
    message: str
    details: dict | None = None
