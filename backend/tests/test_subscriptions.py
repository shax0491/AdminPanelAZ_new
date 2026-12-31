"""Подписки AZ Client: выдача по токену, адреса реле, ETag, перевыпуск, проверка маршрута, обновление старой базы."""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database
from app.auth import require_admin
from app.database import Base, get_db
from app.main import app
from app.models import Node, NodeStatus, Subscription, SubscriptionItem, User, UserRole, VpnConfig, VpnType
from app.services import subscriptions as service

AWG = "[Interface]\nPrivateKey = K{0}\nAddress = 10.0.0.2/32\n[Peer]\nPublicKey = P\nAllowedIPs = 10.0.0.0/8\nEndpoint = node{0}.example:{1}\n"


class FakeAdapter:
    def __init__(self, node_id: int):
        self.node_id = node_id

    def get_profile_files_batch(self, clients):
        out = {}
        for name, vpn_type in clients:
            assert vpn_type == VpnType.wireguard
            out[f"{name}\x1e{vpn_type.value}"] = [
                {"path": f"/c/{proto}/{route}/{route}-{name}-(1.2.3.4){tail}", "protocol": proto, "variant": route}
                for proto, tail in (("wireguard", "-wg.conf"), ("amneziawg", "-am.conf"))
                for route in ("antizapret", "vpn")
            ]
        return out

    def read_profile_file(self, path):
        return AWG.format(self.node_id, 52443 if "antizapret" in path else 52080)

    def awg3_list_clients(self):
        return [{"name": "ivan_az", "mode": "split"}, {"name": "ivan_vpn", "mode": "full"}]

    def awg3_client_config(self, record):
        return AWG.format(self.node_id, 51905)

    def get_ipv6_status(self):
        return {"enabled": True}


@pytest.fixture()
def world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    with make() as db:
        db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, is_active=True))
        for node_id, name, base in ((1, "DE1", 6100), (2, "LV1", 6400)):
            db.add(
                Node(
                    id=node_id,
                    name=name,
                    host="127.0.0.1",
                    status=NodeStatus.online,
                    openvpn_remote_hosts=json.dumps([f"ru2.example:{base}", f"ru3.example:{base}", f"node{node_id}.example"]),
                )
            )
        db.flush()
        db.add(VpnConfig(id=10, node_id=1, client_name="ivan", vpn_type=VpnType.amneziawg3, owner_id=1))
        db.add(VpnConfig(id=20, node_id=2, client_name="ivan", vpn_type=VpnType.wireguard, owner_id=1))
        db.commit()

    def override_db():
        with make() as db:
            yield db

    state = SimpleNamespace(make=make, enabled=True, down=set())

    def adapter_for(node):
        if node.id in state.down:
            raise OSError("node is down")
        return FakeAdapter(node.id)

    monkeypatch.setattr(service, "get_adapter_for_node", adapter_for)
    toggles = SimpleNamespace(is_enabled=lambda key: state.enabled if key == service.MODULE else True)
    monkeypatch.setattr(service, "get_feature_service", lambda: toggles)
    monkeypatch.setattr("app.routers.subscriptions.get_feature_service", lambda: toggles)
    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: toggles)
    monkeypatch.setattr("app.services.portal_host_gate.get_cached_portal_domain", lambda: "")
    # белый список адресов панели на /sub/ не распространяется: до проверки такой запрос не доходит
    monkeypatch.setattr("app.main._ip_restriction_verdict", lambda ip, path, **k: None if path.startswith("/api/") else "hard_deny")
    monkeypatch.setattr(service, "default_base_url", lambda db: "https://sub.example.com")
    monkeypatch.setattr(service, "subscription_rate_limit_service", service.SubscriptionRateLimitService())
    service._manifest_cache.clear()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    state.http = TestClient(app, base_url="http://testserver")
    try:
        yield state
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(require_admin, None)
        engine.dispose()


ITEMS = [{"config_id": 10, "kind": "amneziawg3:antizapret"}, {"config_id": 20, "kind": "amneziawg:vpn"}]


