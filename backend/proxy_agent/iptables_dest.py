"""Pure helpers to detect/rewrite AntiZapret proxy.sh DESTINATION in iptables nat rules.

Heuristic for «installed»:
- DNAT in PREROUTING whose --dport is in AZ_PROXY_DPORTS, or
- POSTROUTING SNAT with ``-d <ip>`` (proxy.sh always SNAT to DESTINATION).

Never invokes proxy.sh — callers apply changes via ``iptables`` subprocess only.
"""

from __future__ import annotations

import ipaddress
import re
import shlex
from typing import Iterable

# Listen dports from GubernievS/AntiZapret-VPN proxy.sh (TCP and/or UDP).
AZ_PROXY_DPORTS: frozenset[int] = frozenset(
    {
        80,
        443,
        504,
        508,
        540,
        580,
        50080,
        50443,
        51080,
        51443,
        52080,
        52443,
    }
)



_DNAT_TO_RE = re.compile(
    r"-j\s+DNAT\s+--to-destination\s+(\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?",
    re.IGNORECASE,
)


def _parse_ipv4(value: str) -> str:
    addr = ipaddress.ip_address(value.strip())
    if addr.version != 4:
        raise ValueError("Ожидается IPv4")
    if addr.is_unspecified or addr.is_multicast or addr.is_loopback:
        raise ValueError("Недопустимый IPv4 для DESTINATION")
    return str(addr)


def _is_ipv4_literal(value: str) -> bool:
    try:
        return ipaddress.ip_address(value.strip()).version == 4
    except ValueError:
        return False


def validate_destination_ip(value: str) -> str:
    """Validate and normalize DESTINATION IPv4; raise ValueError if bad."""
    return _parse_ipv4(value)


def _iter_rule_lines(rules_text: str) -> Iterable[str]:
    for raw in rules_text.splitlines():
        line = raw.strip()
        if line.startswith("-A "):
            yield line


def filter_rules_for_destination(rules_text: str, ip: str) -> str:
    """Оставить в выводе iptables-save только правила, где встречается ``ip`` (и служебные строки).

    Нужно, когда на одном хосте работает несколько агентов, и каждый отвечает за свой узел.
    """
    pat = re.compile(rf"(?<![\d.]){re.escape(_parse_ipv4(ip))}(?!\d)")
    kept = [ln for ln in rules_text.splitlines() if ln[:1] in "*:#" or ln.startswith("COMMIT") or pat.search(ln)]
    return "\n".join(kept) + "\n"


def _tokenize_rule(line: str) -> list[str] | None:
    try:
        tokens = shlex.split(line, posix=True)
    except ValueError:
        return None
    if len(tokens) < 2 or tokens[0] != "-A":
        return None
    return tokens


def _find_option_index(tokens: list[str], names: tuple[str, ...]) -> int | None:
    index = 2
    while index < len(tokens) - 1:
        token = tokens[index]
        if token == "--comment":
            index += 2
            continue
        if token in names:
            return index
        index += 1
    return None


def _jump_target(tokens: list[str]) -> str | None:
    index = _find_option_index(tokens, ("-j", "--jump"))
    return tokens[index + 1] if index is not None else None


def _split_to_destination(value: str) -> tuple[str, str]:
    host, sep, port = value.partition(":")
    if sep and re.fullmatch(r"\d+(?:-\d+)?", port):
        return host, ":" + port
    return value, ""


def _split_destination_cidr(value: str) -> tuple[str, str]:
    host, sep, prefix = value.partition("/")
    if sep and prefix.isdigit():
        return host, "/" + prefix
    return value, ""


def _is_az_dport(value: str) -> bool:
    return value.isdigit() and int(value) in AZ_PROXY_DPORTS


def _proxy_dnat_dest_index(tokens: list[str]) -> int | None:
    if len(tokens) < 4 or tokens[1] != "PREROUTING":
        return None
    if _jump_target(tokens) != "DNAT":
        return None
    dport_index = _find_option_index(tokens, ("--dport", "--dports"))
    if dport_index is None or not _is_az_dport(tokens[dport_index + 1]):
        return None
    dest_index = _find_option_index(tokens, ("--to-destination",))
    if dest_index is None:
        return None
    host, _suffix = _split_to_destination(tokens[dest_index + 1])
    if not _is_ipv4_literal(host):
        return None
    return dest_index


