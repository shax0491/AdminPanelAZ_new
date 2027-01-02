from __future__ import annotations

import ipaddress
import json
import re

from app.services.wireguard_endpoint import RELAY_NATIVE_PORTS, relay_endpoint

MAX_OPENVPN_REMOTE_HOSTS = 8

_REMOTE_RE = re.compile(
    r"^(?P<prefix>\s*)remote\s+(?P<host>\S+)\s+(?P<port>\d+)(?:\s+(?P<proto>\S+))?\s*$"
)
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*$"
)


# «ru2=77.1.2.3:6100» - именованный вход: получают клиенты с тегом «ru2» (или, по-старому, с именем на «ru2»); обычные адреса - для остальных
_ALT_RE = re.compile(r"^(?P<sfx>[A-Za-z0-9_-]{1,20})=(?P<addr>\S+)$")


class RemoteHostsError(ValueError):
    """Validation error with a Russian message in args[0]."""


def split_host_port(value: str) -> tuple[str, str | None]:
    """«host:port» -> (host, port); без порта (или IPv6-литерал) порт None."""
    v = (value or "").strip()
    if v.count(":") == 1:
        h, _, p = v.partition(":")
        if p.isdigit():
            return h, p
    return v, None


def host_only(value: str) -> str:
    return split_host_port(value)[0]


def validate_host(host: str) -> str:
    value, port = split_host_port(host)
    if port is not None:
        if not 1 <= int(port) <= 65535:
            raise RemoteHostsError(f"Некорректный порт: {port}")
        return f"{validate_host(value)}:{port}"
    if not value:
        raise RemoteHostsError("Адрес не может быть пустым")
    if any(ch.isspace() for ch in value):
        raise RemoteHostsError("Адрес не должен содержать пробелы")
    if value.lower().startswith(("http://", "https://", "ftp://", "file://")):
        raise RemoteHostsError("Укажите IP или домен без схемы URL")
    if "/" in value or "\\" in value or "@" in value:
        raise RemoteHostsError("Недопустимые символы в адресе")
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        parsed = None
    if parsed is not None:
        return str(parsed)
    if not _HOSTNAME_RE.match(value):
        raise RemoteHostsError(f"Некорректный адрес: {value}")
    return value


def split_alt(value: str) -> tuple[str | None, str]:
    """«_2=host:port» -> («_2», «host:port»); обычный адрес -> (None, адрес)."""
    m = _ALT_RE.match((value or "").strip())
    return (m.group("sfx"), m.group("addr")) if m else (None, (value or "").strip())


def remap_entry_hosts(old: list[str], new: list[str], current: dict[int, str]) -> dict[int, str | None]:
    """Синхронизация «Адреса входа» клиентов со списком remote: id -> новое значение (None = сбросить).
    Адрес остался в списке — без изменений; строка заменена на месте — клиент получает новую;
    строка удалена — сброс на стандартный."""
    out: dict[int, str | None] = {}
    for cid, val in current.items():
        if val in new:
            continue
        i = old.index(val) if val in old else -1
        out[cid] = new[i] if 0 <= i < len(new) and new[i] not in old else None
    return out


def plain_hosts(hosts: list[str] | None) -> list[str]:
    return [h for h in (hosts or []) if split_alt(h)[0] is None]


class HostsList(list):
    """Адреса узла + таблица «клиент -> теги» (assign): тег клиента с именем входа выбирает строку «вход=адрес»."""

    assign: dict[str, list[str]]
    override: dict[str, str]  # клиент -> свой адрес входа (VpnConfig.entry_host)

    def __init__(self, items=(), assign: dict[str, list[str]] | None = None, override: dict[str, str] | None = None):
        super().__init__(items)
        self.assign = assign or {}
        self.override = override or {}


def hosts_for_client(hosts: list[str] | None, client_name: str) -> list[str]:
    """Адреса для клиента. 1) тег клиента = имя входа («ru2=1.2.3.4:6100», тег «ru2»);
    2) устаревшее правило: суффикс имени клиента равен имени входа («_2=…» и клиент «…_2»); 3) обычные адреса."""
    alts = [(sfx, a) for sfx, a in (split_alt(h) for h in hosts or []) if sfx]
    assign = getattr(hosts, "assign", None) or {}
    name = (client_name or "").lower()
    # запись реестра AmneziaWG 3 «имя_az» / «имя_vpn» -> имя клиента
    keys = {name} | {name[: -len(x)] for x in ("_az", "_vpn") if name.endswith(x) and len(name) > len(x)}
    override = getattr(hosts, "override", None) or {}
    own = next((override[k] for k in keys if k in override), None)
    if own:  # выбранный адрес первым (AWG/WG берут первый), остальные — запасные remote для OpenVPN
        return [own] + [h for h in plain_hosts(hosts) if h != own]
    tags = {t for k in keys for t in assign.get(k, [])}
    matched = [a for sfx, a in alts if sfx.lower() in tags]
    if not matched:
        matched = [a for sfx, a in alts if re.search(re.escape(sfx) + r"(?=$|[-.(])", client_name or "")]
    return matched or plain_hosts(hosts)


