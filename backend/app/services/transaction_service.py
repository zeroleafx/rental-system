
from sqlalchemy import text
from sqlalchemy.orm import Session


def begin_write_transaction(db: Session):
    """
    在執行資料庫查詢之前，
    先取得 SQLite 寫入交易鎖。
    """

    if db.in_transaction():

        raise RuntimeError(
            "Write transaction must start before database queries."
        )

    if db.get_bind().dialect.name == "sqlite":

        db.execute(text("BEGIN IMMEDIATE"))

    else:

        raise RuntimeError(
            "This write transaction strategy requires SQLite."
        )
