"""Какие разделы администратор видит в нижнем меню Telegram Mini App."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.services.app_setting_store import _get_setting, _set_setting

_KEY = "tg_mini_hidden_sections"
# Ключ раздела = его адрес в Mini App. «Сводки» и «Настроек» здесь нет: без них приложение негде открыть и настроить.
SECTIONS = {
    "configs": "Конфиги",
    "subscriptions": "Подписки",
    "clients": "Клиенты",
    "requests": "Заявки",
    "messages": "Чат",
    "nodes": "Узлы",
    "warper": "WARP",
    "awg": "AmneziaWG",
    "mtproxy": "MTProxy",
    "unlock-codes": "Unlock-ключи",
    "cidr": "CIDR",
}
DEFAULT_HIDDEN = ("clients", "requests", "unlock-codes", "cidr")


def hidden_sections(db: Session) -> list[str]:
    raw = _get_setting(db, _KEY)
    if not raw:
        return list(DEFAULT_HIDDEN)
    try:
        stored = json.loads(raw)
    except ValueError:
        return list(DEFAULT_HIDDEN)
    return [key for key in SECTIONS if key in stored]


def payload(db: Session) -> dict:
    hidden = hidden_sections(db)
    return {"sections": [{"key": key, "label": label, "visible": key not in hidden} for key, label in SECTIONS.items()]}


def save_hidden(db: Session, hidden: list[str]) -> dict:
    _set_setting(db, _KEY, json.dumps([key for key in SECTIONS if key in hidden]), commit=True)
    return payload(db)
