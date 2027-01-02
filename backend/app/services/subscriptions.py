"""Подписки AZ Client: одна ссылка /sub/<token> отдаёт свежие профили с выбранных узлов."""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import re
import secrets
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node, NodeStatus, Subscription, SubscriptionItem, VpnConfig, VpnType
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.crypto import decrypt_secret, encrypt_secret
from app.services.feature_guards import get_feature_service
from app.services.feature_toggles import SUB_ROUTE_INSTALL_CMD
from app.services.ip_restriction import rate_limit_ip_key
from app.services.node_adapter import node_request_timeout_cap
from app.services.node_manager import get_adapter_for_node
from app.services.openvpn_pki import batched_profile_files
from app.services.openvpn_remote_hosts import split_alt
from app.services.profile_delivery import (
    ADDRESS_ORDERS,
    address_kind,
    load_node_remote_hosts,
    node_relays,
    order_hosts,
    pick_hosts,
    read_profile_with_spares,
    relay_addresses,
    relay_key,
    wireguard_host_from_adapter,
    with_live_relays,
)
from app.services.profile_download_name import is_az_profile, openvpn_transport
from app.services.profile_files import profile_files_batch_key
from app.services.rate_limit.sliding_window import LazyRateLimiter

logger = logging.getLogger(__name__)

MODULE = "subscriptions"
FORMAT = "az-subscription"
FORMAT_VERSION = 1
# Не токен: у токена 43 знака. По этому пути панель сама проверяет, что маршрут открыт снаружи.
PING_PATH = "ping"
ROUTE_HEADER = "X-AZ-Sub-Route"

DEFAULT_UPDATE_HOURS = 12
DEFAULT_ADDRESS_ORDER = "domain"
MAX_UPDATE_HOURS = 168
NODE_TIMEOUT_SECONDS = 10.0
MANIFEST_TTL_SECONDS = 30.0

_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
_PROTOCOL_LABELS = {
    "openvpn": "OpenVPN",
    "wireguard": "WG",
    "amneziawg": "AWG 1.5",
    "amneziawg2": "AWG 2",
    "amneziawg3": "AWG 3.1",
}
_ROUTE_LABELS = {"antizapret": "AZ", "vpn": "VPN"}
_FEATURE_BY_PROTOCOL = {
    "openvpn": "openvpn",
    "wireguard": "wireguard",
    "amneziawg": "amneziawg",
    "amneziawg2": "awg2",
    "amneziawg3": "awg3",
}
# У клиента WireGuard на узле два вида файлов: обычный WG и AWG 1.5
_PROTOCOLS_BY_TYPE = {
    VpnType.openvpn: ("openvpn",),
    VpnType.wireguard: ("amneziawg", "wireguard"),
    VpnType.amneziawg2: ("amneziawg2",),
    VpnType.amneziawg3: ("amneziawg3",),
}


class SubscriptionRateLimitService(LazyRateLimiter):
    _prefix = "sub:"
    _label = "Subscription"

    def consume(self, client_ip: str) -> None:
        self._get_limiter().consume(
            rate_limit_ip_key(client_ip), 30, 60.0, detail="Слишком много запросов. Повторите через минуту."
        )


subscription_rate_limit_service = SubscriptionRateLimitService()


# ---- настройки ----