def _proxy_snat_dest_index(tokens: list[str]) -> int | None:
    if len(tokens) < 4 or tokens[1] != "POSTROUTING":
        return None
    if _jump_target(tokens) != "SNAT":
        return None
    dest_index = _find_option_index(tokens, ("-d", "--destination"))
    if dest_index is None:
        return None
    host, _suffix = _split_destination_cidr(tokens[dest_index + 1])
    if not _is_ipv4_literal(host):
        return None
    return dest_index


def detect_proxy_destination(rules_text: str) -> str | None:
    """Return DESTINATION IPv4 from AZ DNAT rules, else from SNAT -d, else None."""
    dnat_ips: list[str] = []
    snat_ips: list[str] = []
    for line in _iter_rule_lines(rules_text):
        tokens = _tokenize_rule(line)
        if tokens is None:
            continue
        dnat_index = _proxy_dnat_dest_index(tokens)
        if dnat_index is not None:
            host, _suffix = _split_to_destination(tokens[dnat_index + 1])
            dnat_ips.append(host)
            continue
        snat_index = _proxy_snat_dest_index(tokens)
        if snat_index is not None:
            host, _suffix = _split_destination_cidr(tokens[snat_index + 1])
            snat_ips.append(host)
    if dnat_ips:
        return dnat_ips[0]
    if snat_ips:
        return snat_ips[0]
    return None


def is_proxy_installed(rules_text: str) -> bool:
    """True if AZ-port PREROUTING DNAT or POSTROUTING SNAT rules are present."""
    for line in _iter_rule_lines(rules_text):
        tokens = _tokenize_rule(line)
        if tokens is None:
            continue
        if _proxy_dnat_dest_index(tokens) is not None:
            return True
        if _proxy_snat_dest_index(tokens) is not None:
            return True
    return False


def _quote_token(token: str) -> str:
    if token and not any(ch.isspace() or ch in '"\\' for ch in token):
        return token
    escaped = token.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_rule_tokens(tokens: list[str]) -> str:
    return " ".join(_quote_token(token) for token in tokens)


def _rewritten_tokens(tokens: list[str], old: str, new: str) -> list[str] | None:
    dnat_index = _proxy_dnat_dest_index(tokens)
    if dnat_index is not None:
        host, suffix = _split_to_destination(tokens[dnat_index + 1])
        if host != old:
            return None
        updated = list(tokens)
        updated[dnat_index + 1] = new + suffix
        return updated
    snat_index = _proxy_snat_dest_index(tokens)
    if snat_index is not None:
        host, suffix = _split_destination_cidr(tokens[snat_index + 1])
        if host != old:
            return None
        updated = list(tokens)
        updated[snat_index + 1] = new + suffix
        return updated
    return None


class IptablesStep(list):
    """One plan argv with the exact command that restores the previous rule state."""

    def __init__(self, argv: Iterable[str], *, rollback_argv: Iterable[str] | None = None):
        super().__init__(argv)
        self.rollback_argv = list(rollback_argv) if rollback_argv is not None else None


def plan_destination_rewrite(rules_text: str, old_ip: str, new_ip: str) -> list[list[str]]:
    """Build position-preserving ``iptables -R`` steps for proxy DESTINATION rules.

    Agent runtime executes these via subprocess; unit tests assert shape only.
    """
    old = _parse_ipv4(old_ip)
    new = _parse_ipv4(new_ip)
    if old == new:
        raise ValueError("Новый DESTINATION совпадает с текущим")

    plan: list[list[str]] = []
    chain_numbers: dict[str, int] = {}
    for line in _iter_rule_lines(rules_text):
        tokens = _tokenize_rule(line)
        if tokens is None:
            continue
        chain = tokens[1]
        rule_number = chain_numbers.get(chain, 0) + 1
        chain_numbers[chain] = rule_number
        updated = _rewritten_tokens(tokens, old, new)
        if updated is None:
            continue
        prefix = ["iptables", "-w", "-t", "nat", "-R", chain, str(rule_number)]
        plan.append(
            IptablesStep(
                [*prefix, *updated[2:]],
                rollback_argv=[*prefix, *tokens[2:]],
            )
        )
    return plan


