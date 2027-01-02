"""DNS через WARP: куда реально уходят запросы kresd к внешним резолверам и сколько DNS-запросов
клиентов перехватывает сервер.

Клиентский DNS отвечает локальный kresd, а его запросы к внешним резолверам - трафик самого
сервера. kresd@1 (российские резолверы) ходит с адреса сервера всегда. Зарубежные при
ANTIZAPRET_WARP_DNS=y up.sh выводит в WARP: адрес источника = адрес WARP-интерфейса, правило
"from <адрес>" ведёт в его таблицу. kresd@3 (заблокированные домены) идёт туда при
ANTIZAPRET_WARP=2-4, kresd@2 (DNS полного VPN) - при VPN_WARP=2-4; полный VPN с IP узла и его DNS
с IP узла - норма, а не утечка. На старых установках без kresd@3 обе роли у kresd@2. По умолчанию
опция выключена, как у апстрима.

Всё читается только из ядра и kresd (ip route get, управляющий сокет kresd, счётчики iptables),
поэтому показывает то, что действует сейчас, а не то, что записано в setup.
"""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from app.services.warp_geo import _read_setup_file

KRESD_CONF = Path("/etc/knot-resolver/kresd.conf")
FALLBACK_LUA = Path("/usr/lib/knot-resolver/kres_modules/fallback.lua")
KRESD_CONTROL = {1: "/run/knot-resolver/control/1", 2: "/run/knot-resolver/control/2", 3: "/run/knot-resolver/control/3"}

# Наборы DNS, которые up.sh выводит в WARP: 2 Cloudflare/Quad9/ControlD/UltraDNS, 4 Google, 5 AdGuard.
# Российские (1 MSK-IX/НСДИ/ТТК, 3 Яндекс, 6-9 Comss/GeoHide/Dagami) остаются на адресе сервера.
FOREIGN_DNS_SETS = {"2", "4", "5"}

_SET_BLOCK_RE = re.compile(r"(dns == \d+(?: or dns == \d+)*) then(.*?)(?=\n\s*(?:elseif|else)\b)", re.S)
_RESOLVER_RE = re.compile(r"'(\d{1,3}(?:\.\d{1,3}){3})(?:@\d+)?'")
_DNS_CHOICE_RE = re.compile(r"^local (dns[12]) = (\d+)", re.M)
_FALLBACK_RE = re.compile(r"action\s*=\s*policy\.FORWARD\(\{(.*?)\}\)", re.S)
_ROUTE_DEV_RE = re.compile(r"\bdev (\S+)")
_OUTGOING_RE = re.compile(r"'(\d{1,3}(?:\.\d{1,3}){3})'")
# Строка iptables-save -c: "[пакеты:байты] -A PREROUTING -s 10.29.0.0/16 -p udp ... --dport 53 ..."
_SAVE_LINE_RE = re.compile(r"^\[(\d+):\d+\]\s+-A\s+PREROUTING\s+(.*)$")
_SAVE_SOURCE_RE = re.compile(r"(?<!!)\s-s\s+(\S+)")
_SAVE_PROTO_RE = re.compile(r"\s-p\s+(\S+)")


def parse_resolver_sets(conf_text: str) -> dict[str, list[str]]:
    """Наборы резолверов из forward() в kresd.conf: {"1": [ip, ...], ...} без повторов и портов."""
    sets: dict[str, list[str]] = {}
    for condition, block in _SET_BLOCK_RE.findall(conf_text):
        for number in re.findall(r"\d+", condition):
            sets[number] = list(dict.fromkeys(_RESOLVER_RE.findall(block)))
    return sets


def parse_dns_choice(conf_text: str) -> dict[str, str]:
    """Какие наборы выбраны: {"dns1": "1", "dns2": "2"} (setup.sh правит эти строки при установке)."""
    return {name: value for name, value in _DNS_CHOICE_RE.findall(conf_text)}


def parse_fallback_resolvers(lua_text: str) -> list[str]:
    match = _FALLBACK_RE.search(lua_text)
    return list(dict.fromkeys(_RESOLVER_RE.findall(match.group(1)))) if match else []


def parse_outgoing(reply: str) -> str | None:
    """Ответ управляющего сокета на net.outgoing_v4(): "> '10.2.0.2'" или "> nil"."""
    match = _OUTGOING_RE.search(reply)
    return match.group(1) if match else None


