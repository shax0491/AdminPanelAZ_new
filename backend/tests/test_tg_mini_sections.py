"""Разделы Telegram Mini App: что скрыто сразу, что сохраняется, кому это видно."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import UserRole
from app.routers import subscriptions
from app.routers.settings_telegram import get_tg_mini_sections, put_tg_mini_sections
from app.routers.tg_mini import settings as mini
from app.services import tg_mini_sections as service


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def test_four_sections_are_hidden_until_the_admin_decides(db):
    assert service.hidden_sections(db) == ["clients", "requests", "unlock-codes", "cidr"]
    assert next(item for item in service.payload(db)["sections"] if item["key"] == "subscriptions")["visible"] is True
    service.save_hidden(db, [])
    assert service.hidden_sections(db) == []  # «показать всё» не превращается обратно в набор по умолчанию
    service.save_hidden(db, ["cidr", "settings", "x"])
    assert service.hidden_sections(db) == ["cidr"]  # настройки скрыть нельзя: вернуть было бы нечем


def test_mini_app_gets_the_list_only_for_an_admin(db, monkeypatch):
    monkeypatch.setattr(mini, "get_active_adapter", lambda _: SimpleNamespace(get_server_ip=lambda: ""))
    monkeypatch.setattr(mini, "resolve_effective_visible_vpn_profiles", lambda *_: {})
    monkeypatch.setattr(mini, "effective_user_timezone", lambda _: None)
    for role, expected in ((UserRole.admin, list(service.DEFAULT_HIDDEN)), (UserRole.user, [])):
        user = SimpleNamespace(id=1, username="u", role=role, theme="dark", can_manage_configs=False)
        assert mini.mini_settings(db, user)["hidden_sections"] == expected


def test_mini_app_token_opens_the_new_endpoints():
    managed = [route.endpoint for route in subscriptions.router.routes]
    assert len(managed) == 8
    for endpoint in (*managed, get_tg_mini_sections, put_tg_mini_sections):
        assert getattr(endpoint, "_tg_mini_token_allowed", False), endpoint.__name__