def _create(world, **extra) -> dict:
    response = world.http.post("/api/subscriptions", json={"name": "Андрей — Fold", "items": ITEMS, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _path(sub: dict) -> str:
    assert sub["url"].startswith("https://sub.example.com/sub/")
    return sub["url"].removeprefix("https://sub.example.com")


def test_manifest_has_own_relay_ports_for_every_node(world):
    response = world.http.get(_path(_create(world)))
    assert response.status_code == 200
    data = response.json()
    assert (data["format"], data["version"], data["title"]) == ("az-subscription", 1, "Андрей — Fold")
    first, second = data["profiles"]
    assert (first["id"], first["name"], first["country"], first["route"]) == ("10-amneziawg3-antizapret", "DE1 AWG 3.1 AZ", "DE", "split")
    # AWG 3: любой клиентский порт 519xx реле принимает на базе + 6; напрямую порт остаётся своим
    assert "Endpoint = ru2.example:6106\n" in first["config"]
    assert first["spare"] == ["ru3.example:6106", "node1.example:51905"]
    # AWG 1.5, полный VPN: порт 52080 узла — это 51080, на реле база + 2
    assert "Endpoint = ru2.example:6402\n" in second["config"]
    assert second["spare"] == ["ru3.example:6402", "node2.example:52080"]
    assert second["country"] == "LV"


def test_headers_etag_and_privacy(world):
    path = _path(_create(world, expires_at="2030-01-01T00:00:00Z"))
    first = world.http.get(path)
    assert first.headers["profile-title"].startswith("base64:")
    assert first.headers["profile-update-interval"] == "12"
    assert first.headers["subscription-userinfo"].endswith("; expire=1893456000")
    assert "noindex" in first.headers["x-robots-tag"]
    assert "private" in first.headers["cache-control"]
    again = world.http.get(path, headers={"If-None-Match": "W/" + first.headers["etag"]})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == first.headers["etag"]
    with world.make() as db:  # сам токен в базе открыто не лежит
        row = db.query(Subscription).one()
        assert path.rsplit("/", 1)[1] not in (row.token_hash, row.token_encrypted)
        assert len(path.rsplit("/", 1)[1]) == 43


def test_silent_node_is_reported_not_dropped(world):
    path = _path(_create(world))
    world.down = {2}
    data = world.http.get(path).json()
    assert [p["id"] for p in data["profiles"]] == ["10-amneziawg3-antizapret"]
    assert data["unavailable"] == ["20-amneziawg-vpn"]
    world.down = set()
    assert world.http.get(path).json()["unavailable"] == []  # неполный ответ не кэшируется


def test_rotate_disable_expire_and_module_off(world):
    sub = _create(world)
    old = _path(sub)
    new = _path(world.http.post(f"/api/subscriptions/{sub['id']}/rotate").json())
    assert new != old
    assert world.http.get(old).status_code == 404
    assert world.http.get(new).status_code == 200
    url = f"/api/subscriptions/{sub['id']}"
    assert world.http.patch(url, json={"enabled": False}).json()["state"] == "disabled"
    assert world.http.get(new).status_code == 403
    world.http.patch(url, json={"enabled": True, "expires_at": "2020-01-01T00:00:00Z"})
    assert "истёк" in world.http.get(new).json()["detail"]
    assert world.http.patch(url, json={"expires_at": None}).json()["state"] == "active"
    world.enabled = False
    assert world.http.get(new).status_code == 404
    assert world.http.get("/sub/ping").status_code == 404
    assert world.http.get("/api/subscriptions").status_code == 403


def test_deleted_client_leaves_the_subscription(world):
    path = _path(_create(world))
    with world.make() as db:
        db.query(SubscriptionItem).filter(SubscriptionItem.config_id == 20).delete()  # то же делает ON DELETE CASCADE
        db.delete(db.get(VpnConfig, 20))
        db.commit()
    service._manifest_cache.clear()
    data = world.http.get(path).json()
    assert len(data["profiles"]) == 1 and data["unavailable"] == []


def test_rate_limit_and_bad_tokens(world):
    codes = [world.http.get("/sub/" + "x" * 43).status_code for _ in range(31)]
    assert codes[:30] == [404] * 30 and codes[30] == 429


def test_items_are_validated_and_qr_preview_work(world):
    bad = {"name": "x", "items": [{"config_id": 10, "kind": "openvpn:vpn"}]}
    assert world.http.post("/api/subscriptions", json=bad).status_code == 400
    assert world.http.post("/api/subscriptions", json={"name": "  "}).status_code == 422
    sub = _create(world)
    qr = world.http.get(f"/api/subscriptions/{sub['id']}/qr")
    assert qr.content.startswith(b"\x89PNG") and qr.headers["cache-control"] == "no-store"
    preview = world.http.get(f"/api/subscriptions/{sub['id']}/preview")
    assert len(preview.json()["profiles"]) == 2 and "PrivateKey" not in preview.text
    assert world.http.delete(f"/api/subscriptions/{sub['id']}").status_code == 204
    assert world.http.get("/api/subscriptions").json() == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("sub.example.com", "https://sub.example.com"), ("https://a.b:8443/", "https://a.b:8443"), ("", ""), ("http://127.0.0.1:8080", "http://127.0.0.1:8080")],
)
def test_base_url_is_normalized(raw, expected):
    assert service.normalize_base_url(raw) == expected


