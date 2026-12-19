"""Stored accounts behind the identities that tests sign in with.

Services only accept an identity whose account already exists, so fixtures seed
the accounts that `make_identity` refers to.
"""
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.auth.schemas import UserRole
from app.models import User
from app.services.user_service import get_or_create_role

ROLE_OFFSETS = {UserRole.CUSTOMER: 0, UserRole.ADMIN: 1000, UserRole.OWNER: 2000}
NUMBERS = (*range(1, 31), 99, 100, 101, 102, 200, 300, 301, 400, 500, 600)
# Bookings and inspections never create accounts, so this count must not change.
SEEDED_ACCOUNTS = len(ROLE_OFFSETS) * len(NUMBERS)


def account_id(number, role=UserRole.CUSTOMER):
    return ROLE_OFFSETS[role] + number


def seed_accounts(engine, username, numbers=NUMBERS):
    """Create one account per role and number; `username` is a format string."""
    with Session(engine) as db:
        existing = set(db.scalars(select(User.id)))
        rows = [
            {"id": account_id(number, role), "username": username.format(number),
             "password_hash": "test-only", "is_active": True,
             "role_id": get_or_create_role(db, role.value).id}
            for role in ROLE_OFFSETS for number in numbers
            if account_id(number, role) not in existing
        ]
        db.execute(insert(User), rows)
        db.commit()
