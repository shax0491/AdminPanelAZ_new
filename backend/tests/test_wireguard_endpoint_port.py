from app.services.wireguard_endpoint import apply_wireguard_endpoint_host as apply


def test_port_from_first_remote_overrides_profile_port():
    assert apply("[Peer]\nEndpoint = de2.x:51908\n", "ru2.x", "6201") == "[Peer]\nEndpoint = ru2.x:6201\n"


def test_without_port_profile_port_is_kept():
    assert apply("[Peer]\nEndpoint = de2.x:51908\n", "ru2.x") == "[Peer]\nEndpoint = ru2.x:51908\n"
