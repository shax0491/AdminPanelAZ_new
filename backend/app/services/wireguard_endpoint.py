from __future__ import annotations

import re

_ENDPOINT_RE = re.compile(
    r"^(?P<prefix>\s*Endpoint\s*=\s*)(?P<value>\S+)(?P<suffix>\s*)$",
    re.IGNORECASE | re.MULTILINE,
)


def apply_wireguard_endpoint_host(content: str, host: str) -> str:
    host = (host or "").strip()
    if not host:
        return content

    def _sub(m: re.Match[str]) -> str:
        value = m.group("value")
        # host:port — take port after last ':' (IPv4/hostname only in our product)
        if ":" in value:
            port = value.rsplit(":", 1)[-1]
            if port.isdigit():
                return f"{m.group('prefix')}{host}:{port}{m.group('suffix')}"
        return f"{m.group('prefix')}{host}{m.group('suffix')}"

    new, n = _ENDPOINT_RE.subn(_sub, content, count=1)
    return new if n else content


# Порты узла, которые РУ-реле пробрасывает как база+индекс (база = порт первой строки адресов, округлённый до сотен):
# OpenVPN udp vpn/az, WireGuard vpn/az, AmneziaWG 2.0 vpn/az, AmneziaWG 1.5. Остальные порты (AWG 3: у каждого узла свой) реле держит 1:1.
RELAY_NATIVE_PORTS = (50080, 50443, 51080, 51443, 53080, 53443, 51821)


def relay_endpoint(first_remote: str, native_port: str | None) -> tuple[str, str | None]:
    """(хост, порт) для Endpoint по первой строке адресов подключения узла.

    «ru2.example:6201» — РУ-реле: порт узла пересчитывается в порт реле (6200 + индекс), чтобы реле знало,
    на какой узел и протокол отправить пакет. «host» без порта или прямой IP — порт узла остаётся как есть.
    """
    from app.services.openvpn_remote_hosts import split_host_port

    host, relay_port = split_host_port(first_remote)
    if relay_port and native_port and native_port.isdigit() and 51900 <= int(native_port) <= 51999:
        native_port = "51821"  # AWG 3: клиентские порты 51900-51999 на узле DNAT'ятся в 51821, реле держит один порт
    if relay_port and native_port in ("52080", "52443"):
        native_port = str(int(native_port) - 1000)  # am.conf: узел сам перенаправляет 52080/52443 на 51080/51443
    if relay_port and native_port and native_port.isdigit() and int(native_port) in RELAY_NATIVE_PORTS:
        return host, str(int(relay_port) // 100 * 100 + RELAY_NATIVE_PORTS.index(int(native_port)))
    return host, native_port


def apply_first_remote_endpoint(content: str, first_remote: str) -> str:
    """Подставляет в Endpoint первую строку адресов подключения (для всех WireGuard/AWG)."""
    if not (first_remote or "").strip():
        return content

    def _sub(m: re.Match[str]) -> str:
        value = m.group("value")
        native = value.rsplit(":", 1)[-1] if value.count(":") == 1 and value.rsplit(":", 1)[-1].isdigit() else None
        host, port = relay_endpoint(first_remote.strip(), native)
        return f"{m.group('prefix')}{host}{':' + port if port else ''}{m.group('suffix')}"

    return _ENDPOINT_RE.sub(_sub, content, count=1)

