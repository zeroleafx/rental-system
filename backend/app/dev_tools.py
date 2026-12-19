"""Operator-only commands for a local demo database."""

import argparse
import os
import re
from getpass import getpass
from urllib.parse import urlsplit

from sqlalchemy import delete, select

from app.auth import local
from app.database import SessionLocal
from app.models import AuthSession, Booking, Payment, Role, User
from app.services.payment_confirmation_service import confirm_booking_payment
from app.services.rental_service import BookingServiceError
from app.services.transaction_service import begin_write_transaction


def create_account(username: str, email: str, password: str, role_name: str) -> int:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,100}", username):
        raise ValueError("使用者名稱須為 3～100 個英數字或 ._-")
    email = email.strip().casefold()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        raise ValueError("請輸入有效的 Email")
    if not 8 <= len(password) <= 16:
        raise ValueError("密碼須為 8～16 字元")
    encoded = local.hash_password(password)
    with SessionLocal() as db:
        begin_write_transaction(db)
        existing_owner = None
        if role_name == "Owner":
            existing_owner = db.scalar(select(User).join(Role).where(Role.name.in_(("owner", "Owner"))).limit(1))
        email_query = select(User.id).where(User.email == email)
        if existing_owner is not None:
            email_query = email_query.where(User.id != existing_owner.id)
        if db.scalar(email_query) is not None:
            raise ValueError("Email 已註冊")
        if existing_owner is not None and existing_owner.email is not None:
            raise ValueError("Owner 已存在")
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role is None:
            role = Role(name=role_name)
            db.add(role)
            db.flush()
        if existing_owner is not None:
            existing_owner.username = username
            existing_owner.email = email
            existing_owner.password_hash = encoded
            existing_owner.role_id = role.id
            existing_owner.is_active = True
            db.execute(delete(AuthSession).where(AuthSession.user_id == existing_owner.id))
            db.commit()
            return existing_owner.id
        user = User(username=username, email=email, password_hash=encoded, role_id=role.id, is_active=True)
        db.add(user)
        db.flush()
        user_id = user.id
        db.commit()
        return user_id


def create_admin(username: str, email: str, password: str) -> int:
    return create_account(username, email, password, "admin")


def create_owner(username: str, email: str, password: str) -> int:
    return create_account(username, email, password, "Owner")


def simulate_payment(booking_id: int) -> None:
    reference = f"LOCAL-DEMO-{booking_id}"
    with SessionLocal() as db:
        begin_write_transaction(db)
        booking = db.get(Booking, booking_id)
        if booking is None:
            raise ValueError("找不到指定的預約單")
        payment = db.scalar(select(Payment).where(Payment.merchant_trade_no == reference))
        if payment is None:
            if booking.status != "pending_payment":
                raise ValueError("只有待付款的預約可以建立測試付款")
            if db.scalar(select(Payment.payment_id).where(Payment.booking_id == booking_id).limit(1)):
                raise ValueError("此預約已有付款紀錄")
            payment = Payment(booking_id=booking_id, provider="local_demo",
                              merchant_trade_no=reference, amount=booking.total_amount)
            db.add(payment)
            db.flush()
        elif payment.booking_id != booking_id or payment.provider != "local_demo":
            raise ValueError("測試付款識別碼已被使用")
        payment_id, amount = payment.payment_id, booking.total_amount
        db.commit()
        confirm_booking_payment(db, booking_id, payment_id, amount, reference)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin")
    admin.add_argument("username")
    owner = commands.add_parser("create-owner", help="建立唯一的初始系統擁有者")
    owner.add_argument("username")
    payment = commands.add_parser("simulate-payment")
    payment.add_argument("booking_id", type=int)
    args = parser.parse_args()

    try:
        origin = urlsplit(local.configured_origin())
        if (os.getenv("RENTAL_ENABLE_DEV_TOOLS") != "1" or origin.scheme != "http"
                or origin.hostname not in {"127.0.0.1", "localhost", "::1"}):
            raise ValueError("僅可在明確啟用的本機 HTTP 測試環境執行")
        if args.command in ("create-admin", "create-owner"):
            email = input("Email: ").strip()
            password = getpass("初始帳號密碼：")
            if password != getpass("再次輸入密碼："):
                raise ValueError("兩次輸入的密碼不一致")
            created = (create_owner(args.username, email, password) if args.command == "create-owner"
                       else create_admin(args.username, email, password))
            print(f"已建立帳號 #{created}")
        else:
            simulate_payment(args.booking_id)
            print(f"預約 #{args.booking_id} 的測試付款已確認")
    except (ValueError, BookingServiceError, local.LocalAuthUnavailable) as exc:
        parser.exit(1, f"{exc or '本機登入環境不可用'}\n")


if __name__ == "__main__":
    main()
