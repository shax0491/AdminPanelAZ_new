from __future__ import annotations

import ipaddress
import json
import logging
import re
from pathlib import PurePosixPath

from sqlalchemy.orm import Session

from app.models import Node, VpnType
from app.services.openvpn_pki import batched_profile_files
from app.services.profile_files import extract_client_from_profile_filename, profile_files_batch_key
from app.services.openvpn_remote_hosts import HostsList, _is_relay_port, apply_openvpn_remote_hosts, hosts_for_client, ovpn_ipv4_only, parse_hosts_json, plain_hosts, split_alt, split_host_port
from app.services.vpn_profile_visibility import protocol_key_from_file
from app.services.wireguard_endpoint import apply_first_remote_endpoint, apply_wireguard_endpoint_host, relay_endpoint

logger = logging.getLogger(__name__)

# Profile paths per agent request: a node with thousands of profiles is patched in a few
# round-trips instead of one read+write pair per file.
PATCH_PATHS_PER_REQUEST = 200

_WIREGUARD_PROTOCOLS = ("wireguard", "amneziawg", "amneziawg2")


def expand_relay_hosts(db: Session, node_id: int, hosts: list[str]) -> list[str]:
    """Адрес привязанного прокси-узла без порта получает порт из базы реле, которую сообщает его агент."""
    bases: dict[str, int] = {}
    for proxy in db.query(Node).filter(Node.node_kind == "proxy", Node.linked_vpn_node_id == node_id).all():
        try:
            base = json.loads(proxy.node_metadata or "{}").get("relay_port_base")
        except (TypeError, ValueError):
            continue
        if isinstance(base, int):
            for address in (proxy.host, proxy.ipv4_address):
                if address:
                    bases[address.lower()] = base
    out = []
    for item in hosts:
        tag, address = split_alt(item)  # «вход=адрес»: порт дописывается к адресу, тег остаётся
        if address.lower() in bases:
            address = f"{address}:{bases[address.lower()] + 1}"
        out.append(f"{tag}={address}" if tag else address)
    return out


def with_live_relays(db: Session, node_id: int, hosts: list[str]) -> list[str]:
    """Адреса узла, сверенные с прокси-узлами панели: порт сообщает агент реле, привязку задаёт карточка реле.

    Привязанное реле, которого нет в списке, добавляется; реле, привязанное к другим узлам, убирается.
    Если у узла нет ни одного привязанного реле с известным портом, список остаётся как записан.
    """
    mine: list[tuple[list[str], int]] = []
    ours: dict[str, int] = {}
    foreign: set[str] = set()
    for proxy in db.query(Node).filter(Node.node_kind == "proxy").order_by(Node.id).all():
        try:
            base = json.loads(proxy.node_metadata or "{}").get("relay_port_base")
        except (TypeError, ValueError, AttributeError):
            continue
        addresses = [a.lower() for a in (proxy.host, proxy.ipv4_address) if a]
        if not isinstance(base, int) or not addresses:
            continue
        if proxy.linked_vpn_node_id == node_id:
            mine.append((addresses, base))
            ours.update(dict.fromkeys(addresses, base))
        else:
            foreign.update(addresses)
    if not mine:
        return hosts
    foreign -= ours.keys()  # одно реле обслуживает несколько узлов, у каждого свои порты

    def live(address: str) -> str | None:
        host, port = split_host_port(address)
        if host.lower() in foreign:
            return None
        base = ours.get(host.lower())
        return address if base is None or port and int(port) // 100 == base // 100 else f"{host}:{base + 1}"

    out: list[str] = []
    place = None  # новое реле встаёт за прежними или на место убранного; если реле не было, то в конец
    for item in hosts:
        tag, address = split_alt(item)
        fresh = live(address)
        if fresh is not None:
            out.append(f"{tag}={fresh}" if tag else fresh)
        if fresh is None or split_host_port(address)[0].lower() in ours:
            place = len(out)
    listed = {split_host_port(split_alt(item)[1])[0].lower() for item in hosts}
    added = [f"{own[0]}:{base + 1}" for own, base in mine if listed.isdisjoint(own)]
    place = len(out) if place is None else place
    out[place:place] = dict.fromkeys(added)
    if not isinstance(hosts, HostsList):
        return out
    override = {name: fresh for name, address in hosts.override.items() if (fresh := live(address))}
    return HostsList(out, hosts.assign, override)


