"""Resolve issued VPN tunnel (local) IPs for clients."""

from __future__ import annotations

import logging
import re
from collections import defaultdict

from sqlalchemy import desc, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import TrafficSessionState, VpnType
from app.services.awg3_clients import base_name as awg3_base_name
from app.services.node_adapter import NodeAdapter

logger = logging.getLogger(__name__)

_WG_INTERFACES = ("antizapret", "vpn")
_CLIENT_RE = re.compile(r"^#\s*Client\s*=\s*(.+)$", re.I)
_PEER_RE = re.compile(r"^\[Peer\]$", re.I)
_ALLOWED_IPS_RE = re.compile(r"^AllowedIPs\s*=\s*(.+)$", re.I)


def normalize_tunnel_ip(raw: str | None) -> str | None:
    """Return a clean display IP from AllowedIPs / virtual_address."""
    if not raw:
        return None
    parts: list[str] = []
    for chunk in str(raw).split(","):
        token = chunk.strip()
        if not token or token in {"(none)", "none", "(null)"}:
            continue
        # Strip CIDR / ports: 10.0.0.2/32, 10.0.0.2:1194 → 10.0.0.2
        host = token.split("/", 1)[0].strip()
        if ":" in host and host.count(":") == 1 and "." in host:
            # IPv4:port
            host = host.split(":", 1)[0].strip()
        if host and host not in parts:
            parts.append(host)
    if not parts:
        return None
    return ", ".join(parts)


