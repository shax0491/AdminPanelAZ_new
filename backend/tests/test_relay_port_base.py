from types import SimpleNamespace

from app.services.openvpn_remote_hosts import apply_openvpn_remote_hosts, sync_openvpn_host_from_remotes
from app.services.profile_delivery import expand_relay_hosts


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *a):
        return self

    def all(self):
        return self.rows


def test_relay_port_comes_from_proxy_agent_and_setup_gets_direct_host():
    proxy = SimpleNamespace(host="relay.example", ipv4_address="192.0.2.1", node_metadata='{"relay_port_base": 6500}')
    db = SimpleNamespace(query=lambda model: _Query([proxy]))
    hosts = expand_relay_hosts(db, 1, ["relay.example", "192.0.2.1", "node.example"])
    assert hosts == ["relay.example:6501", "192.0.2.1:6501", "node.example"]
    out = apply_openvpn_remote_hosts("remote old 50080 udp4\n", hosts)
    assert "remote relay.example 6500 udp4" in out and "remote node.example 50080 udp4" in out

    written = {}
    adapter = SimpleNamespace(update_antizapret_settings=written.update)
    sync_openvpn_host_from_remotes(lambda: adapter, ["relay.example", "node.example"], apply_to_wireguard=True)
    assert written["openvpn_host"] == "relay.example"
    written.clear()
    sync_openvpn_host_from_remotes(lambda: adapter, hosts, apply_to_wireguard=True)
    assert written == {"openvpn_host": "node.example", "wireguard_host": "node.example"}


def test_tagged_entry_gets_relay_port_too():
    proxy = SimpleNamespace(host="relay.example", ipv4_address=None, node_metadata='{"relay_port_base": 6500}')
    db = SimpleNamespace(query=lambda model: _Query([proxy]))
    assert expand_relay_hosts(db, 1, ["vip=relay.example", "node.example"]) == ["vip=relay.example:6501", "node.example"]
