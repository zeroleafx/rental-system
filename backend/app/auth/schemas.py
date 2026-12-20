from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class UserRole(str, Enum):
    CUSTOMER = "Customer"
    ADMIN = "Admin"
    OWNER = "Owner"


class AuthenticatedUser(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    username: str = Field(min_length=1, max_length=100)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    role: UserRole
    is_active: bool
    permissions: frozenset[str] = Field(default_factory=frozenset)