ADDRESS_ORDERS = {
    "domain": ("domain", "ip", "relay"),
    "ip": ("ip", "domain", "relay"),
    "relay": ("relay", "domain", "ip"),
}


def relay_addresses(db: Session) -> set[str]:
    """Домены и IP всех прокси-узлов панели."""
    rows = db.query(Node.host, Node.ipv4_address, Node.ipv6_address).filter(Node.node_kind == "proxy").all()
    return {address.lower() for row in rows for address in row if address}


def address_kind(address: str, relays: set[str]) -> str:
    """domain | ip | relay для «адрес», «адрес:порт» и «[IPv6]:порт»."""
    host, port = split_host_port(address)
    if address.startswith("["):
        host, _, port = address[1:].partition("]:")
    if host.lower() in relays or (port and _is_relay_port(port)):
        return "relay"
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "domain"
    return "ip"


def node_relays(db: Session, node_id: int) -> dict[str, tuple[str, str, str | None]]:
    """Адрес реле → (ключ, имя, статус) для прокси-узлов этого VPN-узла, затем для остальных с тем же адресом."""
    proxies = db.query(Node).filter(Node.node_kind == "proxy").order_by(Node.id).all()
    out: dict[str, tuple[str, str, str | None]] = {}
    for proxy in sorted(proxies, key=lambda row: row.linked_vpn_node_id != node_id):
        for address in (proxy.host, proxy.ipv4_address, proxy.ipv6_address):
            if address:
                # «RU3_DE1» - реле RU3 для узла DE1
                out.setdefault(address.lower(), (str(proxy.id), proxy.label.partition("_")[0], proxy.status.value))
    return out


def relay_key(address: str, known: dict[str, tuple[str, str, str | None]]) -> tuple[str, str, str | None]:
    """Реле, записанное в адресах узла без карточки прокси, узнаётся по самому адресу."""
    host = split_host_port(address)[0].lower()
    return known.get(host) or (host, host, None)


def pick_hosts(
    hosts: list[str], mode: str, without: set[str], relays: set[str], known: dict[str, tuple[str, str, str | None]]
) -> list[str]:
    """Только выбранные входы: прямые, реле или те и другие, без убранных реле."""

    def wanted(address: str) -> bool:
        if address_kind(address, relays) != "relay":
            return mode != "relay"
        return mode != "direct" and relay_key(address, known)[0] not in without

    out = [item for item in hosts if wanted(split_alt(item)[1])]
    if not isinstance(hosts, HostsList):
        return out
    return HostsList(out, hosts.assign, {name: address for name, address in hosts.override.items() if wanted(address)})


def order_hosts(hosts: list[str], first: str, relays: set[str]) -> list[str]:
    """Адреса по видам, внутри вида порядок карточки узла; свой «Адрес входа» клиента остаётся первым."""
    rank = {kind: index for index, kind in enumerate(ADDRESS_ORDERS[first])}
    out = sorted(hosts, key=lambda item: rank[address_kind(split_alt(item)[1], relays)])
    return HostsList(out, hosts.assign, hosts.override) if isinstance(hosts, HostsList) else out


def load_node_remote_hosts(db: Session, node_id: int | None) -> list[str]:
    if not node_id:
        return []
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        return []
    raw = parse_hosts_json(node.openvpn_remote_hosts, include_alt=True)
    hosts = expand_relay_hosts(db, node_id, raw)
    # «Адрес входа» клиента хранится так, как строка записана в списке (без порта реле)
    expanded = {split_alt(a)[1]: split_alt(b)[1] for a, b in zip(raw, hosts)} | {a: split_alt(b)[1] for a, b in zip(raw, hosts)}
    from app.models import ConfigTag, VpnConfig, VpnConfigTagLink

    # свой адрес входа у отдельных клиентов (VpnConfig.entry_host)
    # строка должна быть в текущем списке remote (удалили — у клиента стандартный адрес); «ru2=ip:порт» -> «ip:порт»
    override = {
        name.lower(): expanded[host]
        for name, host in db.query(VpnConfig.client_name, VpnConfig.entry_host)
        .filter(VpnConfig.node_id == node_id, VpnConfig.entry_host.isnot(None), VpnConfig.entry_host != "")
        .all()
        if host in raw
    }
    if not override and not any(split_alt(h)[0] for h in hosts):
        return hosts
    # теги клиентов: тег с именем входа выбирает адрес (см. hosts_for_client)

    rows = (
        db.query(VpnConfig.client_name, ConfigTag.name)
        .join(VpnConfigTagLink, VpnConfigTagLink.vpn_config_id == VpnConfig.id)
        .join(ConfigTag, ConfigTag.id == VpnConfigTagLink.tag_id)
        .filter(VpnConfig.node_id == node_id)
        .all()
    )
    assign: dict[str, list[str]] = {}
    for client, tag in rows:
        assign.setdefault(client.lower(), []).append(tag.lower())
    return HostsList(hosts, assign, override)


