
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class UserRole(str, Enum):
    CUSTOMER = "Customer"
    ADMIN = "Admin"
    OWNER = "Owner"


class AuthenticatedUser(BaseModel):
    model_config = ConfigDict(frozen=True)

    external_user_id: str = Field(min_length=1, max_length=100)
    username: str = Field(min_length=1, max_length=100)
    role: UserRole
    is_active: bool
    permissions: frozenset[str] = Field(default_factory=frozenset)
