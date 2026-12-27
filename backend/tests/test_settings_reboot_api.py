import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth import require_admin
from app.database import Base, get_db
from app.models import NodeStatus, User
from app.routers import settings_reboot as maintenance_router
from app.services import server_reboot as sr


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'reboot.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(sr, "SessionLocal", sessionmaker(bind=engine))
    sr.clear_all_for_tests()
    yield
    sr.clear_all_for_tests()
    engine.dispose()


def _admin():
    u = MagicMock(spec=User)
    u.username = "admin"
    u.id = 1
    return u


def _node(*, node_id=10, name="vpn-a", status=NodeStatus.online):
    node = MagicMock()
    node.id = node_id
    node.name = name
    node.status = status
    node.node_kind = "vpn"
    return node


def _db_with_node(node):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = node
    return db


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(maintenance_router.router, prefix="/api")
    app.dependency_overrides[require_admin] = _admin
    app.dependency_overrides[get_db] = lambda: MagicMock()
    with TestClient(app) as c:
        yield c


def test_schedule_rejects_bad_confirm(client):
    resp = client.post("/api/settings/reboot", json={"node_id": 1, "confirm": "reboot"})
    assert resp.status_code == 400