def _openvpn_profile_paths(adapter, names: list[str]) -> tuple[list[str], list[str]]:
    """Deduplicated .ovpn paths of the given clients, listed in batched requests."""
    listed = batched_profile_files(adapter, [(name, VpnType.openvpn) for name in names]) if names else {}
    paths: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for name in names:
        files = None
        if listed is not None:
            files = listed.get(profile_files_batch_key(name, VpnType.openvpn))
        if files is None:
            try:
                files = adapter.get_profile_files(name, VpnType.openvpn)
            except Exception as exc:  # noqa: BLE001 - one unreadable client must not stop the patch
                warnings.append(f"{name}: {exc}")
                continue
        for item in files:
            path = item.get("path") or ""
            if not path or not path.lower().endswith(".ovpn") or path in seen:
                continue
            seen.add(path)
            paths.append(path)
    return paths, warnings


def patch_remote_hosts_in_files(adapter, hosts: list[str], paths: list[str]) -> dict:
    """Rewrite ``remote`` lines inside the given .ovpn files on the node itself."""
    if not hosts:
        return {"patched": 0, "warnings": []}
    patched = 0
    warnings: list[str] = []
    for path in dict.fromkeys(paths):
        try:
            raw = adapter.read_profile_file(path)
            new = apply_openvpn_remote_hosts(raw, hosts)
            if new != raw:
                adapter.write_profile_file(path, new)
                patched += 1
        except Exception as exc:  # noqa: BLE001 - one unreadable profile must not stop the batch
            warnings.append(f"{path}: {exc}")
    return {"patched": patched, "warnings": warnings}


def _patch_paths_on_the_node(batch_patch, hosts: list[str], paths: list[str]) -> tuple[int, list[str]] | None:
    """Node-side patch over PATCH_PATHS_PER_REQUEST chunks; ``None`` when the route is absent."""
    patched = 0
    warnings: list[str] = []
    for start in range(0, len(paths), PATCH_PATHS_PER_REQUEST):
        try:
            result = batch_patch(hosts, paths[start : start + PATCH_PATHS_PER_REQUEST])
        except Exception as exc:  # noqa: BLE001 - the caller retries file by file
            logger.warning("OpenVPN remote-hosts batch patch unavailable, patching file by file: %s", exc)
            return None
        if result is None:
            return None
        patched += int(result.get("patched") or 0)
        warnings.extend(str(item) for item in result.get("warnings") or [])
    return patched, warnings


def patch_openvpn_profiles_on_node(
    adapter,
    hosts: list[str],
    *,
    client_names: list[str] | None = None,
) -> dict:
    """Rewrite remote lines in on-disk .ovpn files (after add or client.sh 4).

    Empty ``hosts`` is a no-op. When ``client_names`` is set, only those clients are patched.
    Failures on individual files are collected in ``warnings``; they never undo a completed
    create/recreate.
    """
    hosts = plain_hosts(hosts)  # адреса «_2=…» подставляются только при выдаче
    if not hosts:
        return {"patched": 0, "warnings": []}
    if client_names is not None:
        names = list(client_names)
    else:
        try:
            names = adapter.list_openvpn_clients()
        except Exception as exc:  # noqa: BLE001
            return {"patched": 0, "warnings": [str(exc)]}
    paths, warnings = _openvpn_profile_paths(adapter, names)

    batch_patch = getattr(adapter, "patch_openvpn_profile_remote_hosts", None)
    if batch_patch is not None and paths:
        result = _patch_paths_on_the_node(batch_patch, hosts, paths)
        if result is not None:
            patched, node_warnings = result
            warnings.extend(node_warnings)
            if warnings:
                logger.warning(
                    "OpenVPN remote-hosts disk patch: %s file(s) ok, warnings=%s",
                    patched,
                    warnings,
                )
            return {"patched": patched, "warnings": warnings}

    patched = 0
    fallback = patch_remote_hosts_in_files(adapter, hosts, paths)
    patched += int(fallback["patched"])
    warnings.extend(str(item) for item in fallback["warnings"])
    if warnings:
        logger.warning(
            "OpenVPN remote-hosts disk patch: %s file(s) ok, warnings=%s",
            patched,
            warnings,
        )
    return {"patched": patched, "warnings": warnings}


