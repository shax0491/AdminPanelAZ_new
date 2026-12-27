"""Old (<=2.26) UI calls routes removed in 2.27.0: answer 410 with a hint, not bare 'Not Found'."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.database import get_db


def _app(prefix: str, *, authed: bool) -> TestClient:
    from app.routers import legacy_gone

    app = FastAPI()
    app.include_router(legacy_gone.configs_router, prefix=prefix)
    app.include_router(legacy_gone.public_router, prefix=prefix)
    app.dependency_overrides[get_db] = lambda: pytest.fail("legacy stubs must not touch the DB")
    if authed:
        app.dependency_overrides[get_current_user] = lambda: MagicMock()
    return TestClient(app)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/configs/5/download"),
        ("GET", "/configs/5/qr"),
        ("GET", "/public/qr-download/tok"),
        ("POST", "/public/qr-download/tok"),
    ],
)
def test_stubs_are_mounted_in_main_app_under_runtime_prefix(method, path):
    from starlette.routing import Match

    from app.main import _API_PREFIX, app

    scope = {"type": "http", "method": method, "path": f"{_API_PREFIX}{path}", "root_path": "", "headers": []}
    assert any(route.matches(scope)[0] == Match.FULL for route in app.router.routes)