def normalize_hosts(hosts: list[str] | None) -> list[str]:
    if not hosts:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in hosts:
        if raw is None or str(raw).strip() == "":
            continue
        sfx, addr = split_alt(str(raw))
        h = validate_host(addr)
        if sfx:
            h = f"{sfx}={h}"
        key = h.lower()
        if key in seen:
            raise RemoteHostsError(f"Дубликат адреса: {h}")
        seen.add(key)
        out.append(h)
    if len(out) > MAX_OPENVPN_REMOTE_HOSTS:
        raise RemoteHostsError(f"Не больше {MAX_OPENVPN_REMOTE_HOSTS} адресов")
    return out


def parse_hosts_json(raw: str | None, *, include_alt: bool = False) -> list[str]:
    if raw is None or not isinstance(raw, (str, bytes, bytearray)):
        return []
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    if not text.strip():
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    try:
        hosts = normalize_hosts([str(x) for x in data])
        return hosts if include_alt else plain_hosts(hosts)
    except RemoteHostsError:
        return []


def hosts_to_json(hosts: list[str]) -> str:
    return json.dumps(list(hosts), ensure_ascii=False)


def align_remote_hosts_to_domain(domain: str) -> list[str]:
    """Replace remotes with ``domain`` only — HA «Домен» must drop foreign hosts.

    Polluted lists (proxy remotes from another HA) used to stay after the new
    domain as 2nd/3rd entries; client.sh 4 then wrote all of them into .ovpn.
    Proxy / multi-remote for this node is set again via «Адреса подключения».
    """
    host = (domain or "").strip()
    return [host] if host else []


def sync_openvpn_host_from_remotes(
    adapter_factory,
    hosts: list[str],
    *,
    apply_to_wireguard: bool = False,
) -> list[str]:
    """Best-effort OPENVPN_HOST=hosts[0], optionally WIREGUARD_HOST too.

    ``apply_to_wireguard`` is the GubernievS proxy.sh step: the same client-facing
    proxy IP goes into AWG/WG Endpoint. Default off — OpenVPN remotes must not
    silently rewrite AmneziaWG.

    ``adapter_factory`` is a zero-arg callable that returns a node adapter.
    Empty list must not call the factory or touch settings. Adapter resolve
    and settings update failures become warnings (list already saved).
    """
    if not hosts:
        return []
    # адрес реле в setup не пишется: без пересчёта порта он неработоспособен; берётся первый прямой адрес узла
    direct = next((h for h in plain_hosts(hosts) if split_host_port(h)[1] is None and ":" not in h), None)
    if direct is None:
        return []
    updates: dict[str, str] = {"openvpn_host": direct}
    if apply_to_wireguard:
        updates["wireguard_host"] = direct
    try:
        adapter = adapter_factory()
        adapter.update_antizapret_settings(updates)
        return []
    except Exception as exc:  # noqa: BLE001 — best-effort; list already saved
        detail = getattr(exc, "detail", None) or str(exc)
        keys = "OPENVPN_HOST / WIREGUARD_HOST" if apply_to_wireguard else "OPENVPN_HOST"
        return [f"Не удалось обновить {keys}: {detail}"]


