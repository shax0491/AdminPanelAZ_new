"""Ошибки узла в /awg2/* и /client-access/openvpn/disconnect не превращаются в 500.

Адаптер бросает типизированные HTTPException из node_link_errors (502/503/504/401 +
detail={code,message,hint}); catch-all в роутере раньше заворачивал их в 500 со
строкой "504: {...}", и фронт терял код ошибки.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.database import get_db
from app.routers import awg2, client_access


def _client(router_module) -> TestClient:
    app = FastAPI()
    app.include_router(router_module.router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    return TestClient(app)


def _node():
    return SimpleNamespace(id=1, name="primary", host="10.0.0.2")


@pytest.mark.parametrize(
    ("status_code", "code"),
    [(504, "node_timeout"), (503, "node_busy"), (502, "node_unreachable"), (401, "node_auth")],
)
def test_openvpn_disconnect_passes_node_error(monkeypatch, status_code, code):
    def _boom(*args, **kwargs):
        raise HTTPException(status_code=status_code, detail={"code": code, "message": "m", "hint": "h"})

    monkeypatch.setattr(client_access, "get_active_node", lambda db: _node())
    monkeypatch.setattr(client_access, "apply_openvpn_disconnect_on_node", _boom)

    response = _client(client_access).post(
        "/api/client-access/openvpn/disconnect", json={"client_name": "ivan"}
    )

    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code