def read_kresd_outgoing(instance: int, timeout: float = 2.0) -> tuple[bool, str | None]:
    """(удалось ли спросить kresd, адрес источника или None = адрес сервера)."""
    path = KRESD_CONTROL[instance]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            sock.sendall(b"net.outgoing_v4()\n")
            chunks: list[bytes] = []
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    data = sock.recv(4096)
                except socket.timeout:
                    break
                if not data:
                    break
                chunks.append(data)
                if b"'" in data or b"nil" in data:
                    break
    except OSError:
        return False, None
    return True, parse_outgoing(b"".join(chunks).decode("utf-8", errors="replace"))


def route_dev(ip: str, source: str | None = None) -> str | None:
    """Интерфейс, через который ядро отправит пакет к ip (с адреса source, если задан)."""
    cmd = ["ip", "-o", "-4", "route", "get", ip]
    if source:
        cmd += ["from", source]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        return None
    match = _ROUTE_DEV_RE.search(result.stdout) if result.returncode == 0 else None
    return match.group(1) if match else None


def _iptables_save(table: str) -> str:
    try:
        result = subprocess.run(["iptables-save", "-c", "-t", table], capture_output=True, text=True, timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _subnet_label(source: str, client_prefix: str) -> str:
    labels = {
        f"{client_prefix}.29.0.0/16": "AntiZapret VPN",
        f"{client_prefix}.28.0.0/16": "Полный VPN",
        f"{client_prefix}.28.0.0/15": "Все VPN",
        "10.9.0.0/24": "AmneziaWG 3 — AntiZapret",
        "10.9.1.0/24": "AmneziaWG 3 — полный VPN",
    }
    return labels.get(source, source)


def _add_counter(rows: dict[str, dict], rule: str, packets: int, client_prefix: str) -> None:
    source_match = _SAVE_SOURCE_RE.search(" " + rule)
    proto_match = _SAVE_PROTO_RE.search(" " + rule)
    if not source_match or not proto_match or proto_match.group(1) not in ("udp", "tcp"):
        return
    source = source_match.group(1)
    row = rows.setdefault(source, {"subnet": source, "label": _subnet_label(source, client_prefix), "udp": 0, "tcp": 0})
    row[proto_match.group(1)] += packets


def parse_dns_counters(nat_save: str, mangle_save: str, client_prefix: str = "10") -> dict:
    """Счётчики DNS клиентов по подсетям (вывод iptables-save -c).

    intercepted - правила DNAT порта 53 на локальный kresd: в таблице nat считается только первый
    пакет соединения, поэтому это число DNS-потоков, а не запросов. foreign - учётные правила
    az-dns-foreign (без цели) из up.sh: пакеты на порт 53 к чужим DNS, а не к DNS туннеля. Так
    видно устройства и роутеры, которые резолвят мимо DNS AntiZapret (их запросы всё равно
    перехватываются, если попали в туннель). Если таких правил на узле нет (скрипты старее),
    foreign = None.
    """
    intercepted: dict[str, dict] = {}
    for line in nat_save.splitlines():
        match = _SAVE_LINE_RE.match(line.strip())
        if not match:
            continue
        rule = match.group(2)
        if "--dport 53" not in rule or "-j DNAT" not in rule or "--to-destination 127." not in rule:
            continue
        _add_counter(intercepted, rule, int(match.group(1)), client_prefix)

    foreign: dict[str, dict] | None = None
    for line in mangle_save.splitlines():
        match = _SAVE_LINE_RE.match(line.strip())
        if not match or "az-dns-foreign" not in match.group(2):
            continue
        foreign = foreign if foreign is not None else {}
        _add_counter(foreign, match.group(2), int(match.group(1)), client_prefix)

    return {
        "intercepted": list(intercepted.values()),
        "foreign": list(foreign.values()) if foreign is not None else None,
    }


_WARP_MODES = ("2", "3", "4")


def warp_instances(raw: dict[str, str], conf_text: str) -> list[int]:
    """Какие kresd обязаны ходить через WARP при этом setup и этой версии kresd.conf."""
    az = raw.get("ANTIZAPRET_WARP", "1") in _WARP_MODES
    vpn = raw.get("VPN_WARP", "1") in _WARP_MODES
    if "'^3'" not in conf_text:
        return [2] if az or vpn else []
    return [instance for instance, wanted in ((2, vpn), (3, az)) if wanted]


def evaluate_status(
    *, enabled: bool, dns2: str, checks: dict[int, tuple[str | None, list[str | None]]]
) -> tuple[str, str]:
    """(код, пояснение). Коды: off / no_warp / russian_set / ok / leak.

    checks: {номер kresd, который обязан идти через WARP: (адрес источника, интерфейсы до резолверов)}.
    """
    if not enabled:
        return "off", "Выключено (как у апстрима): kresd ходит к резолверам с IP сервера. Включить — ANTIZAPRET_WARP_DNS=y"
    if not checks:
        return "no_warp", "Включено, но WARP не используется (режимы WARP = 1): выводить DNS некуда"
    names = ", ".join(f"kresd@{instance}" for instance in checks)
    if dns2 not in FOREIGN_DNS_SETS:
        return "russian_set", f"Набор DNS {names} = {dns2 or '?'} (российский): через WARP не выводится, иначе резолверы не отвечают"
    for instance, (outgoing, all_devs) in checks.items():
        devs = [dev for dev in all_devs if dev]
        if not outgoing:
            return "leak", f"Утечка: kresd@{instance} отправляет запросы с IP сервера (адрес WARP не задан — WARP не поднят или up.sh не применён)"
        if not devs or not all(dev.startswith("warp-") for dev in devs):
            return "leak", f"Утечка: часть запросов kresd@{instance} уходит мимо WARP"
    sources = ", ".join(dict.fromkeys(str(outgoing) for outgoing, _devs in checks.values()))
    return "ok", f"Зарубежный DNS ({names}) идёт через WARP с адреса {sources}"


def dns_diagnostics(antizapret_path: Path) -> dict:
    raw = _read_setup_file(antizapret_path)
    enabled = raw.get("ANTIZAPRET_WARP_DNS", "").strip().lower() == "y"
    client_prefix = "172" if raw.get("ALTERNATIVE_CLIENT_IP", "n") == "y" else "10"

    conf_text = KRESD_CONF.read_text(encoding="utf-8", errors="replace") if KRESD_CONF.is_file() else ""
    fallback_text = FALLBACK_LUA.read_text(encoding="utf-8", errors="replace") if FALLBACK_LUA.is_file() else ""
    sets = parse_resolver_sets(conf_text)
    choice = parse_dns_choice(conf_text)
    fallback = parse_fallback_resolvers(fallback_text)

    expected = warp_instances(raw, conf_text)
    instances = (1, 2, 3) if "'^3'" in conf_text else (1, 2)
    kresd = {instance: read_kresd_outgoing(instance) for instance in instances}

    resolvers: list[dict] = []
    devs: dict[int, list[str | None]] = {instance: [] for instance in instances}
    for instance, (_reachable, outgoing) in kresd.items():
        set_key = "dns1" if instance == 1 else "dns2"
        set_number = choice.get(set_key, "")
        for role, ips in (("основной", sets.get(set_number, [])), ("fallback", fallback)):
            for ip in ips:
                dev = route_dev(ip, outgoing)
                if role == "основной":
                    devs[instance].append(dev)
                resolvers.append({
                    "instance": f"kresd@{instance}",
                    "set": set_number,
                    "role": role,
                    "ip": ip,
                    "interface": dev,
                    "via_warp": bool(dev and dev.startswith("warp-")),
                })

    status_code, status_text = evaluate_status(
        enabled=enabled, dns2=choice.get("dns2", ""),
        checks={instance: (kresd[instance][1], devs[instance]) for instance in expected},
    )
    counters = parse_dns_counters(_iptables_save("nat"), _iptables_save("mangle"), client_prefix)
    return {
        "status": status_code,
        "status_text": status_text,
        "enabled": enabled,
        "warp_active": bool(expected),
        "dns1": choice.get("dns1", ""),
        "dns2": choice.get("dns2", ""),
        "kresd": {
            f"kresd@{instance}": {"reachable": reachable, "outgoing": outgoing}
            for instance, (reachable, outgoing) in kresd.items()
        },
        "resolvers": resolvers,
        "counters": counters,
        "top_clients": dns_top_clients(client_prefix),
        "checked_at": int(time.time()),
    }


# --- кто сейчас шлёт DNS ------------------------------------------------------------------------

PEER_CONFIGS = (
    (Path("/etc/wireguard/antizapret.conf"), "WireGuard"),
    (Path("/etc/wireguard/vpn.conf"), "WireGuard"),
    (Path("/etc/amneziawg/antizapret2.conf"), "AmneziaWG 2"),
    (Path("/etc/amneziawg/vpn2.conf"), "AmneziaWG 2"),
)
OPENVPN_SOCKETS = Path("/run/openvpn-server")
_CONNTRACK_RE = re.compile(r"^(udp|tcp)\s.*?\bsrc=(\S+) dst=(\S+) sport=\d+ dport=53\b")


def parse_peer_names(conf_text: str) -> dict[str, str]:
    """{ip: имя клиента} из блоков "# Client = имя" ... AllowedIPs = ip/32 конфига WireGuard/AmneziaWG."""
    names: dict[str, str] = {}
    current: str | None = None
    for raw in conf_text.splitlines():
        line = raw.strip()
        if line.startswith("# Client ="):
            current = line.split("=", 1)[1].strip()
        elif line.startswith("AllowedIPs") and current:
            for item in line.split("=", 1)[1].split(","):
                ip = item.strip().split("/")[0]
                if ip:
                    names[ip] = current
            current = None
    return names


def _openvpn_names(timeout: float = 2.0) -> dict[str, str]:
    """{виртуальный ip: имя} из CLIENT_LIST сокетов управления OpenVPN."""
    names: dict[str, str] = {}
    if not OPENVPN_SOCKETS.is_dir():
        return names
    for sock_path in OPENVPN_SOCKETS.glob("*.sock"):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect(str(sock_path))
                sock.sendall(b"status 2\n")
                data = b""
                deadline = time.monotonic() + timeout
                while b"\nEND" not in data and time.monotonic() < deadline:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    data += chunk
        except OSError:
            continue
        for line in data.decode("utf-8", errors="replace").splitlines():
            parts = line.split(",")
            if parts[0] == "CLIENT_LIST" and len(parts) > 3 and parts[3]:
                names[parts[3]] = parts[1]
    return names


def _awg3_names() -> dict[str, str]:
    try:
        from app.services.awg3_clients import Awg3Store

        return {str(c.get("ip")): name for name, c in Awg3Store().load_clients().items() if c.get("ip")}
    except Exception:  # AWG 3 не установлен или файл клиентов повреждён
        return {}


def client_names() -> dict[str, tuple[str, str]]:
    """{ip туннеля: (имя, протокол)}."""
    result: dict[str, tuple[str, str]] = {}
    for path, proto in PEER_CONFIGS:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for ip, name in parse_peer_names(text).items():
            result[ip] = (name, proto)
    for ip, name in _openvpn_names().items():
        result[ip] = (name, "OpenVPN")
    for ip, name in _awg3_names().items():
        result[ip] = (name, "AmneziaWG 3")
    return result


def parse_conntrack_dns(text: str, client_prefix: str = "10") -> dict[str, dict]:
    """{ip клиента: {total, foreign}} из `conntrack -L` для DNS-потоков клиентов туннелей.

    dst первого направления - DNS, который спросил клиент (до DNAT на kresd). Свой DNS туннеля
    оканчивается на .1 (10.29.8.1, 10.9.0.1 ...), остальное - чужой DNS.
    """
    tunnel_prefixes = (f"{client_prefix}.28.", f"{client_prefix}.29.", "10.9.")
    rows: dict[str, dict] = {}
    for line in text.splitlines():
        match = _CONNTRACK_RE.match(line.strip())
        if not match:
            continue
        src, dst = match.group(2), match.group(3)
        if not src.startswith(tunnel_prefixes):
            continue
        row = rows.setdefault(src, {"total": 0, "foreign": 0})
        row["total"] += 1
        if not (dst.startswith(tunnel_prefixes) and dst.endswith(".1")):
            row["foreign"] += 1
    return rows


def dns_top_clients(client_prefix: str = "10", limit: int = 15) -> dict:
    """Снимок: кто из клиентов сейчас шлёт DNS (по открытым DNS-потокам conntrack)."""
    if not shutil.which("conntrack"):
        return {"available": False, "reason": "на узле нет conntrack (apt install conntrack)", "clients": []}
    text = ""
    for proto in ("udp", "tcp"):
        try:
            res = subprocess.run(["conntrack", "-L", "-p", proto, "--dport", "53"], capture_output=True, text=True, timeout=10)
            text += res.stdout
        except (subprocess.TimeoutExpired, OSError):
            continue
    flows = parse_conntrack_dns(text, client_prefix)
    names = client_names() if flows else {}
    clients = [
        {
            "ip": ip,
            "name": names.get(ip, ("", ""))[0] or None,
            "protocol": names.get(ip, ("", ""))[1] or None,
            "flows": row["total"],
            "foreign": row["foreign"],
        }
        for ip, row in flows.items()
    ]
    clients.sort(key=lambda c: (-c["flows"], c["ip"]))
    return {"available": True, "reason": None, "clients": clients[:limit]}
