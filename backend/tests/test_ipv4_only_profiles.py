"""Dual-Stack узла = Выкл: ни в одном выдаваемом профиле нет IPv6 (Address, DNS, AllowedIPs, remote)."""
import re
from types import SimpleNamespace

import pytest

from app.services import awg3_clients as svc
from app.services.profile_delivery import read_profile_file_for_delivery, wg_ipv4_only
from tests.test_awg3_clients import FakeAwg
from tests.test_awg3_ipv6 import _make, store, v6  # noqa: F401 - фикстуры

DUAL_WG = (
    "[Interface]\nPrivateKey = k=\nAddress = 10.29.8.2/32, fd29:8::2/128\nDNS = 10.29.8.1, fd29:8::1\nMTU = 1280\n\n"
    "[Peer]\nPublicKey = p=\nPresharedKey = s=\nEndpoint = de1.example:51443\nAllowedIPs = 10.29.8.0/24, fd00:30::/64, 198.18.0.0/15, ::/0\n"
)
DUAL_OVPN = "client\nremote de1.example 50443 udp4\nremote de1.example 50443 udp6\nremote 2a0c::a 443 tcp6\ndev tun\n"
HOSTS = ["ru2.example.com:6201", "2a0c::a"]
PROFILES = {
    "/x/antizapret-new-(h)-udp.ovpn": DUAL_OVPN,
    "/x/vpn-new-(h)-tcp.ovpn": DUAL_OVPN.replace("udp", "tcp"),
    "/x/antizapret-new-(h).ovpn": DUAL_OVPN,
    "/x/antizapret-new-(h)-wg.conf": DUAL_WG,
    "/x/vpn-new-(h)-wg.conf": DUAL_WG,
    "/x/antizapret-new-(h)-am.conf": DUAL_WG,
    "/x/antizapret2-new-(h)-am2.conf": DUAL_WG,
    "/x/vpn2-new-(h)-am2.conf": DUAL_WG,
    "awg3:new_az": DUAL_WG,
    "awg3:new_vpn": DUAL_WG,
}
IPV6 = re.compile(r"(?i)(?:udp|tcp)6\b|ipv6|::|\b[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){3,}")


def ipv6_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if IPV6.search(line)]


def deliver(path: str, enabled: bool) -> str:
    adapter = SimpleNamespace(
        read_profile_file=PROFILES.__getitem__,
        awg3_client_config=lambda record: PROFILES[f"awg3:{record}"],
        read_config_file=lambda _p: "new dual\n",
        get_antizapret_settings=lambda: {},
        get_ipv6_status=lambda: {"enabled": enabled},
    )
    return read_profile_file_for_delivery(adapter, path, HOSTS)


@pytest.mark.parametrize("path", PROFILES)
def test_dual_stack_off_gives_no_ipv6_and_on_brings_it_back(path):
    off = deliver(path, False)
    assert ipv6_lines(off) == []
    if path.endswith(".ovpn"):
        assert "remote ru2.example.com" in off
    else:
        assert "Address = 10.29.8.2/32\n" in off and "DNS = 10.29.8.1\n" in off
        assert "AllowedIPs = 10.29.8.0/24, 198.18.0.0/15\n" in off
        assert "PrivateKey = k=\n" in off and "PresharedKey = s=\n" in off
    assert ipv6_lines(deliver(path, True))


def test_wg_ipv4_only_keeps_plain_profile_and_drops_v6_only_lines():
    plain = "Address = 10.0.0.2/32\r\nDNS = 1.1.1.1\r\nEndpoint = h:51820\r\n"
    assert wg_ipv4_only(plain) == plain
    assert wg_ipv4_only("Address = 10.0.0.2/32\nDNS = fd29:7::1\nMTU = 1280") == "Address = 10.0.0.2/32\nMTU = 1280"


@pytest.mark.parametrize("record,mode", [("dev_az", "split"), ("dev_vpn", "full")])
def test_existing_dual_awg3_client_is_ipv4_only_after_switch_off(v6, store, record, mode):  # noqa: F811
    def config():
        return svc.get_client_config(record, endpoint_host="h", split_allowed_ips=["10.9.0.0/24"], store=store, run=FakeAwg())

    assert ipv6_lines(_make(store, record, mode)["config"])
    v6.setup.write_text("ENABLE_IPV6=n\nIPV6_MODE=c\nIPV6_PROFILE_DEFAULT=dual\n")
    assert ipv6_lines(config()) == []
    v6.setup.write_text("ENABLE_IPV6=y\nIPV6_MODE=c\nIPV6_PROFILE_DEFAULT=dual\n")
    assert ipv6_lines(config())
