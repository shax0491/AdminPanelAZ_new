import pytest

from app.services.openvpn_remote_hosts import (
    RemoteHostsError,
    apply_openvpn_remote_hosts,
    host_only,
    normalize_hosts,
)

OVPN = "client\nremote a.example 50443 udp\nremote a.example 504 udp\ndev tun\n"


def test_host_port_roundtrip():
    assert normalize_hosts(["ru2.example:6301", "a.example"]) == ["ru2.example:6301", "a.example"]
    assert host_only("ru2.example:6301") == "ru2.example"
    assert host_only("1.2.3.4") == "1.2.3.4"


def test_bad_port():
    with pytest.raises(RemoteHostsError):
        normalize_hosts(["ru2.example:99999"])


def test_apply_uses_own_port_once_per_proto():
    out = apply_openvpn_remote_hosts(OVPN, ["ru2.example:6301", "b.example"])
    assert out.count("remote ru2.example 6301 udp\n") == 1
    assert "remote b.example 50443 udp\n" in out and "remote b.example 504 udp\n" in out
    assert "remote a.example" not in out


def test_relay_port_follows_profile_kind():
    # одна запись «relay:6201» на узел: AntiZapret идёт на 6x01, обычный VPN на 6x00
    vpn = "client\nremote a.example 50080 udp\nremote a.example 80 udp\nremote a.example 50080 tcp\ndev tun\n"
    az = "client\nremote a.example 50443 udp\nremote a.example 443 udp\ndev tun\n"
    hosts = ["a.example", "relay.example:6201"]
    out = apply_openvpn_remote_hosts(vpn, hosts)
    assert "remote relay.example 6200 udp\n" in out and "remote relay.example 6200 tcp\n" in out
    assert "6201" not in out
    assert apply_openvpn_remote_hosts(out, hosts) == out  # повторный патч файла с диска
    out = apply_openvpn_remote_hosts(az, ["a.example", "relay.example:6200"])
    assert "remote relay.example 6201 udp\n" in out and "6200" not in out


def test_non_relay_port_is_kept():
    out = apply_openvpn_remote_hosts(OVPN, ["home.example:50443"])
    assert "remote home.example 50443 udp\n" in out


def test_server_poll_timeout_is_shortened():
    out = apply_openvpn_remote_hosts("server-poll-timeout 20\nremote a 50443\n", ["relay3.example:6801"])
    assert out == "server-poll-timeout 6\nremote relay3.example 6801\n"


def test_relay_domain_gets_ipv6_pair_but_ip_does_not():
    out = apply_openvpn_remote_hosts("remote a 50443 udp4\n", ["relay3.example:6801", "192.0.2.9:6801", "de.example"])
    assert out.splitlines() == [
        "remote relay3.example 6801 udp4",
        "remote relay3.example 6801 udp6",
        "remote 192.0.2.9 6801 udp4",
        "remote de.example 50443 udp4",
    ]
    assert apply_openvpn_remote_hosts(out, ["relay3.example:6801", "192.0.2.9:6801", "de.example"]) == out


def test_ipv6_literal_is_udp6_only_and_ipv4_profile_drops_it():
    from app.services.openvpn_remote_hosts import ovpn_ipv4_only
    hosts = ["relay.example:6201", "de.example", "2a0c:1::a"]
    out = apply_openvpn_remote_hosts("client\nremote a 50443 udp4\n", hosts)
    assert "remote 2a0c:1::a 50443 udp6" in out and "remote 2a0c:1::a 50443 udp4" not in out
    assert apply_openvpn_remote_hosts(out, hosts) == out
    v4 = ovpn_ipv4_only(out)
    assert "udp6" not in v4 and "remote relay.example 6201 udp4" in v4 and v4.count("pull-filter") == 2
    assert ovpn_ipv4_only(v4) == v4


def test_node_with_dual_stack_off_delivers_ipv4_only_ovpn():
    from types import SimpleNamespace

    from app.services.profile_delivery import read_profile_file_for_delivery

    raw = "client\nremote h 50443 udp4\n"
    hosts = ["ru2.example.com:6201", "2a0c::a"]

    def deliver(status):
        return read_profile_file_for_delivery(
            SimpleNamespace(read_profile_file=lambda _p: raw, read_config_file=lambda _p: "", get_ipv6_status=lambda: status),
            "/x/antizapret-new-(h)-udp.ovpn",
            hosts,
        )

    assert deliver({"enabled": False}) == "client\nremote ru2.example.com 6201 udp4\n"
    assert "udp6" in deliver({"enabled": True})


def test_amneziawg_redirect_ports_go_to_relay():
    from app.services.wireguard_endpoint import relay_endpoint
    assert relay_endpoint("relay.example:6201", "52443") == ("relay.example", "6203")
    assert relay_endpoint("relay.example:6201", "52080") == ("relay.example", "6202")
    assert relay_endpoint("de.example", "52443") == ("de.example", "52443")


def test_relay_only_hosts_keep_vpn_port_on_second_pass():
    from app.services.openvpn_remote_hosts import apply_openvpn_remote_hosts

    hosts = ["relay.example:6201", "192.0.2.5:6201"]
    once = apply_openvpn_remote_hosts("client\nremote node.example 50080 udp4\n", hosts)

    assert "remote relay.example 6200 udp4\n" in once
    assert "6201" not in once
    assert apply_openvpn_remote_hosts(once, hosts) == once


def test_direct_address_never_gets_a_relay_port():
    # файл когда-то записан с одним только реле: собственных портов узла в нём не осталось
    lost = "client\n" + "".join(f"remote ru2.example {port} {proto}\n" for port, proto in (("6201", "udp4"), ("6201", "tcp4")))
    out = apply_openvpn_remote_hosts(lost, ["de2.example", "192.0.2.5", "ru2.example:6201"])
    for host in ("de2.example", "192.0.2.5"):
        lines = [line.split()[2:] for line in out.splitlines() if line.startswith(f"remote {host} ")]
        assert lines == [[port, proto] for proto in ("udp4", "tcp4") for port in ("50443", "504", "443")]
    assert {line.split()[2] for line in out.splitlines() if "ru2.example" in line} == {"6201"}
    assert apply_openvpn_remote_hosts(out, ["de2.example", "192.0.2.5", "ru2.example:6201"]) == out

    full = lost.replace("6201", "6200")
    assert "remote de2.example 50080 udp4\nremote de2.example 508 udp4\nremote de2.example 80 udp4\n" in apply_openvpn_remote_hosts(
        full, ["de2.example"]
    )
    # реле сменилось, а в файле порты прежнего: они тоже не порты узла
    mixed = "remote de2.example 50443 udp4\nremote ru1.example 6101 udp4\n"
    assert apply_openvpn_remote_hosts(mixed, ["de2.example", "ru2.example:6201"]).count("de2.example") == 1