def wireguard_host_from_adapter(adapter) -> str:
    """Live WIREGUARD_HOST from AntiZapret setup on the node (client.sh source)."""
    try:
        raw = adapter.get_antizapret_settings()
    except Exception as exc:  # noqa: BLE001 — delivery must still return the file
        logger.warning("profile delivery: WIREGUARD_HOST unavailable, keeping profile Endpoint: %s", exc)
        return ""
    if not isinstance(raw, dict):
        return ""
    host = raw.get("wireguard_host")
    if not isinstance(host, str):
        return ""
    return host.strip()


AWG3_VIRTUAL_PREFIX = "awg3:"


def profile_files_for_delivery(adapter, client_name: str, vpn_type) -> list[dict]:
    """Файлы профиля для выдачи (бот): у AmneziaWG 3 файлов на узле нет, конфиг собирается из реестра
    клиентов по виртуальному пути awg3:<запись>, как в портале."""
    from app.models import VpnType

    vt = vpn_type if isinstance(vpn_type, VpnType) else VpnType(str(vpn_type))
    if vt == VpnType.amneziawg3:
        from app.services.client_portal import _awg3_portal_entries

        entries = _awg3_portal_entries(adapter, client_name)
        for item in entries:
            item.setdefault("filename", f"{item['variant']}-{client_name}-awg3.conf")
        return entries
    return adapter.get_profile_files(client_name, vt)


def _node_ipv6_off(adapter) -> bool:
    """Ползунок Dual-Stack узла выключен: профили всех клиентов только IPv4, даже без строки в ipv6-profile.txt."""
    try:
        return (adapter.get_ipv6_status() or {}).get("enabled") is False
    except Exception as exc:  # noqa: BLE001 - выдача не должна падать из-за статуса IPv6
        logger.warning("profile delivery: ipv6 status unavailable: %s", exc)
        return False


_WG_LIST_LINE = re.compile(r"(?mi)^([ \t]*(?:Address|AllowedIPs|DNS)[ \t]*=[ \t]*)([^\r\n]*)(\r?\n|\Z)")


def wg_ipv4_only(content: str) -> str:
    """Профиль WG/AWG без IPv6 в Address, AllowedIPs и DNS; строка, где был только IPv6, убирается. Файл на узле не меняется."""

    def line(match: re.Match) -> str:
        items = [item.strip() for item in match[2].split(",") if item.strip()]
        keep = [item for item in items if ":" not in item]
        if len(keep) == len(items):
            return match[0]
        return f"{match[1]}{', '.join(keep)}{match[3]}" if keep else ""

    return _WG_LIST_LINE.sub(line, content)


def _client_is_ipv4_only(adapter, client: str) -> bool:
    """Строка «имя ipv4» в ipv6-profile.txt узла; без строки клиент считается dual, как в awg3_clients."""
    try:
        text = adapter.read_config_file("ipv6-profile.txt")
    except Exception as exc:  # noqa: BLE001 - выдача не должна падать из-за этого файла
        logger.warning("profile delivery: ipv6-profile.txt unavailable: %s", exc)
        return False
    names = {client, f"antizapret-{client}"}
    return any(p[0] in names and p[1] == "ipv4" for p in (ln.split() for ln in str(text).splitlines()) if len(p) >= 2)


def _needs_wireguard_host(path: str) -> bool:
    return protocol_key_from_file(protocol="", path=path) in _WIREGUARD_PROTOCOLS


