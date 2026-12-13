
from datetime import datetime
from enum import Enum

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


class InspectionResult(str, Enum):

    PASSED = "passed"
    FAILED = "failed"


class InspectionCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    rental_id: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=2**63 - 1,
    )

    inspection_result: InspectionResult

    damage_level: int = Field(
        strict=True,
        ge=0,
        le=3,
    )

    notes: str | None = Field(
        default=None,
        max_length=2000,
    )

    usage_days_since_service: int | None = Field(
        default=None,
        strict=True,
        ge=0,
        le=2**63 - 1,
    )

    @model_validator(mode="after")
    def validate_inspection_result(self):

        if (
            self.inspection_result
            == InspectionResult.PASSED
            and self.damage_level >= 2
        ):
            raise ValueError(
                "中度或嚴重損壞的器材不能判定為檢查通過"
            )

        return self


class InspectionRead(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
    )

    inspection_id: int
    unit_id: int
    rental_id: int | None
    inspector_id: int
    inspected_at: datetime
    inspection_result: InspectionResult
    damage_level: int
    notes: str | None
    usage_days_since_service: int | None
    maintenance_cycle: int | None = None


class InspectionError(BaseModel):

    error_code: str
    message: str
    details: dict | None = None
