"""Сторожа узла AntiZapret-VPN_new (node-watch, relay-watch, proton-watch): события и потери реле.

Сторожа пишут события строками JSON в SPOOL. Агент узла (или локальный узел) отдаёт их панели вместе
с потерями по реле, а панель шлёт карточки своим ботом: получатели и переключатели - обычные настройки
уведомлений. Пороги из настроек панели приезжают на узел тем же запросом и ложатся в PANEL_CONF;
пока этот файл есть, сторожа не дублируют сообщения через REKEY_URL.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from app.services.app_setting_store import _get_setting, _set_setting

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models import Node

logger = logging.getLogger(__name__)

SPOOL = Path("/var/lib/az-alerts/events.jsonl")
PANEL_CONF = Path("/etc/az-watch-panel.conf")
RELAY_LOG = Path("/var/log/relay-watch.log")

# Порог: (переменная сторожа, по умолчанию, минимум, максимум)
LIMITS: dict[str, tuple[str, int, int, int]] = {
    "relay_loss_max": ("LOSS_MAX", 20, 1, 100),
    "disk_max": ("DISK_MAX", 85, 10, 99),
    "cert_days": ("CERT_DAYS", 14, 1, 60),
}
LIMITS_SETTING = "node_watch_limits"
EVENT_BY_KIND = {
    "relay": "node_relay_loss",
    "disk": "node_disk",
    "cert": "node_cert",
    "tunnel": "node_tunnel",
}
DEFAULT_EVENT = "node_service"
MAX_EVENT_AGE = 12 * 3600
PANEL_HOST_KEY = "panel"


def clamp_limits(raw: dict | None) -> dict[str, int]:
    result = {}
    for key, (_var, default, low, high) in LIMITS.items():
        try:
            value = int((raw or {}).get(key, default))
        except (TypeError, ValueError):
            value = default
        result[key] = max(low, min(high, value))
    return result


# ── На узле ────────────────────────────────────────────────────


def _read_events(after: int) -> tuple[list[dict], int]:
    events, last = [], after
    try:
        lines = SPOOL.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], after
    for line in lines:
        try:
            event = json.loads(line)
            event_id = int(event["id"])
        except (ValueError, KeyError, TypeError):
            continue
        if event_id > after:
            events.append(event)
            last = max(last, event_id)
    return events, last


def read_relay_loss(text: str, now: datetime) -> dict[str, dict[str, float]]:
    """Строки «2026-12-30 18:55:42 ru3 потери=0%» за сутки → {реле: {avg, max, last}}."""
    since = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    values: dict[str, list[int]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 4 or f"{parts[0]} {parts[1]}" < since:
            continue
        loss = parts[3].partition("=")[2].rstrip("%")
        if loss.isdigit():
            values.setdefault(parts[2], []).append(int(loss))
    return {
        name: {"avg": round(sum(items) / len(items), 1), "max": max(items), "last": items[-1]}
        for name, items in values.items()
    }


def _write_limits(limits: dict[str, int]) -> None:
    if not SPOOL.parent.is_dir():  # сторожей на узле нет
        return
    body = "# Пороги из настроек панели (Telegram → Уведомления), перезаписываются\n" + "".join(
        f"{LIMITS[key][0]}={value}\n" for key, value in clamp_limits(limits).items()
    )
    if not PANEL_CONF.is_file() or PANEL_CONF.read_text(encoding="utf-8") != body:
        PANEL_CONF.write_text(body, encoding="utf-8")


def read_node_watch(after: int, limits: dict[str, int]) -> dict:
    _write_limits(limits)
    events, last = _read_events(after)
    try:
        log_text = RELAY_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        log_text = ""
    return {"events": events, "last_id": last, "relays": read_relay_loss(log_text, datetime.now())}


# ── На панели ──────────────────────────────────────────────────


def get_limits(db: Session) -> dict[str, int]:
    try:
        raw = json.loads(_get_setting(db, LIMITS_SETTING, "") or "{}")
    except ValueError:
        raw = {}
    return clamp_limits(raw if isinstance(raw, dict) else {})


def set_limits(db: Session, limits: dict[str, int]) -> None:
    _set_setting(db, LIMITS_SETTING, json.dumps(clamp_limits({**get_limits(db), **limits})))


def _state(db: Session, key: str) -> dict:
    try:
        state = json.loads(_get_setting(db, f"node_watch:{key}", "") or "{}")
    except ValueError:
        state = {}
    return state if isinstance(state, dict) else {}


def relay_loss_by_node(db: Session, node_id: int) -> dict[str, dict]:
    """Потери реле за сутки глазами узла; устаревшие (узел давно не отвечает) не показываются."""
    state = _state(db, str(node_id))
    if time.time() - float(state.get("at") or 0) > 3600:
        return {}
    return state.get("relays") or {}


def _deliver(db: Session, data: dict, *, key: str, node_id: int | None, node_name: str) -> None:
    from app.services.admin_notify import admin_notify_service

    now = time.time()
    for event in data.get("events") or []:
        if now - float(event.get("t") or 0) > MAX_EVENT_AGE:
            continue
        admin_notify_service.send(
            db,
            EVENT_BY_KIND.get(str(event.get("kind")), DEFAULT_EVENT),
            target_type=str(event.get("level") or ""),
            target_name=str(event.get("what") or ""),
            details=str(event.get("value") or ""),
            subject_name=str(event.get("t") or ""),
            node_id=node_id,
            node_name=node_name,
        )
    state = {"last_id": data.get("last_id") or 0, "relays": data.get("relays") or {}, "at": int(now)}
    _set_setting(db, f"node_watch:{key}", json.dumps(state), commit=True)


def collect_node_watch(db: Session, node: Node) -> None:
    """Забрать новые события узла; старый агент без этого запроса просто пропускается."""
    from app.services.node_manager import get_adapter_for_node

    try:
        if (node.node_kind or "vpn").strip().lower() == "proxy":
            return
        after, limits = int(_state(db, str(node.id)).get("last_id") or 0), get_limits(db)
        db.commit()  # не держать транзакцию на время запроса к узлу
        data = get_adapter_for_node(node).get_node_watch(after, limits)
        _deliver(db, data, key=str(node.id), node_id=node.id, node_name=node.name)
    except Exception as exc:  # noqa: BLE001 - сторожа не должны мешать опросу узлов; сессию закроет опрос
        logger.debug("node watch skipped for %s: %s", node.name, exc)


def collect_panel_host_watch() -> None:
    """События самого сервера панели (диск, сертификаты, сервер ключей Proton), если он не узел."""
    from app.database import SessionLocal
    from app.models import Node

    if not SPOOL.is_file():
        return
    with SessionLocal() as db:
        if db.query(Node).filter(Node.is_local.is_(True)).first():
            return
        data = read_node_watch(int(_state(db, PANEL_HOST_KEY).get("last_id") or 0), get_limits(db))
        _deliver(db, data, key=PANEL_HOST_KEY, node_id=None, node_name="Сервер панели")


def event_time(raw: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(raw), timezone.utc)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError, OSError):
        return None
