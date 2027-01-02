"""Mini App: кто в сети на выбранных узлах и карточка RU-прокси."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppSetting, Node, NodeStatus
from app.routers.tg_mini import dashboard
from app.routers.tg_mini.helpers import _serialize_tg_node
from app.schemas import MonitoringNodeSummary, MonitoringOverview, OpenVpnClient, WireGuardPeer


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.add_all(
            [
                Node(id=1, name="de1.example.com", host="127.0.0.1", status=NodeStatus.online),
                Node(id=2, name="nl1.example.com", portal_label="LV1", host="192.0.2.2", status=NodeStatus.online),
                Node(
                    id=3, name="RU3_DE1", host="ru3.example.com", ipv4_address="192.0.2.3", node_kind="proxy", linked_vpn_node_id=1,
                    status=NodeStatus.online, ipv4_latency_ms=41.5, node_metadata=json.dumps({"relay_port_base": 6100}),
                ),
                AppSetting(key="node_watch:1", value=json.dumps({"at": time.time(), "relays": {"ru3": {"avg": 1.5, "max": 4, "last": 0}}})),
            ]
        )
        session.commit()
        yield session
    engine.dispose()


def _peer(name: str, node_id: int, age: int) -> WireGuardPeer:
    seen = (datetime.utcnow() - timedelta(seconds=age)).isoformat()
    return WireGuardPeer(interface="antizapret", public_key=f"{name}{node_id}", client_name=name, node_id=node_id, latest_handshake=seen)


@pytest.fixture()
def modes(monkeypatch):
    seen: list[str] = []
    vpn = OpenVpnClient(
        common_name="carol", real_address="", virtual_address="", bytes_received=1, bytes_sent=2, connected_since="", node_id=2
    )
    summary = {"status": "online", "active_services": 1, "total_services": 1}

    def build(_db, scope, *, ha_mode):
        assert scope == "all"
        seen.append(ha_mode)
        return MonitoringOverview(
            services=[], openvpn_clients=[vpn], timestamp=datetime.utcnow(),
            wireguard_peers=[_peer("dave", 2, 5)],
            amneziawg3_peers=[_peer("alice", 1, 5), _peer("bob", 1, 900), _peer("eve", 2, 5)],
            nodes_summary=[
                MonitoringNodeSummary(node_id=1, node_name="de1.example.com", server_ip="192.0.2.1", connected_openvpn=0, connected_wireguard=0, connected_amneziawg3=1, **summary),
                MonitoringNodeSummary(node_id=2, node_name="nl1.example.com", server_ip="192.0.2.2", connected_openvpn=1, connected_wireguard=1, connected_amneziawg3=1, **summary),
            ],
        )

    monkeypatch.setattr(dashboard, "_build_monitoring_overview", build)
    return seen


def _online(db, node_ids: str) -> dict[str, list[tuple[str, str]]]:
    data = dashboard.mini_dashboard(node_ids=node_ids, _=SimpleNamespace(), db=db)
    lists = {
        "openvpn": [(row["common_name"], row["node_name"]) for row in data["openvpn_clients"]],
        **{key: [(row["client_name"], row["node_name"]) for row in data[f"{key}_peers"]] for key in ("wireguard", "amneziawg3")},
    }
    assert {key: len(rows) for key, rows in lists.items()} == {key: data[f"connected_{key}"] for key in lists}
    return lists


def test_online_clients_of_one_several_and_all_nodes(db, modes):
    everyone = {"openvpn": [("carol", "LV1")], "wireguard": [("dave", "LV1")], "amneziawg3": [("alice", "DE1"), ("eve", "LV1")]}
    assert _online(db, "") == _online(db, "1,2") == everyone
    assert _online(db, "1") == {"openvpn": [], "wireguard": [], "amneziawg3": [("alice", "DE1")]}
    assert _online(db, "2") == {**everyone, "amneziawg3": [("eve", "LV1")]}
    assert modes == ["dedupe", "dedupe", "raw", "raw"]

    data = dashboard.mini_dashboard(node_ids="1", _=SimpleNamespace(), db=db)
    assert [(row["name"], row["online"]) for row in data["nodes"]] == [("DE1", 1), ("LV1", 3)]  # прокси в выборе нет
    assert (data["server_ip"], data["total_amneziawg3_peers"]) == ("192.0.2.1", 2)
    assert dashboard.mini_dashboard(node_ids="", _=SimpleNamespace(), db=db)["server_ip"] is None


def test_proxy_or_unknown_node_cannot_be_selected(db, modes):
    with pytest.raises(HTTPException) as error:
        dashboard.mini_dashboard(node_ids="3", _=SimpleNamespace(), db=db)
    assert error.value.status_code == 404


def test_proxy_card_has_everything_to_show(db):
    assert _serialize_tg_node(db.get(Node, 3), active_id=1, db=db)["proxy"] == {
        "addresses": ["ru3.example.com", "192.0.2.3"],
        "ports": "6100–6106",
        "target_name": "DE1",
        "latency_ms": 41.5,
        "loss": {"avg": 1.5, "max": 4, "last": 0},
    }
    db.get(Node, 3).node_metadata = json.dumps({"relay_port_base": None, "relay_ports": "443, 51900–51999"})
    assert _serialize_tg_node(db.get(Node, 3), active_id=1, db=db)["proxy"]["ports"] == "443, 51900–51999"
    assert _serialize_tg_node(db.get(Node, 1), active_id=1, db=db)["proxy"] is None