@pytest.mark.parametrize("raw", ["http://sub.example.com", "https://a.b/path", "https://u:p@a.b", "https://a.b?x=1", "ftp://a.b", "https://a b"])
def test_unsafe_base_url_is_refused(raw):
    with pytest.raises(Exception, match="400"):
        service.normalize_base_url(raw)


def _reply(status=200, headers=None, **kwargs):
    return lambda *a, **k: httpx.Response(status, headers=headers, request=httpx.Request("GET", "https://x"), **kwargs)


def _boom(exc):
    def raiser(*a, **k):
        raise exc

    return raiser


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        (_reply(json={"service": "az-subscription"}, headers={"X-AZ-Sub-Route": "1"}), "ready"),
        (_reply(json={"service": "az-subscription"}), "no_route"),
        (_reply(status=401), "auth"),
        (_reply(status=403), "blocked"),
        (_reply(status=404), "no_route"),
        (_reply(text="<html>"), "no_route"),
        (_reply(json=[1]), "no_route"),
        (_boom(httpx.ConnectError("x")), "unreachable"),
        (_boom(httpx.ReadTimeout("x")), "unreachable"),
    ],
)
def test_route_probe_states(monkeypatch, reply, state):
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(behind_nginx=True))
    monkeypatch.setattr(service.httpx, "get", reply)
    assert service.probe_route("https://sub.example.com")[0] == state


def test_settings_status_counts_checks_and_shows_the_command(world, monkeypatch):
    monkeypatch.setattr(service, "probe_route", lambda base: ("no_route", "нет маршрута"))
    first = world.http.post("/api/settings/subscriptions/check").json()
    assert first["check"]["ok"] is False and first["check"]["count"] == 1
    assert first["install_command"].endswith("nginx-setup-sub.sh sub.example.com")
    monkeypatch.setattr(service, "probe_route", lambda base: ("ready", "ок"))
    assert world.http.post("/api/settings/subscriptions/check").json()["check"]["count"] == 2
    # новый адрес ещё не проверен: прежний зелёный статус к нему не относится
    saved = world.http.put("/api/settings/subscriptions", json={"base_url": "https://new.example.com", "update_hours": 6}).json()
    assert saved["check"] is None and saved["update_hours"] == 6
    world.enabled = False  # настройки доступны и при выключенном модуле: иначе его не включить
    assert world.http.get("/api/settings/subscriptions").json()["enabled"] is False


def test_old_database_gets_the_tables_and_keeps_clients(tmp_path, monkeypatch):
    path = tmp_path / "panel.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, is_active=True))
        db.add(Node(id=1, name="DE1", host="127.0.0.1"))
        db.flush()
        db.add(VpnConfig(node_id=1, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=1))
        db.commit()
    with sqlite3.connect(path) as raw:  # база версии без подписок
        raw.execute("DROP TABLE subscription_items")
        raw.execute("DROP TABLE subscriptions")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr("os.fchmod", lambda *a: None, raising=False)  # на Windows её нет
    for _ in range(2):  # как при каждом запуске панели; повтор ничего не ломает
        Base.metadata.create_all(bind=engine)
        database.run_db_migrations()
    with sqlite3.connect(path) as raw:
        tables = {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"subscriptions", "subscription_items"} <= tables
        assert raw.execute("SELECT client_name FROM vpn_configs").fetchall() == [("ivan",)]
    engine.dispose()