def invert_iptables_argv(argv: list[str]) -> list[str]:
    """Flip ``-D`` ↔ ``-A`` for rollback of a successful step."""
    out = list(argv)
    for i, tok in enumerate(out):
        if tok == "-D":
            out[i] = "-A"
            return out
        if tok == "-A":
            out[i] = "-D"
            return out
    raise ValueError(f"Нет -A/-D в команде: {argv}")



# --- Failover-front rules (AmneziaWG 2.0 pool switching) ---
#
# Полностью отдельный от proxy.sh механизм: правила помечаются уникальным
# iptables-комментарием "az-failover:<label>" и находятся/удаляются только по
# этому тегу — никогда не пересекается с DNAT/SNAT правилами proxy.sh (у тех
# нет такого комментария вообще), поэтому один и тот же фронт-узел может
# одновременно обслуживать и личный RU-прокси (proxy.sh), и произвольное
# число пулов автопереключения, без риска что один код случайно тронет
# правила другого.
#
# DNAT (PREROUTING) меняет получателя UDP-пакетов с клиента; MASQUERADE
# (POSTROUTING) — чтобы обратные пакеты от бэкенда всегда шли через этот же
# фронт (бэкенд не обязан ничего знать о клиенте), а не напрямую клиенту.

_FAILOVER_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def validate_failover_label(label: str) -> str:
    normalized = (label or "").strip().lower()
    if not _FAILOVER_LABEL_RE.match(normalized):
        raise ValueError(
            "Недопустимая метка фронта: только a-z, 0-9, '-', '_', до 64 символов"
        )
    return normalized


def validate_failover_port(port: int) -> int:
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError("Недопустимый порт фронта (1-65535)")
    return port


def _failover_comment(label: str) -> str:
    return f"az-failover:{label}"


def detect_failover_destination(rules_text: str, label: str) -> str | None:
    """Return current DESTINATION IPv4 for this label's DNAT rule, else None."""
    comment = _failover_comment(label)
    quoted = f'"{comment}"'
    for line in _iter_rule_lines(rules_text):
        if "PREROUTING" not in line or "DNAT" not in line.upper():
            continue
        if quoted not in line and comment not in line:
            continue
        m = _DNAT_TO_RE.search(line)
        if m:
            return m.group(1)
    return None


def failover_status_from_rules(rules_text: str, label: str, port: int) -> dict:
    ip = detect_failover_destination(rules_text, label)
    return {"label": label, "port": port, "destination_ip": ip, "installed": ip is not None}


def _failover_dnat_argv(action: str, label: str, port: int, ip: str, backend_port: int) -> list[str]:
    return [
        "iptables", "-w", "-t", "nat", action, "PREROUTING",
        "-p", "udp", "--dport", str(port),
        "-m", "comment", "--comment", _failover_comment(label),
        "-j", "DNAT", "--to-destination", f"{ip}:{backend_port}",
    ]


def _failover_masq_argv(action: str, label: str, ip: str, backend_port: int) -> list[str]:
    # Matches the packet AFTER DNAT rewrote its destination port, so this must
    # use backend_port, not the client-facing front port.
    return [
        "iptables", "-w", "-t", "nat", action, "POSTROUTING",
        "-p", "udp", "-d", ip, "--dport", str(backend_port),
        "-m", "comment", "--comment", _failover_comment(label),
        "-j", "MASQUERADE",
    ]


