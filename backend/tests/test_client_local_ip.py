from types import SimpleNamespace

from app.services.client_local_ip import load_openvpn_local_ip_map, load_wireguard_local_ip_map

_CONF = "# Client = AT_Cudy_Travell\n[Peer]\nPublicKey = k\nAllowedIPs = {ip}/32\n"


class _Adapter:
    def read_wireguard_server_config(self, interface):
        return _CONF.format(ip="10.29.8.6" if interface == "antizapret" else "10.28.8.6")

    def parse_wireguard_status(self):
        # live dump carries other peers under the same name: must not leak into the card
        return [
            SimpleNamespace(client_name="AT_Cudy_Travell", allowed_ips="10.29.8.4/32"),
            SimpleNamespace(client_name="AT_Cudy_Travell", allowed_ips="10.28.8.10/32"),
            SimpleNamespace(client_name="only_live", allowed_ips="10.29.8.99/32"),
        ]


def test_conf_ips_win_over_live_dump():
    result = load_wireguard_local_ip_map(_Adapter())
    assert result["at_cudy_travell"] == "10.29.8.6, 10.28.8.6"
    assert result["only_live"] == "10.29.8.99"


def test_openvpn_history_matches_name_case_and_skips_wireguard():
    from datetime import datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import TrafficSessionState

    engine = create_engine("sqlite://")
    TrafficSessionState.__table__.create(engine)
    rows = [
        ("vpn-udp", "AT_Phone", "10.28.0.3", 1),
        ("antizapret-awg3", "AT_Phone", "10.9.0.5/32", 2),
        ("antizapret-wg", "AT_Router", "10.29.8.18/32", 3),
    ]
    with Session(engine) as db:
        for profile, name, address, day in rows:
            db.add(
                TrafficSessionState(
                    node_id=9,
                    session_key=f"{profile}:{name}",
                    profile=profile,
                    common_name=name,
                    virtual_address=address,
                    connected_since_ts=0,
                    last_bytes_received=0,
                    last_bytes_sent=0,
                    is_active=False,
                    last_seen_at=datetime(2026, 1, day),
                )
            )
        db.commit()
        adapter = SimpleNamespace(get_openvpn_status_snapshot=lambda: ([], "status"))
        result = load_openvpn_local_ip_map(adapter, db, node_id=9, client_names={"at_phone", "at_router"})

    assert result == {"at_phone": "10.28.0.3"}
