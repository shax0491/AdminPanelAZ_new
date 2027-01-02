"""Lightweight AntiZapret proxy agent — runs on RU proxy hosts (port 9101).

Never installs or runs proxy.sh. DESTINATION edits use iptables and native nftables tables.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from app.services.dual_stack_runtime import DualStackRuntime, NetworkOperationError
from app.services.reverse_tunnel import ReverseTunnelRuntime, ReverseWatchdog
from proxy_agent import PROXY_AGENT_VERSION, nft_dest

dual_stack_runtime = DualStackRuntime()
reverse_tunnel_runtime = ReverseTunnelRuntime()
reverse_watchdog = ReverseWatchdog()
logger = logging.getLogger(__name__)
from proxy_agent.conntrack_maps import parse_conntrack_mappings
from proxy_agent.iptables_dest import (
    AWG3_PORT_FIRST,
    AWG3_PORT_LAST,
    AWG3_PORT_SPAN,
    IptablesApplyError,
    apply_iptables_plan,
    detect_proxy_destination,
    filter_rules_for_destination,
    failover_status_from_rules,
    is_proxy_installed,
    plan_destination_rewrite,
    awg3_status_from_rules,
    plan_awg3_switch,
    plan_awg3_teardown,
    plan_failover_switch,
    plan_failover_teardown,
    validate_destination_ip,
    validate_failover_label,
    validate_failover_port,
)

PROXY_AGENT_API_KEY = os.environ.get("PROXY_AGENT_API_KEY", "change-me-proxy-agent-key")
PROXY_AGENT_PORT = int(os.environ.get("PROXY_AGENT_PORT", "9101"))
PROXY_AGENT_MODE = os.environ.get("PROXY_AGENT_MODE", "prod").strip().lower()
PROXY_AGENT_ALLOWED_IPS = [
    ip.strip() for ip in os.environ.get("PROXY_AGENT_ALLOWED_IPS", "").split(",") if ip.strip()
]
PROXY_AGENT_MTLS_ENABLED = os.environ.get("PROXY_AGENT_MTLS_ENABLED", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}
PROXY_AGENT_MTLS_SERVER_CERT = os.environ.get(
    "PROXY_AGENT_MTLS_SERVER_CERT", "/etc/adminpanelaz/mtls/agent.crt"
)
PROXY_AGENT_MTLS_SERVER_KEY = os.environ.get(
    "PROXY_AGENT_MTLS_SERVER_KEY", "/etc/adminpanelaz/mtls/agent.key"
)
PROXY_AGENT_MTLS_CA_CERT = os.environ.get(
    "PROXY_AGENT_MTLS_CA_CERT", "/etc/adminpanelaz/mtls/ca.crt"
)
_DEFAULT_PROXY_KEY = "change-me-proxy-agent-key"


def _validate_api_key_or_exit() -> None:
    if PROXY_AGENT_MODE != "prod":
        return
    if not PROXY_AGENT_API_KEY or PROXY_AGENT_API_KEY == _DEFAULT_PROXY_KEY or len(PROXY_AGENT_API_KEY) < 24:
        raise SystemExit(
            "В production задайте PROXY_AGENT_API_KEY (минимум 24 случайных символа). "
            "Пример: openssl rand -hex 32"
        )


_validate_api_key_or_exit()

async def _reverse_watchdog_loop():
    while True:
        for link_id in list(reverse_watchdog.links):
            try:
                if reverse_watchdog.links[link_id].get("enabled") or reverse_watchdog.links[link_id].get("forced"):
                    status = await asyncio.to_thread(reverse_watchdog.check, int(link_id))
                    if status.get("degraded"):
                        logger.warning("Reverse watchdog link %s: принудительный endpoint недоступен", link_id)
            except Exception as exc:
                reverse_watchdog.links[link_id]["last_error"] = str(exc)
                logger.warning("Reverse watchdog link %s: %s", link_id, exc)
        await asyncio.sleep(15)


def _agent_sensitive_paths() -> list[Path]:
    from app.services.node_update import resolve_repo_root

    paths = [Path("/etc/adminpanelaz/proxy_agent.env"), Path(PROXY_AGENT_MTLS_SERVER_KEY)]
    root = resolve_repo_root()
    if root is not None:
        paths.insert(0, root / "backend" / "proxy_agent.env")
    return paths


@asynccontextmanager
async def _proxy_agent_lifespan(_: FastAPI):
    app.state.listen_tls = _resolve_listen_tls()
    try:
        from app.services.security_bootstrap import restrict_sensitive_file_permissions

        restrict_sensitive_file_permissions(_agent_sensitive_paths())
    except Exception:  # noqa: BLE001 - permission tightening must not prevent the agent from starting
        pass
    try:
        from app.services.node_update import resolve_repo_root
        from app.services.systemd_refresh import migrate_stale_systemd_units_on_startup

        migrate_stale_systemd_units_on_startup(resolve_repo_root(), panel=False, node=False, proxy=True)
    except Exception:  # noqa: BLE001 - optional unit refresh must not block proxy startup
        pass
    watchdog_task = asyncio.create_task(_reverse_watchdog_loop())
    try:
        yield
    finally:
        watchdog_task.cancel()
        try:
            await watchdog_task
        except asyncio.CancelledError:
            pass


_DESTINATION_LOCK = threading.Lock()

app = FastAPI(
    title="AntiZapret Proxy Agent",
    version=PROXY_AGENT_VERSION,
    lifespan=_proxy_agent_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


class ProxyAgentIpAllowlistMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not PROXY_AGENT_ALLOWED_IPS:
            return await call_next(request)
        client_ip = request.client.host if request.client else ""
        if client_ip.startswith("::ffff:"):
            client_ip = client_ip[7:]
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            # BaseHTTPMiddleware turns a raised HTTPException into 500.
            return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Доступ запрещён"})
        for entry in PROXY_AGENT_ALLOWED_IPS:
            try:
                if "/" in entry:
                    if addr in ipaddress.ip_network(entry, strict=False):
                        return await call_next(request)
                elif addr == ipaddress.ip_address(entry):
                    return await call_next(request)
            except ValueError:
                continue
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Доступ запрещён с вашего IP"})


app.add_middleware(ProxyAgentIpAllowlistMiddleware)


def verify_api_key(x_node_key: str = Header(..., alias="X-Node-Key")) -> None:
    """Auth header name matches node_agent; value checked against PROXY_AGENT_API_KEY."""
    if not x_node_key or not secrets.compare_digest(
        x_node_key.encode("utf-8"), PROXY_AGENT_API_KEY.encode("utf-8")
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный API-ключ узла")


def _dual_stack_call(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except NetworkOperationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@app.get("/dual-stack/capabilities")
def dual_stack_capabilities(_: None = Depends(verify_api_key)):
    return _dual_stack_call(dual_stack_runtime.audit)


@app.get("/dual-stack/probe")
def dual_stack_probe(
    family: int,
    target: str,
    _: None = Depends(verify_api_key),
):
    result = _dual_stack_call(dual_stack_runtime.probe, family, target)
    if not result.get("reachable"):
        latency = _tcp_latency_ms(target)
        if latency is not None:
            return {"reachable": True, "target": target, "latency_ms": latency, "error": None}
    return result


def _tcp_latency_ms(target: str) -> float | None:
    """Узлы AntiZapret не отвечают на ping (защита от сканирования): время соединения с их OpenVPN TCP."""
    samples = []
    for port in (50080, 50443):
        started = time.monotonic()
        try:
            socket.create_connection((target, port), timeout=2).close()
        except OSError:
            continue
        samples.append((time.monotonic() - started) * 1000)
    return round(min(samples), 2) if samples else None


class DualStackTransportRequest(BaseModel):
    link_id: int = Field(ge=1, le=999999)
    mode: str = Field(pattern="^(auto|force_ipv6|force_ipv4)$")
    direct_ipv4: str = Field(min_length=7, max_length=64)
    direct_ipv6: str | None = Field(default=None, max_length=64)
    tunnel_ipv4: str | None = Field(default=None, max_length=64)
    failover_label: str = ""
    failover_port: int = 0
    backend_port: int = 0


@app.post("/dual-stack/transport")
def dual_stack_transport(payload: DualStackTransportRequest, _: None = Depends(verify_api_key)):
    link = payload.model_dump()
    link["enabled"] = payload.mode == "auto"
    return _reverse_call(reverse_watchdog.apply_transport, link)


class ReverseRelayRequest(BaseModel):
    link_id: int = Field(ge=1, le=999999)
    private_key: str = Field(min_length=1, max_length=128)
    address4: str = Field(max_length=64)
    address6: str = Field(max_length=64)
    listen_port: int = Field(ge=1, le=65535)
    peer_public_key: str = Field(min_length=1, max_length=128)
    peer_allowed_ips: str = Field(min_length=1, max_length=256)


class ReverseWatchdogRequest(BaseModel):
    link_id: int = Field(ge=1, le=999999)
    enabled: bool = True
    direct_ipv4: str = Field(min_length=7, max_length=64)
    direct_ipv6: str | None = Field(default=None, max_length=64)
    tunnel_ipv4: str = Field(min_length=7, max_length=64)
    failover_label: str = ""
    failover_port: int = 0
    backend_port: int = 0


def _reverse_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@app.post("/reverse-tunnel/relay")
def reverse_tunnel_relay(payload: ReverseRelayRequest, _: None = Depends(verify_api_key)):
    return _reverse_call(reverse_tunnel_runtime.configure_relay, **payload.model_dump())


@app.delete("/reverse-tunnel/{link_id}")
def reverse_tunnel_teardown(link_id: int, _: None = Depends(verify_api_key)):
    removed = _reverse_call(reverse_watchdog.remove, link_id)
    return {**removed, **_reverse_call(reverse_tunnel_runtime.teardown, link_id)}


@app.put("/reverse-tunnel/watchdog")
def reverse_tunnel_watchdog_configure(payload: ReverseWatchdogRequest, _: None = Depends(verify_api_key)):
    return _reverse_call(reverse_watchdog.configure, payload.model_dump())


@app.get("/reverse-tunnel/watchdog/{link_id}")
def reverse_tunnel_watchdog_status(link_id: int, _: None = Depends(verify_api_key)):
    return _reverse_call(reverse_watchdog.public_status, link_id)


class DestinationBody(BaseModel):
    destination_ip: str = Field(..., min_length=7, max_length=64)


def _only_dest() -> str:
    """Несколько агентов на одном хосте: каждый видит только правила своего узла (PROXY_AGENT_ONLY_DEST)."""
    return os.environ.get("PROXY_AGENT_ONLY_DEST", "").strip()


def _remember_only_dest(old_ip: str, new_ip: str) -> None:
    """Узел сменили: агент должен видеть правила нового узла и после перезапуска (env-файл этого экземпляра)."""
    if _only_dest() != old_ip:
        return
    os.environ["PROXY_AGENT_ONLY_DEST"] = new_ip
    names = [f"proxy_agent_{PROXY_AGENT_PORT}.env", "proxy_agent.env"]
    for path in (Path(__file__).resolve().parents[1] / name for name in names):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if f"PROXY_AGENT_PORT={PROXY_AGENT_PORT}" in text.splitlines():
            line = f"PROXY_AGENT_ONLY_DEST={old_ip}"
            path.write_text(
                "\n".join(f"PROXY_AGENT_ONLY_DEST={new_ip}" if x.strip() == line else x for x in text.split("\n")),
                encoding="utf-8",
            )
            return


def _run_iptables_save_nat(*, raw: bool = False) -> str:
    try:
        proc = subprocess.run(
            ["iptables-save", "-t", "nat"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, FileNotFoundError) and shutil.which("nft"):
            return ""  # сервер только на nftables
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"iptables-save недоступен: {exc}",
        ) from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"iptables-save ошибка: {err}",
        )
    out = proc.stdout or ""
    only = _only_dest()
    return out if raw or not only else filter_rules_for_destination(out, only)


def _apply_iptables_plan(plan: list[list[str]]) -> None:
    try:
        apply_iptables_plan(plan)
    except IptablesApplyError as exc:
        detail = str(exc)
        if exc.rollback_errors:
            detail = f"{detail}; rollback: {'; '.join(exc.rollback_errors)}"
        code = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if "недоступен" in detail
            else status.HTTP_500_INTERNAL_SERVER_ERROR
        )
        raise HTTPException(status_code=code, detail=detail) from exc


def _ensure_docker_forward_allows(*ports: int | str) -> bool:
    """Best-effort self-heal for the Docker-on-a-front-node footgun.

    Docker installs its own DOCKER-USER chain and, via its default
    ``iptables -P FORWARD DROP`` policy, silently swallows any DNAT-relayed
    traffic for a front node that also happens to run Docker (e.g. MTProxy
    on the same box as the AntiZapret front). Confirmed live: DNAT+MASQUERADE
    forwarding works fine until Docker is present, then the forward leg (and,
    separately, the return leg unless ESTABLISHED,RELATED is allowed too)
    just vanishes with no error anywhere. Idempotent — safe to call on every
    switch; no-ops entirely if Docker/DOCKER-USER isn't present on this host.
    A port may be a ``"first:last"`` range string (AWG 3 front: 51900:51999).
    Returns True if any rule was actually inserted (caller may want to persist).
    """
    try:
        probe = subprocess.run(
            ["iptables", "-L", "DOCKER-USER", "-n"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    if probe.returncode != 0:
        return False  # no DOCKER-USER chain on this host — nothing to heal

    def _ensure_rule(rule: list[str]) -> bool:
        try:
            exists = subprocess.run(
                ["iptables", "-C", "DOCKER-USER", *rule],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if exists.returncode != 0:
                subprocess.run(
                    ["iptables", "-I", "DOCKER-USER", "1", *rule],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return False

    changed = _ensure_rule(["-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"])
    for port in {p for p in ports if p}:
        changed = _ensure_rule(["-p", "udp", "--dport", str(port), "-j", "ACCEPT"]) or changed
        changed = _ensure_rule(["-p", "tcp", "--dport", str(port), "-j", "ACCEPT"]) or changed
    return changed


def _persist_iptables() -> None:
    """Persist if netfilter-persistent is available (best-effort)."""
    try:
        subprocess.run(
            ["netfilter-persistent", "save"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass


def _status_from_rules(rules_text: str, nft_rules: list[dict] | None = None) -> dict:
    in_iptables = is_proxy_installed(rules_text)
    dest = detect_proxy_destination(rules_text)
    nft_rules = nft_rules or []
    if not dest:
        targets = nft_dest.destinations(nft_rules)
        only = _only_dest()
        # без PROXY_AGENT_ONLY_DEST на хосте с несколькими узлами выбирать наугад нельзя
        dest = only if only in targets else next(iter(targets)) if not only and len(targets) == 1 else None
    forwards = nft_dest.dnat_rules(nft_rules, dest) if dest else []
    backends = [name for name, found in (("iptables", in_iptables), ("nftables", forwards)) if found]
    detail = None
    if not backends:
        detail = "Правила проброса (DNAT/SNAT) на VPN-узел не найдены ни в iptables, ни в nftables"
    elif not dest:
        detail = "Прокси-правила есть, но DESTINATION IP не определён"
    elif shutil.which("conntrack") is None:
        detail = "Не установлен пакет conntrack: адреса клиентов за прокси не видны (apt install conntrack)"
    return {
        "installed": bool(backends),
        "destination_ip": dest,
        "detail": detail,
        "backend": "+".join(backends) or None,
        "rules": forwards,
    }


def _current_status() -> dict:
    return _status_from_rules(_run_iptables_save_nat(), nft_dest.read_ruleset())


def _relay_ports() -> str | None:
    """UDP-порты, которые сервер на деле пересылает узлу: «80, 443, 51900–51999». Только для показа в панели."""
    try:
        rules = _run_iptables_save_nat()
    except HTTPException:
        return None
    found = re.findall(r"^-A PREROUTING (?=.*-p udp).*--dport (\d+)(?::(\d+))? .*-j (?:DNAT|REDIRECT)", rules, re.M)
    spans: list[list[int]] = []
    for first, last in sorted({(int(a), int(b or a)) for a, b in found}):
        if spans and first <= spans[-1][1] + 1:
            spans[-1][1] = max(spans[-1][1], last)
        else:
            spans.append([first, last])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in spans) or None


def _relay_port_base() -> int | None:
    """Начало сотни портов реле этого узла (6100, 6200, …): панель сама дописывает порт к адресу реле в профилях."""
    value = os.environ.get("PROXY_AGENT_RELAY_PORT_BASE", "").strip()
    return int(value) if value.isdigit() and 6000 <= int(value) < 7000 and int(value) % 100 == 0 else None


@app.get("/health")
def health(_: None = Depends(verify_api_key)):
    started = getattr(app.state, "started_at", None)
    if started is None:
        started = datetime.now(timezone.utc)
        app.state.started_at = started
    listen_tls = getattr(app.state, "listen_tls", None)
    if listen_tls is None:
        listen_tls = _resolve_listen_tls()
        app.state.listen_tls = listen_tls
    now = datetime.now(timezone.utc)
    return {
        "ok": True,
        "version": PROXY_AGENT_VERSION,
        "agent_version": PROXY_AGENT_VERSION,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "uptime_sec": max(0, int((now - started).total_seconds())),
        "listen_tls": listen_tls,
        "mtproxyl": _mtproxyl_present(),
        "relay_port_base": _relay_port_base(),
        "relay_ports": _relay_ports(),
    }


def _mtproxyl_present() -> bool:
    """Стоит ли на сервере MTProxyL (для узлов «только MTProxy»)."""
    from app.services.mtproxy_monitor import _mtproxyl_cmd

    return _mtproxyl_cmd() is not None


# ---------- MTProxyL: для узлов «только MTProxy» (сервер без AntiZapret) ----------
# Тот же формат, что у node_agent: панель показывает узел на вкладке MTProxy.


@app.get("/mtproxy/status")
def mtproxy_status(_: None = Depends(verify_api_key)):
    from app.services.mtproxy_monitor import collect_mtproxy_status

    return collect_mtproxy_status()


@app.post("/mtproxy/action")
def mtproxy_action(payload: dict, _: None = Depends(verify_api_key)):
    from app.services.mtproxy_monitor import run_mtproxy_action

    try:
        return run_mtproxy_action(payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.get("/proxy/status")
def proxy_status(_: None = Depends(verify_api_key)):
    return _current_status()


def _persist_nat_rules() -> tuple[bool, str | None]:
    """Save live nat rules so DESTINATION survives a reboot.

    The rewrite itself already succeeded; this only reports whether the RU VPS will
    keep it after restart (`persisted=False` + Russian `warn` for the admin card).
    """
    try:
        proc = subprocess.run(
            ["netfilter-persistent", "save"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError:
        return False, (
            "Правила DESTINATION применены, но netfilter-persistent не найден: после перезагрузки "
            "прокси-сервера DESTINATION вернётся к прежнему. Установите iptables-persistent "
            "или сохраните правила вручную."
        )
    except subprocess.TimeoutExpired:
        return False, (
            "Правила DESTINATION применены, но netfilter-persistent save не ответил за 60 с: "
            "после перезагрузки DESTINATION может вернуться к прежнему. Сохраните правила вручную."
        )
    if proc.returncode != 0:
        reason = (proc.stderr or proc.stdout or "").strip()
        suffix = f" ({reason})" if reason else ""
        return False, (
            f"Правила DESTINATION применены, но netfilter-persistent save завершился с ошибкой{suffix}: "
            "после перезагрузки DESTINATION может вернуться к прежнему. Сохраните правила вручную."
        )
    return True, None


@app.put("/proxy/destination")
def proxy_destination(payload: DestinationBody, _: None = Depends(verify_api_key)):
    try:
        new_ip = validate_destination_ip(payload.destination_ip)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    with _DESTINATION_LOCK:
        return _retarget_destination(new_ip)


def _retarget_destination(new_ip: str) -> dict:
    before = _current_status()
    old_ip = before["destination_ip"]
    if not old_ip:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Текущий DESTINATION не найден ни в iptables, ни в nftables",
        )
    if old_ip == new_ip:
        return before

    nft_rules = nft_dest.read_ruleset()
    if new_ip in nft_dest.destinations(nft_rules):
        # после слияния правил двух узлов разделить их обратно было бы нечем
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"На этом сервере уже есть проброс на {new_ip} (другой прокси). Выберите адрес, который ещё не занят",
        )
    try:
        plan = plan_destination_rewrite(_run_iptables_save_nat(raw=True), old_ip, new_ip)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    script, undo = nft_dest.plan_retarget(nft_rules, old_ip, new_ip)
    if not plan and not script:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нет правил для замены DESTINATION",
        )
    saved: dict = {}
    if script:
        try:
            nft_dest.run_script(script)
            saved = nft_dest.persist_retarget(old_ip, new_ip)
        except (nft_dest.NftApplyError, OSError) as exc:
            _undo_nft(undo)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    if plan:
        try:
            _apply_iptables_plan(plan)
        except HTTPException:
            if script:
                _undo_nft(undo)
                nft_dest.restore_conf(saved)
            raise
        persisted, warn = _persist_nat_rules()
    _remember_only_dest(old_ip, new_ip)
    after = _current_status()
    if plan:
        after["persisted"] = persisted
        after["warn"] = warn
    if script and not saved:
        after["detail"] = f"Правила сменены, но в {nft_dest.NFT_CONF} их нет: после перезагрузки вернётся {old_ip}"
    return after


def _undo_nft(script: str) -> None:
    try:
        nft_dest.run_script(script)
    except nft_dest.NftApplyError as exc:
        logger.error("nftables: откат не удался: %s", exc)


class FailoverDestinationBody(BaseModel):
    destination_ip: str = Field(..., min_length=7, max_length=64)
    port: int = Field(..., ge=1, le=65535)
    backend_port: int | None = Field(None, ge=1, le=65535)


@app.get("/failover/{label}/status")
def failover_status(label: str, port: int, _: None = Depends(verify_api_key)):
    try:
        label = validate_failover_label(label)
        port = validate_failover_port(port)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    rules = _run_iptables_save_nat()
    return failover_status_from_rules(rules, label, port)


def _flush_conntrack_for_port(port: int) -> None:
    """Delete existing UDP conntrack entries for this port — without this, a
    client with an already-established session keeps sending to the OLD
    destination for as long as the kernel's conntrack entry survives (Linux
    default: up to ~180s for an [ASSURED] UDP flow), completely ignoring the
    DNAT rule we just changed. Confirmed live: a real AmneziaWG 2.0 client's
    packets kept reaching the old backend after a destination switch until
    this ran, and started reaching the new one within one keepalive interval
    right after. Best-effort — a host without conntrack-tools installed just
    keeps the old ~180s worst case instead of failing the switch outright.
    """
    try:
        subprocess.run(
            ["conntrack", "-D", "-p", "udp", "--dport", str(port)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass


@app.put("/failover/{label}/destination")
def failover_set_destination(label: str, payload: FailoverDestinationBody, _: None = Depends(verify_api_key)):
    try:
        label = validate_failover_label(label)
        new_ip = validate_destination_ip(payload.destination_ip)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    docker_healed = _ensure_docker_forward_allows(payload.port, payload.backend_port)

    rules = _run_iptables_save_nat()
    plan = plan_failover_switch(rules, label, payload.port, new_ip, payload.backend_port)
    if plan:
        _apply_iptables_plan(plan)
        _persist_iptables()
        _flush_conntrack_for_port(payload.port)
        if payload.backend_port and payload.backend_port != payload.port:
            _flush_conntrack_for_port(payload.backend_port)
    elif docker_healed:
        _persist_iptables()
    return failover_status_from_rules(_run_iptables_save_nat(), label, payload.port)


@app.delete("/failover/{label}")
def failover_teardown(label: str, port: int, backend_port: int | None = None, _: None = Depends(verify_api_key)):
    try:
        label = validate_failover_label(label)
        port = validate_failover_port(port)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    rules = _run_iptables_save_nat()
    plan = plan_failover_teardown(rules, label, port, backend_port)
    if plan:
        _apply_iptables_plan(plan)
        _persist_iptables()
    return {"label": label, "port": port, "installed": False, "destination_ip": None}


class AwgFailoverDestinationBody(BaseModel):
    destination_ip: str


@app.get("/failover-awg3/{label}/status")
def failover_awg3_status(label: str, _: None = Depends(verify_api_key)):
    try:
        label = validate_failover_label(label)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return awg3_status_from_rules(_run_iptables_save_nat(), label)


@app.put("/failover-awg3/{label}/destination")
def failover_awg3_set_destination(label: str, payload: AwgFailoverDestinationBody, _: None = Depends(verify_api_key)):
    try:
        label = validate_failover_label(label)
        new_ip = validate_destination_ip(payload.destination_ip)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    docker_healed = _ensure_docker_forward_allows(AWG3_PORT_SPAN)
    plan = plan_awg3_switch(_run_iptables_save_nat(), label, new_ip)
    if plan:
        _apply_iptables_plan(plan)
        _persist_iptables()
        for port in range(AWG3_PORT_FIRST, AWG3_PORT_LAST + 1):
            _flush_conntrack_for_port(port)
    elif docker_healed:
        _persist_iptables()
    return awg3_status_from_rules(_run_iptables_save_nat(), label)


@app.delete("/failover-awg3/{label}")
def failover_awg3_teardown(label: str, _: None = Depends(verify_api_key)):
    try:
        label = validate_failover_label(label)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    plan = plan_awg3_teardown(_run_iptables_save_nat(), label)
    if plan:
        _apply_iptables_plan(plan)
        _persist_iptables()
    return {"label": label, "installed": False, "destination_ip": None}


@app.get("/proxy/mappings")
def proxy_mappings(_: None = Depends(verify_api_key)):
    """Conntrack mappings; ``error`` says why the list could not be read."""
    try:
        proc = subprocess.run(
            ["conntrack", "-L"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError:
        return {"mappings": [], "error": "на прокси не установлен пакет conntrack"}
    except subprocess.TimeoutExpired:
        return {"mappings": [], "error": "conntrack не ответил за 15 с"}
    if proc.returncode != 0:
        return {"mappings": [], "error": f"conntrack: {(proc.stderr or '').strip()[:200] or proc.returncode}"}
    return {"mappings": parse_conntrack_mappings(proc.stdout or ""), "error": None}


def _resolve_listen_tls() -> bool:
    if any(arg == "--ssl-certfile" or arg.startswith("--ssl-certfile=") for arg in sys.argv):
        return True
    return bool(_uvicorn_ssl_kwargs())


def _uvicorn_ssl_kwargs() -> dict:
    if not PROXY_AGENT_MTLS_ENABLED:
        return {}
    cert = Path(PROXY_AGENT_MTLS_SERVER_CERT)
    key = Path(PROXY_AGENT_MTLS_SERVER_KEY)
    ca = Path(PROXY_AGENT_MTLS_CA_CERT)
    if not all(p.is_file() for p in (cert, key, ca)):
        return {}
    return {
        "ssl_certfile": str(cert),
        "ssl_keyfile": str(key),
        "ssl_ca_certs": str(ca),
        "ssl_cert_reqs": 2,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "proxy_agent.main:app",
        host="0.0.0.0",
        port=PROXY_AGENT_PORT,
        reload=False,
        **_uvicorn_ssl_kwargs(),
    )