def plan_failover_switch(
    rules_text: str, label: str, port: int, new_ip: str, backend_port: int | None = None
) -> list[list[str]]:
    """Argv plan to point label's DNAT+MASQUERADE at new_ip.

    No existing rule for this label → just INSERT (-A) a fresh pair. A rule
    already exists → -D the old pair first, then -A the new one, so exactly
    one destination is ever live for a given label at a time.

    ``backend_port`` is the real port the pool's members listen on - defaults
    to ``port`` (the common case: front is a dedicated node, not shared with
    another pool that needs a different client-facing port on the same host).
    """
    label = validate_failover_label(label)
    port = validate_failover_port(port)
    backend_port = validate_failover_port(backend_port) if backend_port else port
    new = _parse_ipv4(new_ip)
    old_ip = detect_failover_destination(rules_text, label)
    if old_ip == new:
        return []

    plan: list[list[str]] = []
    if old_ip:
        plan.append(_failover_dnat_argv("-D", label, port, old_ip, backend_port))
        plan.append(_failover_masq_argv("-D", label, old_ip, backend_port))
    plan.append(_failover_dnat_argv("-A", label, port, new, backend_port))
    plan.append(_failover_masq_argv("-A", label, new, backend_port))
    return plan


def plan_failover_teardown(
    rules_text: str, label: str, port: int, backend_port: int | None = None
) -> list[list[str]]:
    """Argv plan to remove label's rules entirely (pool deleted / front detached)."""
    label = validate_failover_label(label)
    port = validate_failover_port(port)
    backend_port = validate_failover_port(backend_port) if backend_port else port
    old_ip = detect_failover_destination(rules_text, label)
    if not old_ip:
        return []
    return [
        _failover_dnat_argv("-D", label, port, old_ip, backend_port),
        _failover_masq_argv("-D", label, old_ip, backend_port),
    ]


class IptablesApplyError(RuntimeError):
    """Raised when a plan step fails (after best-effort rollback of prior steps)."""

    def __init__(self, message: str, *, rollback_errors: list[str] | None = None):
        super().__init__(message)
        self.rollback_errors = rollback_errors or []


def apply_iptables_plan(
    plan: list[list[str]],
    *,
    runner=None,
    timeout: float = 30,
) -> None:
    """Execute a plan; on mid-plan failure, best-effort rollback of applied steps.

    Steps carrying ``rollback_argv`` (``-R`` replacements) restore their original rule at the
    same position; plain ``-D``/``-A`` steps roll back via ``invert_iptables_argv`` in reverse.
    ``runner`` defaults to ``subprocess.run`` (injectable for tests).
    """
    import subprocess as _subprocess

    run = runner or _subprocess.run
    applied: list[list[str]] = []

    for argv in plan:
        try:
            proc = run(argv, check=False, capture_output=True, text=True, timeout=timeout)
        except (FileNotFoundError, _subprocess.TimeoutExpired) as exc:
            _rollback_applied(applied, run=run, timeout=timeout)
            raise IptablesApplyError(f"iptables недоступен: {exc}") from exc

        rc = getattr(proc, "returncode", 0)
        if rc != 0:
            err = (getattr(proc, "stderr", None) or getattr(proc, "stdout", None) or "").strip()
            err = err or f"exit {rc}"
            rollback_errors = _rollback_applied(applied, run=run, timeout=timeout)
            raise IptablesApplyError(
                f"Не удалось применить iptables ({' '.join(argv)}): {err}",
                rollback_errors=rollback_errors,
            )
        applied.append(argv)


def _rollback_applied(
    applied: list[list[str]],
    *,
    run,
    timeout: float,
) -> list[str]:
    """Best-effort reverse of successful steps. Returns non-fatal rollback error strings."""
    import subprocess as _subprocess

    errors: list[str] = []
    for argv in reversed(applied):
        rollback_argv = getattr(argv, "rollback_argv", None)
        if rollback_argv is not None:
            inv = list(rollback_argv)
        else:
            try:
                inv = invert_iptables_argv(argv)
            except ValueError as exc:
                errors.append(str(exc))
                continue
        try:
            proc = run(inv, check=False, capture_output=True, text=True, timeout=timeout)
        except (FileNotFoundError, _subprocess.TimeoutExpired) as exc:
            errors.append(f"{' '.join(inv)}: {exc}")
            continue
        if getattr(proc, "returncode", 0) != 0:
            err = (getattr(proc, "stderr", None) or getattr(proc, "stdout", None) or "").strip()
            errors.append(f"{' '.join(inv)}: {err or proc.returncode}")
    return errors