def parse_wireguard_allowed_ips_by_client(content: str) -> dict[str, list[str]]:
    """Parse `# Client =` + `AllowedIPs` pairs from a WG server conf."""
    result: dict[str, list[str]] = defaultdict(list)
    pending_client = ""
    current_client = ""

    for raw in (content or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m_client = _CLIENT_RE.match(line)
        if m_client:
            pending_client = m_client.group(1).strip()
            continue
        if _PEER_RE.match(line):
            current_client = pending_client
            pending_client = ""
            continue
        if not current_client:
            continue
        m_ips = _ALLOWED_IPS_RE.match(line)
        if not m_ips:
            continue
        ip = normalize_tunnel_ip(m_ips.group(1))
        if not ip:
            continue
        key = current_client.strip().lower()
        if not key:
            continue
        for part in ip.split(", "):
            if part and part not in result[key]:
                result[key].append(part)
    return dict(result)


def _merge_ip(target: dict[str, list[str]], key: str, raw: str | None) -> None:
    ip = normalize_tunnel_ip(raw)
    if not ip:
        return
    bucket = target.setdefault(key, [])
    for part in ip.split(", "):
        if part and part not in bucket:
            bucket.append(part)


def _format_map(raw: dict[str, list[str]]) -> dict[str, str]:
    return {key: ", ".join(ips) for key, ips in raw.items() if ips}


def load_wireguard_local_ip_map(adapter: NodeAdapter) -> dict[str, str]:
    collected: dict[str, list[str]] = {}
    for interface in _WG_INTERFACES:
        try:
            content = adapter.read_wireguard_server_config(interface)
        except Exception:
            logger.debug("local ip: read wireguard config %s failed", interface, exc_info=True)
            continue
        parsed = parse_wireguard_allowed_ips_by_client(content or "")
        for key, ips in parsed.items():
            bucket = collected.setdefault(key, [])
            for ip in ips:
                if ip not in bucket:
                    bucket.append(ip)
    # Fallback: live wg dump, only for clients missing from the server confs.
    # Merging it for every client piled other peers' IPs onto one name (5 IPs on one card).
    try:
        for peer in adapter.parse_wireguard_status():
            name = (peer.client_name or "").strip().lower()
            if not name or name in collected:
                continue
            _merge_ip(collected, name, peer.allowed_ips)
    except Exception:
        logger.debug("local ip: wireguard status failed", exc_info=True)
    return _format_map(collected)


def load_amneziawg2_local_ip_map(adapter: NodeAdapter) -> dict[str, str]:
    collected: dict[str, list[str]] = {}
    for interface in ("antizapret2", "vpn2"):
        try:
            content = adapter.read_amneziawg2_server_config(interface)
        except Exception:
            logger.debug("local ip: read awg2 config %s failed", interface, exc_info=True)
            continue
        for key, ips in parse_wireguard_allowed_ips_by_client(content or "").items():
            for ip in ips:
                _merge_ip(collected, key, ip)
    return _format_map(collected)


def load_awg3_local_ip_map(adapter: NodeAdapter) -> dict[str, str]:
    """AWG3 registry keeps two records per client (<name>_az, <name>_vpn); merge them by base name."""
    collected: dict[str, list[str]] = {}
    try:
        records = adapter.awg3_list_clients()
    except Exception:
        logger.debug("local ip: awg3 list failed", exc_info=True)
        return {}
    for record in records:
        key = awg3_base_name(str(record.get("name") or "")).strip().lower()
        if key:
            _merge_ip(collected, key, record.get("ip"))
            _merge_ip(collected, key, record.get("ip6"))
    return _format_map(collected)


def load_openvpn_local_ip_map(
    adapter: NodeAdapter,
    db: Session | None = None,
    *,
    node_id: int | None = None,
    client_names: set[str] | None = None,
) -> dict[str, str]:
    collected: dict[str, list[str]] = {}

    try:
        clients, _source = adapter.get_openvpn_status_snapshot()
        for client in clients:
            key = (client.common_name or "").strip().lower()
            if not key:
                continue
            if client_names is not None and key not in client_names:
                continue
            _merge_ip(collected, key, client.virtual_address)
    except Exception:
        logger.debug("local ip: openvpn status failed", exc_info=True)

    if db is not None and node_id is not None:
        missing = None
        if client_names is not None:
            missing = {name for name in client_names if name not in collected}
            if not missing:
                return _format_map(collected)
        try:
            query = (
                db.query(TrafficSessionState.common_name, TrafficSessionState.virtual_address)
                .filter(
                    TrafficSessionState.node_id == node_id,
                    TrafficSessionState.virtual_address.isnot(None),
                    TrafficSessionState.virtual_address != "",
                    # История общая для всех протоколов: адреса WireGuard/AmneziaWG сюда не берём.
                    ~TrafficSessionState.profile.like("%wg%"),
                )
                .order_by(desc(TrafficSessionState.last_seen_at), desc(TrafficSessionState.id))
            )
            if missing is not None:
                query = query.filter(func.lower(TrafficSessionState.common_name).in_(list(missing)))
            for common_name, virtual_address in query.limit(2000).all():
                key = (common_name or "").strip().lower()
                if not key or key in collected:
                    continue
                if client_names is not None and key not in client_names:
                    continue
                _merge_ip(collected, key, virtual_address)
        except SQLAlchemyError:
            logger.debug("local ip: session state query failed node_id=%s", node_id, exc_info=True)

    return _format_map(collected)


def build_client_local_ip_map(
    adapter: NodeAdapter,
    db: Session | None = None,
    *,
    node_id: int | None = None,
    configs: list | None = None,
) -> dict[str, str]:
    """
    Map lowercased client_name → issued local/VPN IP(s).

    WireGuard: AllowedIPs from server conf (issued at create).
    OpenVPN: live virtual_address, else last known from traffic sessions.
    """
    collected: dict[str, list[str]] = {}

    wg_names: set[str] | None = None
    ovpn_names: set[str] | None = None
    awg3_names: set[str] | None = None
    if configs is not None:
        wg_names = set()
        ovpn_names = set()
        awg3_names = set()
        for config in configs:
            key = (getattr(config, "client_name", "") or "").strip().lower()
            if not key:
                continue
            vpn_type = getattr(config, "vpn_type", None)
            if vpn_type == VpnType.wireguard or vpn_type == "wireguard":
                wg_names.add(key)
            elif vpn_type == VpnType.amneziawg3 or vpn_type == "amneziawg3":
                awg3_names.add(key)
            else:
                ovpn_names.add(key)

    if configs is None or wg_names:
        for key, ip in load_wireguard_local_ip_map(adapter).items():
            if wg_names is not None and key not in wg_names:
                continue
            _merge_ip(collected, key, ip)

    if configs is None or awg3_names:
        for key, ip in load_awg3_local_ip_map(adapter).items():
            if awg3_names is not None and key not in awg3_names:
                continue
            _merge_ip(collected, key, ip)

    if configs is None or ovpn_names:
        for key, ip in load_openvpn_local_ip_map(
            adapter,
            db,
            node_id=node_id,
            client_names=ovpn_names,
        ).items():
            _merge_ip(collected, key, ip)

    return _format_map(collected)


def local_ip_kind(vpn_type) -> str:
    """Какой источник адресов у карточки: wg (conf сервера), awg3 (реестр), ovpn (статус OpenVPN)."""
    v = getattr(vpn_type, "value", vpn_type)
    if v == "wireguard":
        return "wg"
    if v in ("amneziawg2", "amneziawg3"):
        return "awg2" if v == "amneziawg2" else "awg3"
    return "ovpn"


def build_client_local_ip_map_by_kind(
    adapter: NodeAdapter,
    db: Session | None = None,
    *,
    node_id: int | None = None,
    configs: list,
) -> dict[tuple[str, str], str]:
    """(имя клиента в нижнем регистре, kind) -> адреса ИМЕННО этого протокола.

    build_client_local_ip_map сливает всё по имени, и на карточке WireGuard оказывались адреса OpenVPN и AWG3 того же клиента.
    """
    kinds: dict[str, set[str]] = {"wg": set(), "awg2": set(), "awg3": set(), "ovpn": set()}
    for config in configs:
        key = (getattr(config, "client_name", "") or "").strip().lower()
        if key:
            kinds[local_ip_kind(getattr(config, "vpn_type", None))].add(key)
    result: dict[tuple[str, str], str] = {}
    if kinds["wg"]:
        for key, ip in load_wireguard_local_ip_map(adapter).items():
            if key in kinds["wg"]:
                result[(key, "wg")] = ip
    if kinds["awg2"]:
        for key, ip in load_amneziawg2_local_ip_map(adapter).items():
            if key in kinds["awg2"]:
                result[(key, "awg2")] = ip
    if kinds["awg3"]:
        for key, ip in load_awg3_local_ip_map(adapter).items():
            if key in kinds["awg3"]:
                result[(key, "awg3")] = ip
    if kinds["ovpn"]:
        for key, ip in load_openvpn_local_ip_map(adapter, db, node_id=node_id, client_names=kinds["ovpn"]).items():
            result[(key, "ovpn")] = ip
    return result

