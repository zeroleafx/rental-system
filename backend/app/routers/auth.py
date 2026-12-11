"""Local account authentication with revocable SQLite sessions."""

import hashlib
import os
import re
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuthSession, Role, User

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
Db = Annotated[Session, Depends(get_db)]
CookieToken = Annotated[str | None, Cookie(alias="rental_session")]
COOKIE_NAME = "rental_session"
SESSION_SECONDS = 8 * 60 * 60


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=128)


class Account(BaseModel):
    user_id: int
    username: str
    role: str


def require_request_header(x_auth_request: Annotated[str | None, Header()] = None):
    # A cross-origin HTML form cannot set this header. Keep credentialed CORS restricted.
    if x_auth_request != "1":
        raise HTTPException(403, "不允許的帳號操作")


def password_digest(password: str, salt: bytes) -> str:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2
    ).hex()


def verify_password(password: str, encoded: str) -> bool:
    match = re.fullmatch(r"scrypt\$([0-9a-f]{32})\$([0-9a-f]{128})", encoded)
    salt = bytes.fromhex(match[1]) if match else bytes(16)
    digest = password_digest(password, salt)
    return bool(match and secrets.compare_digest(digest, match[2]))


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def set_session_cookie(response: Response, token: str, max_age: int):
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=max_age,
        httponly=True,
        samesite="strict",
        secure=os.getenv("AUTH_SECURE_COOKIE", "false").lower() == "true",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"


def current_account(db: Db, rental_session: CookieToken = None) -> Account:
    if rental_session:
        row = db.execute(
            select(User, Role.name)
            .join(Role, Role.id == User.role_id)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(
                AuthSession.token_hash == token_digest(rental_session),
                AuthSession.expires_at > int(time.time()),
                User.is_active.is_(True),
            )
        ).one_or_none()
        if row:
            user, role = row
            return Account(user_id=user.id, username=user.username, role=role)
    raise HTTPException(401, "請先登入")


def require_admin(account: Annotated[Account, Depends(current_account)]) -> Account:
    if account.role != "admin":
        raise HTTPException(403, "需要管理員權限")
    return account


@router.post("/register", response_model=Account, status_code=201, dependencies=[Depends(require_request_header)])
def register(data: Credentials, db: Db):
    username = data.username.strip()
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{3,100}", username) or len(data.password) < 12:
        raise HTTPException(422, "帳號須為 3～100 個英數字或 ._-，密碼至少 12 字元")

    salt = secrets.token_bytes(16)
    encoded = f"scrypt${salt.hex()}${password_digest(data.password, salt)}"
    db.execute(insert(Role).values(name="customer").on_conflict_do_nothing(index_elements=["name"]))
    role_id = db.scalar(select(Role.id).where(Role.name == "customer"))
    user_id = db.scalar(
        insert(User)
        .values(username=username, password_hash=encoded, role_id=role_id)
        .on_conflict_do_nothing(index_elements=["username"])
        .returning(User.id)
    )
    if user_id is None:
        raise HTTPException(409, "帳號已存在")
    db.commit()
    return Account(user_id=user_id, username=username, role="customer")


@router.post("/login", response_model=Account, dependencies=[Depends(require_request_header)])
def login(data: Credentials, db: Db, response: Response, rental_session: CookieToken = None):
    row = db.execute(
        select(User, Role.name).join(Role, Role.id == User.role_id)
        .where(User.username == data.username.strip())
    ).one_or_none()
    user, role = row if row else (None, None)
    valid = verify_password(data.password, user.password_hash if user else "")
    if not valid or user is None or not user.is_active:
        raise HTTPException(401, "帳號或密碼錯誤")

    now = int(time.time())
    db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
    if rental_session:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == token_digest(rental_session)))
    token = secrets.token_urlsafe(32)
    db.add(AuthSession(token_hash=token_digest(token), user_id=user.id, expires_at=now + SESSION_SECONDS))
    account = Account(user_id=user.id, username=user.username, role=role)
    db.commit()
    set_session_cookie(response, token, SESSION_SECONDS)
    return account


@router.get("/me", response_model=Account)
def me(account: Annotated[Account, Depends(current_account)], response: Response):
    response.headers["Cache-Control"] = "no-store"
    return account


@router.post("/logout", status_code=204, dependencies=[Depends(require_request_header)])
def logout(db: Db, rental_session: CookieToken = None):
    if rental_session:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == token_digest(rental_session)))
        db.commit()
    response = Response(status_code=204)
    set_session_cookie(response, "", 0)
    return response
