"""Shared AppSetting key/value helpers used across routers and services."""

from __future__ import annotations

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import AppSetting


def _get_setting(db: Session, key: str, default: str | None = "") -> str | None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else default


def _set_setting(db: Session, key: str, value: str, *, commit: bool = False) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        # параллельный запрос мог создать ту же настройку после нашей проверки
        row = sqlite_insert(AppSetting).values(key=key, value=value)
        db.execute(row.on_conflict_do_update(index_elements=["key"], set_={"value": value}))
    if commit:
        db.commit()