def append_host_to_allow_ips(content: str, host: str) -> tuple[str, bool]:
    """Append ``host`` as a new line in allow-ips.txt if not already present.

    Returns ``(new_content, added)``. Comments and blank lines are ignored for
    duplicate detection; matching is exact on the stripped line.
    """
    lines = content.splitlines()
    existing = {ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")}
    if host in existing:
        return content, False
    body = content.rstrip("\n")
    new = (body + "\n" + host + "\n") if body else (host + "\n")
    return new, True


# порты узла, которые он сам перенаправляет на OpenVPN: 80/508 -> VPN (50080), 443/504 -> AntiZapret (50443)
_OVPN_PORT_ALIASES = {"80": "50080", "508": "50080", "443": "50443", "504": "50443"}


def _is_relay_port(port: str) -> bool:
    # РУ-реле выделяет узлу сотню 6x00..6x06, см. wireguard_endpoint.RELAY_NATIVE_PORTS
    return 6000 <= int(port) < 7000


def _relay_port_for(own_port: str, native_port: str) -> str:
    """Порт реле под порт профиля: «relay:6201» даёт 6201 профилю AntiZapret и 6200 обычному VPN."""
    if not _is_relay_port(own_port):
        return own_port
    if _is_relay_port(native_port):  # файл уже с портами реле (повторная обработка): слой остаётся тем же
        return str(int(own_port) // 100 * 100 + int(native_port) % 100)
    native = _OVPN_PORT_ALIASES.get(native_port, native_port)
    return relay_endpoint(f"relay:{own_port}", native)[1] if int(native) in RELAY_NATIVE_PORTS else own_port


# Порядок как в шаблонах узла; номер в сотне реле: 0 - обычный VPN, 1 - AntiZapret
_OVPN_NATIVE_PORTS = {0: ("50080", "508", "80"), 1: ("50443", "504", "443")}


def _restore_native_pairs(pairs: list[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
    """Файл, где остались одни порты реле (когда-то записан только с адресом реле): собственные порты узла."""
    layers = {int(port) % 100 for port, _ in pairs} & _OVPN_NATIVE_PORTS.keys()
    protos = dict.fromkeys(proto for _, proto in pairs)
    return [(port, proto) for layer in sorted(layers) for proto in protos for port in _OVPN_NATIVE_PORTS[layer]]


def apply_openvpn_remote_hosts(content: str, hosts: list[str]) -> str:
    if not hosts:
        return content
    lines = content.splitlines(keepends=True)
    pairs: list[tuple[str, str | None]] = []
    seen_pairs: set[tuple[str, str | None]] = set()
    remote_idxs: list[int] = []
    for i, line in enumerate(lines):
        bare = line[:-1] if line.endswith("\n") else line
        if bare.endswith("\r"):
            bare = bare[:-1]
        m = _REMOTE_RE.match(bare)
        if not m:
            continue
        remote_idxs.append(i)
        pair = (m.group("port"), m.group("proto"))
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            pairs.append(pair)
    if not remote_idxs or not pairs:
        return content
    # пары udp6/tcp6 рядом с udp4/tcp4 добавлены нами же (повторная обработка файла): в «родные» не берём
    pairs = [(p, pr) for p, pr in pairs if not (pr and pr.endswith("6") and (p, pr[:-1] + "4") in pairs)]
    new_remotes: list[str] = []
    # порты реле (host:порт) не должны попадать в «родные» пары: после дискового патча файл уже содержит remote реле
    relay_ports = {split_host_port(h)[1] for h in hosts if split_host_port(h)[1]}
    # любая сотня 6x00 - порты реле, даже если этого реле в списке уже нет: сам узел их не слушает
    native_pairs = [pr for pr in pairs if pr[0] not in relay_ports and not _is_relay_port(pr[0])]
    native_pairs = native_pairs or _restore_native_pairs(pairs) or pairs
    for host in hosts:
        host, own_port = split_host_port(host)
        # «host:port» (например relay:6301): порт реле под каждый порт и протокол исходных remote
        relay_pairs = dict.fromkeys((_relay_port_for(own_port, p), pr) for p, pr in native_pairs) if own_port else native_pairs
        # домен РУ-реле имеет A и AAAA, а шаблон узла пишет udp4: следом добавляется та же пара по IPv6
        if own_port and _is_relay_port(own_port) and re.search(r"[A-Za-z]", host):
            relay_pairs = list(relay_pairs) + [(p, pr[:-1] + "6") for p, pr in relay_pairs if pr and pr.endswith("4")]
        if ":" in host:  # IPv6-адрес VPS: только по IPv6
            relay_pairs = [(p, pr[:-1] + "6") for p, pr in relay_pairs if pr and pr.endswith("4")]
        for port, proto in relay_pairs:
            if proto:
                new_remotes.append(f"remote {host} {port} {proto}\n")
            else:
                new_remotes.append(f"remote {host} {port}\n")
    # Drop CRLF handling: emit \n; if original used \r\n, normalize block to \n (acceptable).
    first = remote_idxs[0]
    # Rebuild: take lines before first remote, then new remotes, then lines after last remote
    # with all remotes removed.
    before = []
    after = []
    for i, ln in enumerate(lines):
        if i < first:
            before.append(ln)
        elif i in set(remote_idxs):
            continue
        else:
            after.append(ln)
    # 6 с на адрес: мёртвый вход (например IPv6 релея) не держит переход к следующему remote
    return re.sub(r"(?m)^(\s*server-poll-timeout)[ \t]+\d+", r"\1 6", "".join(before + new_remotes + after))


def ovpn_ipv4_only(content: str, *, filters: bool = True) -> str:
    """Профиль клиента «ipv4»: без remote по IPv6 и без IPv6 внутри туннеля. filters=False - узел сам не выдаёт IPv6, pull-filter не нужен."""
    content = re.sub(r"(?m)^remote[ \t]+\S+[ \t]+\d+[ \t]+(?:udp|tcp)6[ \t]*\r?\n", "", content)
    if not filters or "pull-filter ignore \"route-ipv6\"" in content:
        return content
    add = "pull-filter ignore \"route-ipv6\"\npull-filter ignore \"ifconfig-ipv6\"\n"
    return re.sub(r"(?m)^client[ \t]*\r?\n", lambda m: m.group(0) + add, content, count=1)
