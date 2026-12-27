"""Настоящие адреса клиентов за прокси: прокси задан доменом, несколько прокси за одним IP."""

from __future__ import annotations

import socket
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services import monitoring_overview as mo
from app.services import proxy_noc_enrich as enrich


def test_domain_proxies_behind_one_address_are_merged(monkeypatch):
    nodes = [
        SimpleNamespace(id=1, host="relay.example.com", is_local=False, status=None),
        SimpleNamespace(id=2, host="relay.example.com", is_local=False, status=None),
        SimpleNamespace(id=3, host="192.0.2.9", is_local=False, status=None),
        SimpleNamespace(id=4, host="missing.example.com", is_local=False, status=None),
    ]

    def fake_dns(name, *_args):
        if name != "relay.example.com":
            raise OSError("не найден")
        return [(None, None, None, "", ("192.0.2.5", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_dns)
    monkeypatch.setattr(enrich, "get_cached_monitoring_overview", lambda _k, _t, fetch, **_kw: (fetch(), False))
    monkeypatch.setattr(mo, "is_proxy_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(mo, "get_proxy_adapter", lambda _node: None)
    monkeypatch.setattr(
        mo,
        "get_mappings_for_proxy",
        lambda _factory, node_id: [{"client_ip": f"198.51.100.{node_id}", "proxy_sport": 40000 + node_id}],
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = nodes

    proxy_ips, mappings = mo._load_proxy_noc_context(db)

    assert proxy_ips == {"192.0.2.5", "192.0.2.9"}
    for node_id in (1, 2):
        resolved = mo._match_endpoint_proxy(f"192.0.2.5:{40000 + node_id}", proxy_ips, mappings)
        assert resolved == (f"198.51.100.{node_id}", True, True)
