
from datetime import datetime, timedelta
from math import ceil
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
    RentalEvent,
    User,
)
def create_booking(
    db: Session,
    user_id: int,
    rental_items: list[dict],
):
    """
    建立一筆包含一台或多台器材的租借訂單。
    """

    # 1. 檢查使用者是否存在且啟用
    user = db.get(User, user_id)

    if user is None or not user.is_active:
        raise ValueError("使用者不存在或帳號已停用")

    # 2. 檢查訂單是否有租借項目
    if not rental_items:
        raise ValueError("訂單至少需要一項器材")

    # 3. 檢查租借項目的基本資料
    for item in rental_items:

        # 確認是否有提供 unit_id
        if "unit_id" not in item:
            raise ValueError("缺少實體器材編號")

        # 確認 unit_id 是否為正整數
        if (
            not isinstance(item["unit_id"], int)
            or isinstance(item["unit_id"], bool)
            or item["unit_id"] <= 0
        ):
            raise ValueError("實體器材編號必須是正整數")

        if "start_at" not in item or "end_at" not in item:
            raise ValueError("缺少租借開始或結束時間")

        if not isinstance(item["start_at"], datetime):
            raise ValueError("租借開始時間格式錯誤")

        if not isinstance(item["end_at"], datetime):
            raise ValueError("租借結束時間格式錯誤")

        # 不允許混用有時區與無時區的 datetime
        if (
            item["start_at"].tzinfo is not None
            or item["end_at"].tzinfo is not None
        ):
            raise ValueError("租借時間必須使用不含時區的 datetime")

        if item["start_at"] >= item["end_at"]:
            raise ValueError("租借結束時間必須晚於開始時間")
    # 4. 檢查器材是否可以出租
    unit_ids = [item["unit_id"] for item in rental_items]

    # 不允許同一台實體器材在同一筆訂單中重複出現
    if len(unit_ids) != len(set(unit_ids)):
        raise ValueError("同一台器材不能在同一筆訂單中重複預約")

    units = db.scalars(
        select(EquipmentUnit)
        .where(EquipmentUnit.unit_id.in_(unit_ids))
    ).all()

    # 確認所有器材都存在
    if len(units) != len(unit_ids):
        raise ValueError("找不到部分實體器材")

    # 建立 unit_id 對應實體器材的字典
    unit_map = {unit.unit_id: unit for unit in units}

    for unit in units:
        if unit.unit_status != "available":
            raise ValueError(
                f"實體器材 {unit.unit_id} 目前無法出租"
            )

        equipment = db.get(Equipment, unit.equipment_id)

        if equipment is None or not equipment.is_listed:
            raise ValueError(
                f"實體器材 {unit.unit_id} 所屬的器材未上架"
            )
    # 5. 檢查是否與既有租借紀錄重疊
    now = datetime.now()

    occupying_booking_statuses = [
        "pending_payment",
        "payment_verifying",
        "confirmed",
        "cancel_requested",
        "cancel_rejected",
        "refunding",
    ]

    occupying_rental_statuses = [
        "pending",
        "confirmed",
        "checked_out",
    ]

    for item in rental_items:
        overlap = db.scalar(
            select(Rental)
            .join(
                Booking,
                Rental.booking_id == Booking.booking_id
            )
            .where(
                Rental.unit_id == item["unit_id"],
                Rental.start_at < item["end_at"],
                Rental.end_at > item["start_at"],
                Rental.status.in_(occupying_rental_statuses),
                Booking.status.in_(occupying_booking_statuses),
            )
            .limit(1)
        )

        if overlap is not None:
            raise ValueError(
                f"實體器材 {item['unit_id']} 在指定租期內已被預約"
            )
    # 6. 計算每台器材的租金
    rental_records = []
    total_amount = 0

    for item in rental_items:
        unit = unit_map[item["unit_id"]]
        equipment = db.get(Equipment, unit.equipment_id)

        duration = item["end_at"] - item["start_at"]

        # 不滿 24 小時的部分也算一天
        rental_days = ceil(duration.total_seconds() / 86400)

        daily_rate = equipment.daily_rate
        rental_amount = daily_rate * rental_days

        rental_records.append({
            "unit_id": unit.unit_id,
            "daily_rate_at_booking": daily_rate,
            "start_at": item["start_at"],
            "end_at": item["end_at"],
            "rental_days": rental_days,
            "rental_amount": rental_amount,
        })

        total_amount += rental_amount
    # 7. 建立訂單與租借紀錄
    try:
        booking = Booking(
            booking_number=f"BK-{uuid4().hex[:12].upper()}",
            user_id=user_id,
            total_amount=total_amount,
            status="pending_payment",
            payment_deadline_at=now + timedelta(minutes=15),
        )

        db.add(booking)
        db.flush()

        # 建立每台器材的租借紀錄
        for record in rental_records:
            rental = Rental(
                booking_id=booking.booking_id,
                unit_id=record["unit_id"],
                daily_rate_at_booking=record["daily_rate_at_booking"],
                start_at=record["start_at"],
                end_at=record["end_at"],
                rental_days=record["rental_days"],
                rental_amount=record["rental_amount"],
                status="pending",
            )

            db.add(rental)

        db.flush()

        # 正式提交整筆訂單
        db.commit()

        # 在提交前重新讀取訂單資料
        db.refresh(booking)

    except Exception:
        db.rollback()
        raise

    return booking