# --- AmneziaWG 3.0 failover front: client UDP port range 51900-51999 ---
#
# Клиенты AWG 3.0 получают случайный порт из диапазона (см. awg3_clients.py), а узел
# переводит весь диапазон на ListenPort 51821 своим REDIRECT (awg3-rules.sh). Фронт
# пула поэтому пробрасывает ВЕСЬ диапазон на выбранного члена с сохранением порта:
# DNAT --to-destination ip:51900-51999 (одинаковые по длине диапазоны ложатся 1:1).
# Метка правил отдельная: "az-failover-awg3:<label>", её не находит ни один awg2-правило.

AWG3_PORT_FIRST = 51900
AWG3_PORT_LAST = 51999
AWG3_PORT_SPAN = f"{AWG3_PORT_FIRST}:{AWG3_PORT_LAST}"
_AWG3_DNAT_TO_RE = re.compile(r"--to-destination\s+(\d{1,3}(?:\.\d{1,3}){3}):" + str(AWG3_PORT_FIRST) + r"-" + str(AWG3_PORT_LAST))


def _awg3_comment(label: str) -> str:
    return f"az-failover-awg3:{label}"


def detect_awg3_destination(rules_text: str, label: str) -> str | None:
    """Current destination IPv4 of this label's AWG 3.0 range DNAT, else None."""
    comment = _awg3_comment(label)
    quoted = f'"{comment}"'
    for line in _iter_rule_lines(rules_text):
        if "PREROUTING" not in line or "DNAT" not in line.upper():
            continue
        if quoted not in line and comment not in line:
            continue
        m = _AWG3_DNAT_TO_RE.search(line)
        if m:
            return m.group(1)
    return None


def awg3_status_from_rules(rules_text: str, label: str) -> dict:
    ip = detect_awg3_destination(rules_text, label)
    return {"label": label, "port_range": [AWG3_PORT_FIRST, AWG3_PORT_LAST], "destination_ip": ip, "installed": ip is not None}


def _awg3_dnat_argv(action: str, label: str, ip: str) -> list[str]:
    return [
        "iptables", "-w", "-t", "nat", action, "PREROUTING",
        "-p", "udp", "--dport", AWG3_PORT_SPAN,
        "-m", "comment", "--comment", _awg3_comment(label),
        "-j", "DNAT", "--to-destination", f"{ip}:{AWG3_PORT_FIRST}-{AWG3_PORT_LAST}",
    ]


def _awg3_masq_argv(action: str, label: str, ip: str) -> list[str]:
    # After DNAT the packet's destination port is still in the range, so match the span.
    return [
        "iptables", "-w", "-t", "nat", action, "POSTROUTING",
        "-p", "udp", "-d", ip, "--dport", AWG3_PORT_SPAN,
        "-m", "comment", "--comment", _awg3_comment(label),
        "-j", "MASQUERADE",
    ]


def plan_awg3_switch(rules_text: str, label: str, new_ip: str) -> list[list[str]]:
    """Argv plan to point this label's AWG 3.0 range DNAT+MASQUERADE at new_ip (no-op if already there)."""
    label = validate_failover_label(label)
    new = _parse_ipv4(new_ip)
    old_ip = detect_awg3_destination(rules_text, label)
    if old_ip == new:
        return []
    plan: list[list[str]] = []
    if old_ip:
        plan.append(_awg3_dnat_argv("-D", label, old_ip))
        plan.append(_awg3_masq_argv("-D", label, old_ip))
    plan.append(_awg3_dnat_argv("-A", label, new))
    plan.append(_awg3_masq_argv("-A", label, new))
    return plan


def plan_awg3_teardown(rules_text: str, label: str) -> list[list[str]]:
    label = validate_failover_label(label)
    old_ip = detect_awg3_destination(rules_text, label)
    if not old_ip:
        return []
    return [_awg3_dnat_argv("-D", label, old_ip), _awg3_masq_argv("-D", label, old_ip)]
