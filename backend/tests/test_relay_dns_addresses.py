from types import SimpleNamespace

from app.services import dual_stack_panel


def test_relay_addresses_follow_host_name(monkeypatch):
    def fake(host, port, family):
        if family == dual_stack_panel.socket.AF_INET:
            return [(family, 1, 6, "", ("192.0.2.3", 0))]
        raise OSError

    monkeypatch.setattr(dual_stack_panel.socket, "getaddrinfo", fake)
    assert dual_stack_panel._relay_dns_addresses(SimpleNamespace(host="relay.example")) == {"ipv4_address": "192.0.2.3"}
