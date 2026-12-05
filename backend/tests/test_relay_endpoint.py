from app.services.wireguard_endpoint import apply_first_remote_endpoint as apply

CONF = "[Peer]\nEndpoint = de2.example:{}\n"


def test_relay_port_is_computed_from_native_port():
    assert apply(CONF.format(51443), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:6203\n"
    assert apply(CONF.format(53080), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:6204\n"
    assert apply(CONF.format(51821), "ru2.example:6501") == "[Peer]\nEndpoint = ru2.example:6506\n"


def test_unmapped_port_kept_for_awg3():
    assert apply(CONF.format(51912), "ru2.example:6201") == "[Peer]\nEndpoint = ru2.example:51912\n"


def test_direct_host_keeps_native_port():
    assert apply(CONF.format(51443), "203.0.113.18") == "[Peer]\nEndpoint = 203.0.113.18:51443\n"
    assert apply(CONF.format(51443), "de2.example") == "[Peer]\nEndpoint = de2.example:51443\n"