def read_profile_file_for_delivery(
    adapter,
    path: str,
    hosts: list[str],
    *,
    wireguard_host: str | None = None,
) -> str:
    """One profile as the client downloads it.

    ``wireguard_host`` lets a caller serving several files resolve WIREGUARD_HOST once for the
    whole delivery instead of asking the node again for every file.
    """
    return read_profile_with_spares(adapter, path, hosts, wireguard_host=wireguard_host)[0]


def wireguard_spares(raw: str, hosts: list[str]) -> list[str]:
    """Остальные адреса узла для WG/AWG как «host:port»: первый уже стоит в Endpoint, порт реле считается от порта узла."""
    native = re.search(r"(?mi)^[ \t]*Endpoint[ \t]*=[ \t]*\S+:(\d+)", raw)
    if native is None:
        return []
    out = []
    for item in hosts[1:]:
        host, port = relay_endpoint(item, native[1])
        out.append(f"[{host}]:{port}" if ":" in host else f"{host}:{port}")
    return list(dict.fromkeys(out))


def read_profile_with_spares(
    adapter,
    path: str,
    hosts: list[str],
    *,
    wireguard_host: str | None = None,
) -> tuple[str, list[str]]:
    """Профиль как при скачивании и его запасные адреса; у OpenVPN они уже в самом файле строками remote."""
    if path.startswith(AWG3_VIRTUAL_PREFIX):
        client = path[len(AWG3_VIRTUAL_PREFIX):]
    else:
        fname = PurePosixPath(path.replace("\\", "/")).name
        # имя клиента, а не имя файла: по нему ищутся «Адрес входа» и теги (antizapret-alice-(host)-wg.conf -> alice)
        client = extract_client_from_profile_filename(fname) or PurePosixPath(fname).stem
    hosts = hosts_for_client(hosts, client)
    if path.startswith(AWG3_VIRTUAL_PREFIX):
        cfg = adapter.awg3_client_config(path[len(AWG3_VIRTUAL_PREFIX):])
        if _node_ipv6_off(adapter):
            cfg = wg_ipv4_only(cfg)
        return (apply_first_remote_endpoint(cfg, hosts[0]), wireguard_spares(cfg, hosts)) if hosts else (cfg, [])
    raw = adapter.read_profile_file(path)
    name = PurePosixPath(path.replace("\\", "/")).name
    if name.lower().endswith(".ovpn"):
        out = apply_openvpn_remote_hosts(raw, hosts)
        if _node_ipv6_off(adapter):
            return ovpn_ipv4_only(out, filters=False), []
        return (ovpn_ipv4_only(out) if _client_is_ipv4_only(adapter, client) else out), []
    proto = protocol_key_from_file(protocol="", path=path)
    if proto in _WIREGUARD_PROTOCOLS or name.lower().endswith(".conf"):
        if _node_ipv6_off(adapter):
            raw = wg_ipv4_only(raw)
        # GubernievS / AZ-AWG2: Endpoint host is WIREGUARD_HOST, never the OpenVPN remote list.
        # Proxy is opt-in (remotes save with apply_to_wireguard writes WIREGUARD_HOST).
        # Port stays from the profile (stock AWG ports or az-awg2 random UDP from services.env).
        # Первая строка адресов подключения узла (РУ-реле host:порт или прямой адрес) — Endpoint всех WG/AWG; порт реле считается по порту узла
        if hosts:
            return apply_first_remote_endpoint(raw, hosts[0]), wireguard_spares(raw, hosts)
        host = wireguard_host if wireguard_host is not None else wireguard_host_from_adapter(adapter)
        return apply_wireguard_endpoint_host(raw, host), []
    return raw, []


def read_profile_files_for_delivery(adapter, paths: list[str], hosts: list[str]) -> list[str]:
    """Several profiles for one delivery: WIREGUARD_HOST is fetched once for the batch."""
    wireguard_host: str | None = None
    if any(_needs_wireguard_host(path) for path in paths):
        wireguard_host = wireguard_host_from_adapter(adapter)
    return [
        read_profile_file_for_delivery(adapter, path, hosts, wireguard_host=wireguard_host)
        for path in paths
    ]
