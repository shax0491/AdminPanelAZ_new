from app.services.wireguard_endpoint import apply_first_remote_endpoint as apply

CONF = "[Peer]\nEndpoint = de2.example:{}\n"


def test_relay_port_is_computed_from_native_port():
    assert apply(CONF.format(51443), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:6203\n"
    assert apply(CONF.format(53080), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:6204\n"
    assert apply(CONF.format(51821), "ru2.example:6501") == "[Peer]\nEndpoint = ru2.example:6506\n"


def test_unmapped_port_is_kept():
    assert apply(CONF.format(51700), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:51700\n"


def test_direct_host_keeps_native_port():
    assert apply(CONF.format(51443), "203.0.113.18") == "[Peer]\nEndpoint = 203.0.113.18:51443\n"
    assert apply(CONF.format(51443), "de2.example") == "[Peer]\nEndpoint = de2.example:51443\n"


def test_awg3_client_port_goes_to_relay_listen_port():
    assert apply(CONF.format(51987), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:6206\n"
    assert apply(CONF.format(51987), "203.0.113.18") == "[Peer]\nEndpoint = 203.0.113.18:51987\n"


def test_alt_address_only_for_matching_client_suffix():
    from app.services.openvpn_remote_hosts import hosts_for_client, normalize_hosts, plain_hosts

    hosts = normalize_hosts(["ru2.example:6100", "_2=77.1.2.3:6500"])
    assert hosts_for_client(hosts, "AT_Keenetic_HM_2") == ["77.1.2.3:6500"]
    assert hosts_for_client(hosts, "AT_Keenetic_HM") == ["ru2.example:6100"]
    assert hosts_for_client(hosts, "AT_Keenetic_HM_22") == ["ru2.example:6100"]
    assert hosts_for_client(hosts, "antizapret-AT_Keenetic_HM_2-(1.2.3.4)-udp") == ["77.1.2.3:6500"]
    assert plain_hosts(hosts) == ["ru2.example:6100"]
    assert apply(CONF.format(51987), hosts_for_client(hosts, "AT_Keenetic_HM_2")[0]) == "[Peer]\nEndpoint = 77.1.2.3:6506\n"


def test_openvpn_native_hosts_do_not_inherit_relay_port():
    from app.services.openvpn_remote_hosts import apply_openvpn_remote_hosts

    src = "remote ru2.x.ru 6201 udp4\nremote de2.x.ru 50443 udp4\nremote de2.x.ru 504 udp4\n"
    out = apply_openvpn_remote_hosts(src, ["ru2.x.ru:6201", "de2.x.ru"])
    assert "remote de2.x.ru 6201" not in out
    assert "remote ru2.x.ru 6201 udp4" in out and "remote de2.x.ru 50443 udp4" in out