def checkout_booking(db: Session, booking_id: int):
    """
    將整筆訂單中的所有器材一起取件。

    規則：
    1. 訂單必須存在。
    2. 訂單必須處於 confirmed 狀態。
    3. 所有 Rental 必須處於 confirmed 狀態。
    4. 全部成功後，所有 Rental 改為 checked_out。
    5. 每筆 Rental 都新增一筆 RentalEvent。
    """

    # 1. 查詢訂單
    booking = db.get(Booking, booking_id)

    if booking is None:
        raise ValueError("找不到這筆訂單")

    if booking.status != "confirmed":
        raise ValueError("只有已確認的訂單才能取件")

    # 2. 查詢這筆訂單的所有租借紀錄
    rentals = db.scalars(
        select(Rental)
        .where(Rental.booking_id == booking_id)
        .with_for_update()
    ).all()

    if not rentals:
        raise ValueError("訂單沒有租借紀錄")

    # 3. 確認所有器材都可以取件
    for rental in rentals:
        if rental.status != "confirmed":
            raise ValueError("訂單內有器材尚未確認，無法整筆取件")

    # 4. 一起更新所有器材
    for rental in rentals:
        rental.status = "checked_out"

        event = RentalEvent(
            rental_id=rental.rental_id,
            event_type="checked_out",
            notes="整筆訂單取件"
        )
        db.add(event)

    # 5. 提交交易
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return rentals

def return_booking(db: Session, booking_id: int):
    """
    將整筆訂單中的所有器材一起歸還。

    規則：
    1. 訂單必須存在。
    2. 訂單必須處於 confirmed 狀態。
    3. 所有 Rental 必須處於 checked_out 狀態。
    4. 全部 Rental 改為 returned。
    5. 所有 EquipmentUnit 改為 maintenance，等待管理者檢查。
    6. 每筆 Rental 都新增一筆 RentalEvent。
    7. Booking 改為 completed。
    """

    # 1. 查詢訂單
    booking = db.get(Booking, booking_id)

    if booking is None:
        raise ValueError("找不到這筆訂單")

    if booking.status != "confirmed":
        raise ValueError("只有已確認的訂單才能歸還")

    # 2. 查詢訂單中的所有租借紀錄
    rentals = db.scalars(
        select(Rental)
        .where(Rental.booking_id == booking_id)
        .with_for_update()
    ).all()

    if not rentals:
        raise ValueError("訂單沒有租借紀錄")

    # 3. 確認所有器材都已取件
    for rental in rentals:
        if rental.status != "checked_out":
            raise ValueError("訂單內有器材尚未取件，無法整筆歸還")

    # 4. 一起更新所有器材
    try:
        for rental in rentals:
            # 更新租借紀錄
            rental.status = "returned"

            # 將實體器材設為維護中，暫停出租
            unit = db.get(EquipmentUnit, rental.unit_id)

            if unit is None:
                raise ValueError(
                    f"找不到實體器材 {rental.unit_id}"
                )

            unit.unit_status = "maintenance"

            # 新增歸還事件
            event = RentalEvent(
                rental_id=rental.rental_id,
                event_type="returned",
                notes="整筆訂單歸還，等待管理者檢查"
            )
            db.add(event)

        # 5. 更新整筆訂單狀態
        booking.status = "completed"

        # 6. 提交交易
        db.commit()

    except Exception:
        db.rollback()
        raise

    return rentals
