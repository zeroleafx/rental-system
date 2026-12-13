
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UserRole(str, Enum):
    CUSTOMER = "Customer"
    ADMIN = "Admin"
    OWNER = "Owner"


class AuthenticatedUser(BaseModel):
    model_config = ConfigDict(frozen=True)

    external_user_id: str | None = Field(default=None, min_length=1, max_length=100)
    local_user_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)
    username: str = Field(min_length=1, max_length=100)
    role: UserRole
    is_active: bool
    permissions: frozenset[str] = Field(default_factory=frozenset)

    @model_validator(mode="after")
    def validate_identity(self):
        if (self.external_user_id is None) == (self.local_user_id is None):
            raise ValueError("Exactly one identity source is required")
        return self
