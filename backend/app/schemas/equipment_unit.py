
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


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


class EquipmentUnitError(BaseModel):

    error_code: str
    message: str
    details: dict | None = None
