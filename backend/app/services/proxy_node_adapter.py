"""HTTP client for panel ↔ proxy_agent (port 9101 by default).

Uses the shared ``node_agent_request`` transport from ``node_adapter``; does not
implement NodeAdapter (VPN ops). Use ``get_proxy_adapter(node)`` from node_manager.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.services.dual_stack import endpoint
from app.services.node_mtls import (
    NodeMtlsMaterialsError,
    build_node_agent_ssl_context,
    node_agent_base_scheme,
)
from app.services.node_mtls_certs import agent_cert_path_for_node

# Agent budgets: iptables-save 30s; rewrite plan commands 30s each; netfilter-persistent 60s;
# final iptables-save 30s. The panel must outlive the sum with a network margin.
PROXY_STATUS_TIMEOUT = 60.0
PROXY_DESTINATION_TIMEOUT = 210.0
HTTP_TIMEOUT = 60.0


class ProxyNodeAdapter:
    """Thin client for proxy_agent health / status / destination / mappings."""

    def __init__(
        self,
        host: str,
        port: int,
        api_key: str,
        *,
        mtls_enabled: bool = False,
        node_id: int | None = None,
    ):
        self._mtls_enabled = mtls_enabled
        self.node_id = node_id
        scheme = node_agent_base_scheme(mtls_enabled=mtls_enabled)
        self.base_url = f"{scheme}://{endpoint(host, port)}"
        self.api_key = api_key
        from app.services.node_http_gate import node_http_gate_key

        self._http_gate_key = node_http_gate_key(host, port)
        # Proxy mTLS is flag-only: the agent certificate is installed manually on the proxy
        # host, so the panel pins node_id only when its agent.crt was also provisioned here.
        # Without that file proxy connections trust the shared CA (documented threat-model limit).
        pinned_node_id = None
        if node_id is not None and agent_cert_path_for_node(node_id).is_file():
            pinned_node_id = node_id
        try:
            self._verify = build_node_agent_ssl_context(
                mtls_enabled=mtls_enabled,
                node_id=pinned_node_id,
            )
        except NodeMtlsMaterialsError as exc:
            from app.services.node_link_errors import CODE_TLS_MISMATCH, raise_link_error

            raise_link_error(CODE_TLS_MISMATCH, str(exc))

    def _get_http_client(self) -> httpx.Client:
        from app.services.node_adapter import shared_http_client

        return shared_http_client(
            self.base_url,
            self._mtls_enabled,
            self._verify,
            timeout=HTTP_TIMEOUT,
        )

    def close(self) -> None:
        """The client is shared per endpoint and closed at process shutdown."""

    def _headers(self) -> dict[str, str]:
        return {"X-Node-Key": self.api_key}

    def _request(self, method: str, path: str, **kwargs) -> Any:
        from app.services.node_adapter import _effective_timeout, node_agent_request

        timeout = _effective_timeout(kwargs.pop("timeout", HTTP_TIMEOUT))
        return node_agent_request(
            method,
            f"{self.base_url}{path}",
            client=self._get_http_client(),
            headers=self._headers(),
            timeout=timeout,
            mtls_enabled=self._mtls_enabled,
            gate_key=self._http_gate_key,
            force_slot=True,
            agent_label="proxy_agent",
            **kwargs,
        )

    def dual_stack_capabilities(self) -> dict[str, Any]:
        return self._request("GET", "/dual-stack/capabilities", timeout=30.0)

    def probe_dual_stack(self, family: int, target: str) -> dict[str, Any]:
        return self._request(
            "GET",
            "/dual-stack/probe",
            params={"family": family, "target": target},
            timeout=20.0,
        )

    def set_dual_stack_transport(self, mode: str, **payload: Any) -> dict[str, Any]:
        return self._request(
            "POST",
            "/dual-stack/transport",
            json={"mode": mode, **payload},
            timeout=45.0,
        )

    def configure_reverse_relay(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/reverse-tunnel/relay", json=payload, timeout=90.0)

    def teardown_reverse_tunnel(self, link_id: int) -> dict[str, Any]:
        return self._request("DELETE", f"/reverse-tunnel/{link_id}", timeout=30.0)

    def configure_reverse_watchdog(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", "/reverse-tunnel/watchdog", json=payload, timeout=30.0)

    def reverse_watchdog_status(self, link_id: int) -> dict[str, Any]:
        return self._request("GET", f"/reverse-tunnel/watchdog/{link_id}", timeout=15.0)
    def health(self) -> dict[str, Any]:
        """GET /health → { ok, version }."""
        return self._request("GET", "/health", timeout=10.0)

    def proxy_status(self) -> dict[str, Any]:
        """GET /proxy/status → { installed, destination_ip, detail }."""
        return self._request("GET", "/proxy/status", timeout=PROXY_STATUS_TIMEOUT)

    def set_destination(self, ip: str) -> dict[str, Any]:
        """PUT /proxy/destination → updated status."""
        return self._request(
            "PUT",
            "/proxy/destination",
            json={"destination_ip": ip},
            timeout=PROXY_DESTINATION_TIMEOUT,
        )

    def get_mtproxy_status(self) -> dict[str, Any]:
        """GET /mtproxy/status — MTProxyL на узле (тот же формат, что у node_agent)."""
        return self._request("GET", "/mtproxy/status", timeout=40.0)

    def mtproxy_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        """POST /mtproxy/action — лимиты/вкл/выкл/ссылка/сброс трафика/перезапуск."""
        return self._request("POST", "/mtproxy/action", json=payload, timeout=150.0)

    def mappings(self) -> dict[str, Any]:
        """GET /proxy/mappings → { mappings: [...] }."""
        return self._request("GET", "/proxy/mappings")

    def failover_status(self, label: str, port: int) -> dict[str, Any]:
        """GET /failover/{label}/status?port=N — независимо от proxy.sh DESTINATION."""
        return self._request("GET", f"/failover/{label}/status", params={"port": port})

    def failover_set_destination(
        self, label: str, port: int, ip: str, *, backend_port: int | None = None
    ) -> dict[str, Any]:
        """PUT /failover/{label}/destination → переключить фронт пула на другой узел.

        ``backend_port`` — реальный порт AmneziaWG на участниках пула, если
        отличается от клиентского ``port`` (общий фронт на несколько пулов)."""
        body: dict[str, Any] = {"destination_ip": ip, "port": port}
        if backend_port is not None:
            body["backend_port"] = backend_port
        return self._request("PUT", f"/failover/{label}/destination", json=body)

    def failover_awg3_status(self, label: str) -> dict[str, Any]:
        """GET /failover-awg3/{label}/status — диапазон клиентских портов AmneziaWG 3."""
        return self._request("GET", f"/failover-awg3/{label}/status")

    def failover_awg3_set_destination(self, label: str, ip: str) -> dict[str, Any]:
        """PUT /failover-awg3/{label}/destination — весь диапазон 51900-51999 на узел ``ip``."""
        return self._request("PUT", f"/failover-awg3/{label}/destination", json={"destination_ip": ip})

    def failover_awg3_teardown(self, label: str) -> dict[str, Any]:
        """DELETE /failover-awg3/{label} — снять правила диапазона AmneziaWG 3."""
        return self._request("DELETE", f"/failover-awg3/{label}")

    def failover_teardown(self, label: str, port: int, *, backend_port: int | None = None) -> dict[str, Any]:
        """DELETE /failover/{label} — снять правила (пул удалён / фронт отвязан)."""
        params: dict[str, Any] = {"port": port}
        if backend_port is not None:
            params["backend_port"] = backend_port
        return self._request("DELETE", f"/failover/{label}", params=params)
