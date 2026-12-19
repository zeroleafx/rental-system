
from datetime import datetime, timezone
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class BookingItemCreate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    equipment_id: int = Field(
        ge=1,
        le=2**63 - 1,
        strict=True,
    )

    quantity: int = Field(
        ge=1,
        le=1000,
        strict=True,
    )

    start_at: datetime
    end_at: datetime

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
    def validate_period(self):

        if self.start_at >= self.end_at:

            raise ValueError(
                "租借結束時間必須晚於開始時間"
            )

        return self


class BookingCreate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    items: list[BookingItemCreate] = Field(
        min_length=1,
        max_length=50,
    )

    @model_validator(mode="after")
    def validate_items(self):

        total_quantity = sum(
            item.quantity for item in self.items
        )

        if total_quantity > 1000:

            raise ValueError(
                "單筆訂單最多租借 1000 件器材"
            )

        equipment_ids = [
            item.equipment_id
            for item in self.items
        ]

        if len(equipment_ids) != len(set(equipment_ids)):

            raise ValueError(
                "同一器材型號請合併為一個租借項目"
            )

        return self


class RentalRead(BaseModel):

    rental_id: int

    equipment_id: int
    equipment_name: str

    daily_rate_at_booking: int

    start_at: datetime
    end_at: datetime

    rental_days: int
    rental_hours: int | None = None
    rental_amount: int

    status: str


class BookingRead(BaseModel):

    booking_id: int
    booking_number: str

    total_amount: int
    status: str

    payment_deadline_at: datetime | None
    created_at: datetime

    rentals: list[RentalRead]


class BookingSummary(BaseModel):

    booking_id: int
    booking_number: str

    total_amount: int
    status: str

    payment_deadline_at: datetime | None
    created_at: datetime

    rental_count: int


class CustomerBookingSummary(BookingSummary):
    next_pickup_at: datetime | None
    next_return_at: datetime | None
    rebook_equipment_id: int | None


class BookingError(BaseModel):

    error_code: str
    message: str
    details: dict | None = None
class AdminBookingSummary(BookingSummary):

    user_id: int
    username: str
    task_scheduled_at: datetime | None = None


class AdminRentalRead(RentalRead):

    unit_id: int
    asset_tag: str
    unit_status: str


class AdminBookingRead(BookingRead):

    user_id: int
    username: str
    rentals: list[AdminRentalRead]
# 租借事件紀錄

class RentalEventRead(BaseModel):

    event_id: int

    rental_id: int

    booking_id: int

    unit_id: int

    asset_tag: str

    event_type: str
    occurred_at: datetime
    notes: str | None = None

class MockPaymentRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    # 模擬金流的付款結果；只在 RENTAL_PAYMENT_MODE=mock 時可用
    outcome: Literal["success", "failure"]


class CancellationReview(BaseModel):

    model_config = ConfigDict(extra="forbid")

    # approve：核准取消並退款；reject：駁回，維持原預約
    decision: Literal["approve", "reject"]


class ECPayCheckout(BaseModel):

    # 瀏覽器以 POST 表單送到 action_url；fields 已含 CheckMacValue
    action_url: str
    fields: dict[str, str]