def normalize_base_url(raw: str | None) -> str:
    """«https://sub.example.com[:порт]»; http только на этом же компьютере (стенд). Пусто = адрес панели."""
    value = (raw or "").strip().rstrip("/")
    if not value:
        return ""
    if "://" not in value:
        value = f"https://{value}"
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Неверный адрес: нужен вид https://sub.example.com") from exc
    host = parts.hostname or ""
    local = host in {"127.0.0.1", "localhost"}
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise HTTPException(status_code=400, detail="Нужен адрес https:// — в подписке передаются приватные ключи")
    if (
        not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", host)
        or parts.username
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(status_code=400, detail="Нужен только адрес сайта без пути: https://sub.example.com")
    return f"{parts.scheme}://{host}{f':{port}' if port else ''}"


def default_base_url(db: Session) -> str:
    """Портал, если он опубликован, иначе сама панель; без HTTPS адреса нет."""
    from app.services.client_portal import resolve_portal_base_url
    from app.services.panel_publish_info import resolve_published_url_root

    for candidate in (resolve_portal_base_url(db), resolve_published_url_root()):
        parts = urlsplit(candidate or "")
        if parts.scheme == "https" and parts.netloc:
            return f"https://{parts.netloc}"
    return ""


def get_base_url(db: Session) -> str:
    return (_get_setting(db, "subscription_base_url") or "") or default_base_url(db)


def normalize_update_hours(value: object) -> int:
    try:
        return max(1, min(int(str(value)), MAX_UPDATE_HOURS))
    except (TypeError, ValueError):
        return DEFAULT_UPDATE_HOURS


def get_update_hours(db: Session) -> int:
    return normalize_update_hours(_get_setting(db, "subscription_update_hours", str(DEFAULT_UPDATE_HOURS)))


def get_address_order(db: Session, sub: Subscription | None = None) -> str:
    value = (sub.address_order if sub else "") or _get_setting(db, "subscription_address_order") or ""
    return value if value in ADDRESS_ORDERS else DEFAULT_ADDRESS_ORDER


def address_choice(sub: Subscription, node_id: int) -> tuple[str, set[str]]:
    """(both | direct | relay, ключи убранных реле): своё у узла, иначе общее для подписки."""
    own = _node_addresses(sub).get(str(node_id), {})
    return own.get("mode") or sub.address_mode or "both", set(own.get("without") or [])


def _node_addresses(sub: Subscription) -> dict[str, dict]:
    return json.loads(sub.node_addresses or "{}")


def _install_command(base: str) -> str:
    host = urlsplit(base).hostname if base else ""
    return f"{SUB_ROUTE_INSTALL_CMD} {host}" if host else SUB_ROUTE_INSTALL_CMD


def settings_payload(db: Session) -> dict:
    try:
        check = json.loads(_get_setting(db, "subscription_route_check") or "null")
    except ValueError:
        check = None
    base = get_base_url(db)
    if check and check.get("base_url") != base:  # адрес сменили: старая проверка про него ничего не говорит
        check = None
    return {
        "enabled": get_feature_service().is_enabled(MODULE),
        "base_url": _get_setting(db, "subscription_base_url") or "",
        "effective_base_url": base,
        "update_hours": get_update_hours(db),
        "address_order": get_address_order(db),
        "install_command": _install_command(base),
        "check": check,
    }


def save_settings(
    db: Session, *, base_url: str | None = None, update_hours: int | None = None, address_order: str | None = None
) -> dict:
    if base_url is not None:
        _set_setting(db, "subscription_base_url", normalize_base_url(base_url))
    if update_hours is not None:
        _set_setting(db, "subscription_update_hours", str(normalize_update_hours(update_hours)))
        _manifest_cache.clear()
    if address_order is not None:
        _set_setting(db, "subscription_address_order", address_order)
        _manifest_cache.clear()
    db.commit()
    return settings_payload(db)


def probe_route(base: str) -> tuple[str, str]:
    """(состояние, пояснение) по живому запросу на публичный адрес, как его сделает клиент."""
    if not base:
        return "no_url", "Не задан публичный адрес с HTTPS. Укажите домен, на котором открывается панель или портал."
    try:
        response = httpx.get(f"{base}/sub/{PING_PATH}", timeout=6.0, follow_redirects=False)
    except httpx.TimeoutException:
        return "unreachable", "Адрес не ответил за 6 секунд. Проверьте DNS-запись домена и порт в брандмауэре."
    except httpx.HTTPError as exc:
        cause: BaseException | None = exc
        while cause is not None:
            if isinstance(cause, ssl.SSLError):
                return "tls", "Сертификат сайта не подходит к этому адресу: приложение его не примет."
            cause = cause.__cause__ or cause.__context__
        return "unreachable", "К адресу не удалось подключиться. Проверьте DNS-запись домена и порт в брандмауэре."
    if response.status_code == 401:
        return "auth", (
            "Путь /sub/ закрыт паролем сайта (ответ 401). "
            "Команда ниже откроет только /sub/, пароль на саму панель останется."
        )
    if response.status_code == 403:
        return "blocked", "Сайт отвечает 403: путь /sub/ закрывает правило доступа (allow/deny) или Cloudflare."
    try:
        ours = response.status_code == 200 and response.json().get("service") == FORMAT
    except (ValueError, AttributeError):
        ours = False
    if not ours:
        return "no_route", f"По этому адресу /sub/ не ведёт в панель (ответ {response.status_code})."
    if ROUTE_HEADER not in response.headers and get_settings().behind_nginx:
        return "no_route", (
            "Путь /sub/ идёт через общий маршрут сайта: нет ограничения запросов в Nginx, "
            "а токен может попасть в его журналы."
        )
    return "ready", "Маршрут /sub/ открыт снаружи и защищён."


def check_route(db: Session) -> dict:
    base = get_base_url(db)
    enabled = get_feature_service().is_enabled(MODULE)
    db.rollback()  # чтение открыло транзакцию; на время запроса наружу она не нужна
    state, message = probe_route(base) if enabled else ("disabled", "Сначала включите модуль.")
    try:
        count = int(json.loads(_get_setting(db, "subscription_route_check") or "{}").get("count", 0))
    except (ValueError, AttributeError):
        count = 0
    check = {
        "state": state,
        "ok": state == "ready",
        "message": message,
        "base_url": base,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": count + 1,
    }
    _set_setting(db, "subscription_route_check", json.dumps(check, ensure_ascii=False), commit=True)
    return settings_payload(db)


# ---- подписки ----


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _set_new_token(sub: Subscription) -> None:
    token = secrets.token_urlsafe(32)
    sub.token_hash = _hash(token)
    sub.token_encrypted = encrypt_secret(token, get_settings().secret_key)


def subscription_url(db: Session, sub: Subscription) -> str | None:
    """None: не задан адрес или сменился SECRET_KEY (сама ссылка при этом работает, показать её нечем)."""
    base = get_base_url(db)
    if not base:
        return None
    try:
        return f"{base}/sub/{decrypt_secret(sub.token_encrypted, get_settings().secret_key)}"
    except InvalidToken:
        return None


def kinds_for(config: VpnConfig) -> list[str]:
    service = get_feature_service()
    return [
        f"{protocol}:{route}"
        for protocol in _PROTOCOLS_BY_TYPE.get(config.vpn_type, ())
        if service.is_enabled(_FEATURE_BY_PROTOCOL[protocol])
        for route in _ROUTE_LABELS
    ]


def _possible_kinds(vpn_type: VpnType) -> list[str]:
    return [f"{protocol}:{route}" for protocol in _PROTOCOLS_BY_TYPE.get(vpn_type, ()) for route in _ROUTE_LABELS]


ALL_KINDS = frozenset(kind for vpn_type in _PROTOCOLS_BY_TYPE for kind in _possible_kinds(vpn_type))


def kind_label(kind: str) -> str:
    protocol, _, route = kind.partition(":")
    return f"{_PROTOCOL_LABELS.get(protocol, protocol)} {_ROUTE_LABELS.get(route, route)}"


def candidates(db: Session) -> list[dict]:
    rows = (
        db.query(VpnConfig, Node)
        .join(Node, Node.id == VpnConfig.node_id)
        .filter(VpnConfig.ha_primary_config_id.is_(None))
        .order_by(Node.name, VpnConfig.client_name, VpnConfig.id)
        .all()
    )
    return [
        {
            "config_id": config.id,
            "node_id": node.id,
            "node": node.label,
            "client_name": config.client_name,
            "kinds": [{"kind": kind, "label": kind_label(kind)} for kind in kinds_for(config)],
        }
        for config, node in rows
    ]


def node_entries(db: Session) -> list[dict]:
    """Входы каждого VPN-узла: прямые адреса и RU-прокси, из которых собираются профили."""
    relays = relay_addresses(db)
    out = []
    for node in db.query(Node).filter(Node.node_kind.notin_(("proxy", "mtproxy"))).order_by(Node.name).all():
        known = node_relays(db, node.id)
        direct: list[dict] = []
        found: dict[str, dict] = {}
        for item in with_live_relays(db, node.id, load_node_remote_hosts(db, node.id)):
            address = split_alt(item)[1]
            kind = address_kind(address, relays)
            if kind != "relay":
                direct.append({"address": address, "kind": kind})
                continue
            key, name, status = relay_key(address, known)
            found.setdefault(key, {"key": key, "name": name, "status": status, "addresses": []})["addresses"].append(address)
        out.append({"id": node.id, "name": node.label, "direct": direct, "relays": list(found.values())})
    return out


def _state(sub: Subscription) -> str:
    if not sub.enabled:
        return "disabled"
    if sub.expires_at and sub.expires_at <= datetime.utcnow():
        return "expired"
    return "active"


def _utc_iso(value: datetime | None) -> str | None:
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def _ids(value: str | None) -> list[int]:
    return [int(part) for part in (value or "").split(",") if part]


def selected_profiles(db: Session, sub: Subscription) -> list[tuple[str, VpnConfig, Node]]:
    """Состав прямо сейчас: выбранное вручную, затем всё, что подходит под автоподбор."""
    rows = [
        tuple(row)
        for row in db.query(SubscriptionItem.kind, VpnConfig, Node)
        .join(VpnConfig, VpnConfig.id == SubscriptionItem.config_id)
        .join(Node, Node.id == VpnConfig.node_id)
        .filter(SubscriptionItem.subscription_id == sub.id)
        .order_by(SubscriptionItem.position)
        .all()
    ]
    if sub.auto_client:
        seen = {(config.id, kind) for kind, config, _ in rows}
        found = (
            db.query(VpnConfig, Node)
            .join(Node, Node.id == VpnConfig.node_id)
            .filter(VpnConfig.client_name == sub.auto_client, VpnConfig.ha_primary_config_id.is_(None))
            .order_by(Node.name, VpnConfig.id)
            .all()
        )
        # раздел протокола не проверяем: временно выключенный иначе удалил бы профили на устройствах
        rows += [
            (kind, config, node)
            for kind in sub.auto_kinds.split(",")
            for config, node in found
            if kind in _possible_kinds(config.vpn_type) and (config.id, kind) not in seen
        ]
    excluded = set(_ids(sub.excluded_nodes))
    rank = {node_id: index for index, node_id in enumerate(_ids(sub.node_order))}
    rows = [row for row in rows if row[2].id not in excluded]
    return sorted(rows, key=lambda row: rank.get(row[2].id, len(rank)))


def subscription_payload(db: Session, sub: Subscription) -> dict:
    return {
        "id": sub.id,
        "name": sub.name,
        "enabled": sub.enabled,
        "state": _state(sub),
        "expires_at": _utc_iso(sub.expires_at),
        "created_at": _utc_iso(sub.created_at),
        "last_access_at": _utc_iso(sub.last_access_at),
        "last_client": sub.last_client,
        "url": subscription_url(db, sub),
        "items": [{"config_id": item.config_id, "kind": item.kind} for item in sub.items],
        "auto": {"client_name": sub.auto_client, "kinds": sub.auto_kinds.split(",")} if sub.auto_client else None,
        "excluded_nodes": _ids(sub.excluded_nodes),
        "node_order": _ids(sub.node_order),
        "address_order": sub.address_order or "",
        "address_mode": sub.address_mode or "both",
        "node_addresses": _node_addresses(sub),
        "profile_count": len(selected_profiles(db, sub)),
    }


def get_subscription(db: Session, subscription_id: int) -> Subscription:
    sub = db.get(Subscription, subscription_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Подписка не найдена")
    return sub


def save_subscription(db: Session, sub: Subscription | None, values: dict) -> Subscription:
    """Создаёт или правит подписку; в ``values`` только переданные поля."""
    if sub is None:
        sub = Subscription()
        _set_new_token(sub)
        db.add(sub)
    for key in ("name", "enabled", "expires_at", "address_order", "address_mode"):
        if key in values:
            setattr(sub, key, values[key])
    if "auto" in values:
        auto = values["auto"]
        sub.auto_client = auto["client_name"] if auto else None
        sub.auto_kinds = ",".join(dict.fromkeys(auto["kinds"])) if auto else ""
    for key in ("excluded_nodes", "node_order"):
        if key in values:
            setattr(sub, key, ",".join(map(str, dict.fromkeys(values[key]))))
    if "node_addresses" in values:
        own = {str(key): value for key, value in values["node_addresses"].items() if value["mode"] or value["without"]}
        sub.node_addresses = json.dumps(own) if own else ""
    if not sub.auto_client:
        sub.excluded_nodes = ""  # исключение относится к автоподбору: выбранное вручную не должно молча пропадать
    if "items" in values:
        wanted = list(dict.fromkeys((int(item["config_id"]), str(item["kind"])) for item in values["items"]))
        configs = {row.id: row for row in db.query(VpnConfig).filter(VpnConfig.id.in_({c for c, _ in wanted})).all()}
        known = {(item.config_id, item.kind): item for item in sub.items}
        items = []
        for position, (config_id, kind) in enumerate(wanted):
            item = known.get((config_id, kind))
            if item is None:
                # уже выбранное не проверяем: раздел протокола могли временно выключить
                if config_id not in configs or kind not in kinds_for(configs[config_id]):
                    raise HTTPException(status_code=400, detail="Выбранный профиль уже удалён. Обновите страницу.")
                item = SubscriptionItem(config_id=config_id, kind=kind)
            item.position = position
            items.append(item)
        sub.items = items
    sub.updated_at = datetime.utcnow()
    db.commit()
    _manifest_cache.clear()
    return sub


def rotate_token(db: Session, sub: Subscription) -> Subscription:
    _set_new_token(sub)
    sub.updated_at = datetime.utcnow()
    db.commit()
    return sub


def find_by_token(db: Session, token: str) -> Subscription:
    sub = None
    if _TOKEN_RE.fullmatch(token):
        sub = db.query(Subscription).filter(Subscription.token_hash == _hash(token)).first()
    if sub is None:
        raise HTTPException(status_code=404, detail="Ссылка недействительна или перевыпущена")
    state = _state(sub)
    if state != "active":
        detail = "Подписка отключена" if state == "disabled" else "Срок подписки истёк"
        raise HTTPException(status_code=403, detail=detail)
    return sub


def touch(db: Session, sub: Subscription, user_agent: str) -> None:
    now = datetime.utcnow()
    client = re.sub(r"[^\w .;:/()+-]", "", user_agent)[:80]
    if sub.last_client == client and sub.last_access_at and now - sub.last_access_at < timedelta(minutes=1):
        return
    sub.last_access_at, sub.last_client = now, client
    db.commit()


# ---- состав подписки ----

_manifest_cache: dict[int, tuple[tuple, float, dict]] = {}
_manifest_locks: dict[int, threading.Lock] = {}


def country_code(label: str) -> str | None:
    """Страна узла из его имени: флаг-эмодзи или код («DE1», «LV»). RU последней: «LV через RU2» — это Латвия."""
    flags = [ord(ch) - 0x1F1E6 for ch in label if 0x1F1E6 <= ord(ch) <= 0x1F1FF]
    codes = [chr(65 + a) + chr(65 + b) for a, b in zip(flags[::2], flags[1::2])]
    codes += re.findall(r"(?<![A-Za-z])([A-Z]{2})(?![A-Za-z])", label)
    codes = [code for code in codes if code != "AZ"]
    return next((code for code in codes if code != "RU"), codes[0] if codes else None)


def _node_paths(adapter, wanted: list[tuple[VpnConfig, str]]) -> dict[tuple[int, str], str]:
    """Путь файла для каждого выбранного вида профиля."""
    from app.services.client_portal import _awg3_portal_entries

    configs = list({config.id: config for config, _ in wanted}.values())
    regular = [(c.client_name, c.vpn_type) for c in configs if c.vpn_type != VpnType.amneziawg3]
    listed = batched_profile_files(adapter, regular) if regular else {}
    paths: dict[tuple[int, str], str] = {}
    for config in configs:
        if config.vpn_type == VpnType.amneziawg3:
            files = _awg3_portal_entries(adapter, config.client_name)
        elif listed is None:
            files = adapter.get_profile_files(config.client_name, config.vpn_type)
        else:
            files = listed.get(profile_files_batch_key(config.client_name, config.vpn_type), [])
        for item in files:
            path, protocol, variant = item.get("path") or "", item.get("protocol") or "", item.get("variant") or ""
            if protocol == "openvpn" and openvpn_transport(variant, path) != "both":
                continue  # общий файл уже содержит и UDP, и TCP
            if not path or not path.startswith("awg3:") and not path.lower().endswith((".conf", ".ovpn")):
                continue
            route = "antizapret" if is_az_profile(variant=variant, path=path) else "vpn"
            paths.setdefault((config.id, f"{protocol or config.vpn_type.value}:{route}"), path)
    return paths


def _read_node(
    adapter, hosts: list[str], wanted: list[tuple[VpnConfig, str]], mode: str, relays: set[str]
) -> dict[tuple[int, str], tuple]:
    """Без обращений к базе: работает в отдельном потоке. Чего нет в ответе, то сейчас недоступно."""
    out: dict[tuple[int, str], tuple] = {}
    if mode == "relay" and not hosts:
        return out
    try:
        paths = _node_paths(adapter, wanted)
        wireguard_host = None if hosts or not paths else wireguard_host_from_adapter(adapter)
    except Exception as exc:  # noqa: BLE001 - молчащий узел не должен ломать остальную подписку
        logger.warning("subscription: node is unavailable (%s)", type(exc).__name__)
        return out
    for key, path in paths.items():
        if key not in {(config.id, kind) for config, kind in wanted}:
            continue
        try:
            config, spare = read_profile_with_spares(adapter, path, hosts, wireguard_host=wireguard_host)
            kinds = {item["kind"] == "relay" for item in profile_addresses({"config": config, "spare": spare}, relays)}
            # без подходящего адреса в файле остаётся записанный на узле: «только RU-прокси» не должно выдать прямой
            if mode != "both" and (mode == "direct") in kinds:
                logger.warning("subscription: no %s address for a profile", mode)
                continue
            out[key] = config, spare
        except Exception as exc:  # noqa: BLE001
            logger.warning("subscription: profile is unavailable (%s)", type(exc).__name__)
    return out


def _collect(db: Session, sub: Subscription) -> dict:
    rows = selected_profiles(db, sub)
    by_node: dict[int, tuple[Node, list[tuple[VpnConfig, str]]]] = {}
    for kind, config, node in rows:
        by_node.setdefault(node.id, (node, []))[1].append((config, kind))

    ready: dict[tuple[int, str], tuple] = {}
    first, relays = get_address_order(db, sub), relay_addresses(db)
    with ThreadPoolExecutor(max_workers=8) as pool, node_request_timeout_cap(NODE_TIMEOUT_SECONDS):
        jobs = []
        for node, wanted in by_node.values():
            if node.status == NodeStatus.offline:
                continue
            try:
                adapter = get_adapter_for_node(node)
                mode, without = address_choice(sub, node.id)
                hosts = with_live_relays(db, node.id, load_node_remote_hosts(db, node.id))
                hosts = order_hosts(pick_hosts(hosts, mode, without, relays, node_relays(db, node.id)), first, relays)
            except Exception as exc:  # noqa: BLE001 - узел без ключа или с повреждёнными настройками
                logger.warning("subscription: node_id=%s skipped (%s)", node.id, type(exc).__name__)
                continue
            jobs.append(pool.submit(contextvars.copy_context().run, _read_node, adapter, hosts, wanted, mode, relays))
        for job in jobs:
            ready.update(job.result())

    several = len({config.client_name for _, config, _ in rows}) > 1
    profiles, unavailable = [], []
    for kind, config, node in rows:
        profile_id = f"{config.id}-{kind.replace(':', '-')}"
        found = ready.get((config.id, kind))
        if found is None or not found[0].strip():
            unavailable.append(profile_id)
            continue
        label = node.label
        protocol, _, route = kind.partition(":")
        profiles.append(
            {
                "id": profile_id,
                "name": f"{label} {kind_label(kind)}" + (f" {config.client_name}" if several else ""),
                "country": country_code(label) or country_code(node.name),
                "protocol": protocol,
                "route": "split" if route == "antizapret" else "full",
                "config": found[0],
                "spare": found[1],
            }
        )
    return {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "title": sub.name,
        "update_interval_hours": get_update_hours(db),
        "expires_at": _utc_iso(sub.expires_at),
        "profiles": profiles,
        # Профиль в подписке есть, но узел сейчас не ответил: клиент оставляет у себя прежний.
        "unavailable": unavailable,
    }


def build_manifest(db: Session, sub: Subscription) -> dict:
    """Готовый список живёт полминуты: несколько устройств сразу не опрашивают узлы заново."""
    # номер удалённой подписки SQLite отдаёт новой, поэтому сверяется и токен; updated_at — правки из другого процесса
    stamp = (sub.token_hash, sub.updated_at)
    with _manifest_locks.setdefault(sub.id, threading.Lock()):
        cached = _manifest_cache.get(sub.id)
        if cached and cached[0] == stamp and time.monotonic() - cached[1] < MANIFEST_TTL_SECONDS:
            return cached[2]
        manifest = _collect(db, sub)
        if not manifest["unavailable"]:
            _manifest_cache[sub.id] = (stamp, time.monotonic(), manifest)
        return manifest


def profile_addresses(profile: dict, relays: set[str]) -> list[dict]:
    """Адреса профиля в том порядке, в котором их пробует приложение."""
    config = profile["config"]
    found = re.findall(r"(?mi)^[ \t]*Endpoint[ \t]*=[ \t]*(\S+)", config)
    for host, port in re.findall(r"(?m)^[ \t]*remote[ \t]+(\S+)[ \t]+(\d+)", config):
        found.append(f"[{host}]:{port}" if ":" in host else f"{host}:{port}")
    return [
        {"address": address, "kind": address_kind(address, relays)}
        for address in dict.fromkeys([*found, *profile["spare"]])
    ]


def used_bytes(db: Session, sub: Subscription) -> int:
    from app.services.client_portal import _traffic_by_protocol_for_clients

    clients: dict[int, dict[str, set[str]]] = {}
    for _, config, _ in selected_profiles(db, sub):
        clients.setdefault(config.node_id, {}).setdefault(config.client_name, set()).add(config.vpn_type.value)
    return sum(
        value
        for node_id, names in clients.items()
        for by_protocol in _traffic_by_protocol_for_clients(db, node_id=node_id, clients=names).values()
        for value in by_protocol.values()
    )


def etag_matches(header: str | None, etag: str) -> bool:
    """Слабое сравнение: сжатие на прокси превращает "x" в W/"x"."""
    tags = {part.strip().removeprefix("W/") for part in (header or "").split(",")}
    return "*" in tags or etag in tags
