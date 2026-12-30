"""Сторожа узлов: чтение событий на узле, доставка карточек панелью, реле в сводке NOC."""

from __future__ import annotations

import json
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services import admin_notify, node_watch
from app.services.noc_report import _relay_lines


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def spool(tmp_path, monkeypatch):
    monkeypatch.setattr(node_watch, "SPOOL", tmp_path / "az" / "events.jsonl")
    monkeypatch.setattr(node_watch, "PANEL_CONF", tmp_path / "panel.conf")
    monkeypatch.setattr(node_watch, "RELAY_LOG", tmp_path / "relay.log")
    return node_watch.SPOOL


def _event(event_id, **extra):
    return {"id": event_id, "t": time.time(), "kind": "relay", "level": "crit", "what": "реле ru3", "value": "34%", **extra}


def test_node_returns_only_new_events_and_saves_thresholds(spool):
    assert node_watch.read_node_watch(0, {})["events"] == []
    assert not node_watch.PANEL_CONF.exists()  # сторожей нет - на узле ничего не создаём

    spool.parent.mkdir()
    spool.write_text(f"{json.dumps(_event(5))}\nмусор\n{json.dumps(_event(7))}\n", encoding="utf-8")
    data = node_watch.read_node_watch(5, {"disk_max": 90, "relay_loss_max": 0, "x; rm -rf /": 1})

    assert [event["id"] for event in data["events"]] == [7] and data["last_id"] == 7
    conf = node_watch.PANEL_CONF.read_text(encoding="utf-8").splitlines()[1:]
    assert conf == ["LOSS_MAX=1", "DISK_MAX=90", "CERT_DAYS=14"]


def test_relay_loss_is_counted_for_the_last_day():
    log = "2026-12-29 10:00:00 ru3 потери=100%\n2026-12-30 10:00:00 ru3 потери=0%\n2026-12-30 10:05:00 ru3 потери=5%\nобрыв"
    assert node_watch.read_relay_loss(log, datetime(2026, 12, 30, 12)) == {"ru3": {"avg": 2.5, "max": 5, "last": 5}}


def test_events_are_delivered_once_and_old_ones_dropped(db, monkeypatch):
    sent = []
    monkeypatch.setattr(admin_notify.admin_notify_service, "send", lambda _db, event, **kw: sent.append((event, kw)))
    seen = []

    class Adapter:
        def get_node_watch(self, after, limits):
            seen.append(after)
            events = [_event(1, t=0), _event(2), _event(3, kind="новый вид")]
            return {"events": [e for e in events if e["id"] > after], "last_id": 3, "relays": {"ru3": {"avg": 0}}}

    monkeypatch.setattr("app.services.node_manager.get_adapter_for_node", lambda _node: Adapter())
    node = SimpleNamespace(id=1, name="de1.example.com", node_kind="vpn")
    node_watch.collect_node_watch(db, node)
    node_watch.collect_node_watch(db, node)

    assert seen == [0, 3]
    assert [event for event, _ in sent] == ["node_relay_loss", "node_service"]
    assert node_watch.relay_loss_by_node(db, 1) == {"ru3": {"avg": 0}}


def test_alert_card_has_what_where_value_and_event_time():
    text = admin_notify.admin_notify_service._build_text(
        "node_relay_loss", None, "реле <ru3>", "crit", None, "34% (порог 20%)", "1767110400",
        client_timezone="Europe/Moscow", node_name="de1.example.com",
    )
    assert text.splitlines() == [
        "🔴 <b>Потери через реле</b>",
        "<b>Что:</b> реле &lt;ru3&gt;",
        "<b>Где:</b> DE1",
        "<b>Значение:</b> 34% (порог 20%)",
        "<b>Время:</b> 2025-12-30 19:00 MSK",
    ]


def test_relays_collapse_to_one_line_until_something_happens():
    quiet = {"name": "RU3_DE1", "status": "online", "relay_loss": {"avg": 0.1, "max": 4}}
    assert _relay_lines([quiet, quiet]) == ["🟢 Реле: <b>2/2</b> online · потерь нет"]
    lossy = {"name": "RU2_DE2", "status": "online", "relay_loss": {"avg": 3.2, "max": 40}}
    offline = {"name": "RU1_DE2", "status": "offline"}
    assert _relay_lines([offline, lossy, quiet]) == [
        "🔴 Реле: <b>2/3</b> online · есть потери",
        "🔴 RU1_DE2 · офлайн",
        "🟡 RU2_DE2 · потери 3% (макс. 40%)",
    ]
