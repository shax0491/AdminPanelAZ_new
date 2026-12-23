from types import SimpleNamespace

from app.services.client_local_ip import build_client_local_ip_map_by_kind, load_awg3_local_ip_map


def test_awg2_addresses_come_from_awg2_peers_not_session_history():
    conf = {
        "antizapret2": "# Client = Bob\n[Peer]\nAllowedIPs = 10.29.9.5/32, fd29:9::5/128\n",
        "vpn2": "# Client = Bob\n[Peer]\nAllowedIPs = 10.28.9.5/32\n",
    }
    adapter = SimpleNamespace(read_amneziawg2_server_config=conf.__getitem__)
    cfg = SimpleNamespace(client_name="Bob", vpn_type="amneziawg2")
    got = build_client_local_ip_map_by_kind(adapter, configs=[cfg])
    assert got == {("bob", "awg2"): "10.29.9.5, fd29:9::5, 10.28.9.5"}


def test_awg3_local_ip_includes_ipv6_of_dual_stack_clients():
    records = [
        {"name": "Bob_az", "ip": "10.9.0.5", "ip6": "fd29:7::5"},
        {"name": "Bob_vpn", "ip": "10.9.1.5", "ip6": None},
    ]
    adapter = SimpleNamespace(awg3_list_clients=lambda: records)
    assert load_awg3_local_ip_map(adapter) == {"bob": "10.9.0.5, fd29:7::5, 10.9.1.5"}
