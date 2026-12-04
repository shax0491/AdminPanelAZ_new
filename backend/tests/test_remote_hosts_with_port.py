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
