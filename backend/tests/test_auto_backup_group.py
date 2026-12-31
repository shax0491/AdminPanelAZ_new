"""Архивы одного авто-бэкапа уходят в Telegram одним сообщением, сбойный узел честно отмечен."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppSetting, Node
from app.services import backup_scheduler, telegram, telegram_transport
from app.services import backup_telegram_privacy as privacy
from app.services.admin_notify import admin_notify_service
from app.services.app_setting_store import _get_setting


class _Features:
    def is_enabled(self, _name):
        return True


class _Manager:
    def __init__(self, archive: Path):
        self.archive = archive

    def create_backup(self, **_kwargs):
        return {"file_name": self.archive.name}

    def get_backup_path(self, _name):
        return self.archive


class _Adapter:
    def __init__(self, node: Node, root: Path):
        self.node, self.root = node, root

    def create_antizapret_backup(self):
        if self.node.name == "silent":
            raise RuntimeError("node down")
        name = f"backup-{self.node.id}.tar.gz"
        return {"archive_path": f"/node/{name}", "archive_name": name}

    @contextmanager
    def antizapret_backup_file(self, result):
        path = self.root / result["archive_name"]
        path.write_bytes(b"node" * 100)
        try:
            yield path
        finally:
            path.unlink()


@pytest.fixture()
def run(monkeypatch, tmp_path):
    """Запускает авто-бэкап с узлами ``(имя, подпись)``; возвращает запросы к Bot API, ошибку и уведомления."""

    def _run(nodes, *, password=None, reply=None, chats=("101",)):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine)
        db = factory()
        for key, value in {
            "backup_auto_enabled": "true",
            "backup_telegram_enabled": "true",
            "backup_awg2_enabled": "false",
            "backup_awg3_enabled": "false",
            "telegram_bot_token": "tok",
        }.items():
            db.add(AppSetting(key=key, value=value))
        for name, label in nodes:
            db.add(Node(name=name, portal_label=label, host="127.0.0.1", node_kind="vpn"))
        db.commit()
        db.close()

        panel = tmp_path / "panel.tar.gz"
        panel.write_bytes(b"panel" * 100)
        calls: list[dict] = []

        def post(_token, method, *, data, files, **_kwargs):
            assert telegram_transport._encode("1:a", method, data=data, files=files).content  # тело собирается
            calls.append(
                {
                    "method": method,
                    "chat": data["chat_id"],
                    "media": json.loads(data["media"]) if "media" in data else None,
                    "caption": data.get("caption"),
                    "files": {key: part[0] for key, part in files.items()},
                }
            )
            return reply or {"ok": True}

        notices: list[dict] = []
        monkeypatch.setattr(telegram.telegram_transport, "bot_api_post_sync", post)
        monkeypatch.setattr(telegram, "_outbound_enabled", lambda: True)
        monkeypatch.setattr(backup_scheduler, "SessionLocal", factory)
        monkeypatch.setattr(backup_scheduler, "BackupManager", lambda **_kw: _Manager(panel))
        monkeypatch.setattr(backup_scheduler, "collect_backup_config_contents", lambda *_a: None)
        monkeypatch.setattr(backup_scheduler, "get_adapter_for_node", lambda node: _Adapter(node, tmp_path))
        monkeypatch.setattr(backup_scheduler, "get_setting_chat_ids", lambda _get: list(chats))
        monkeypatch.setattr(backup_scheduler, "_is_backups_enabled", lambda: True)
        monkeypatch.setattr(backup_scheduler, "get_feature_service", _Features)
        monkeypatch.setattr(privacy, "get_backup_password", lambda _db: password)
        monkeypatch.setattr(admin_notify_service, "send_settings_change", lambda _db, **kw: notices.append(kw))
        backup_scheduler._run_auto_backup_once(
            app_root=tmp_path,
            backup_root=tmp_path / "backups",
            db_path=tmp_path / "panel.db",
            env_path=tmp_path / ".env",
            cidr_db_path=None,
        )
        assert not list(tmp_path.glob("backup-*.tar.gz"))  # копии архивов узлов убраны
        with factory() as check:
            return calls, _get_setting(check, backup_scheduler._LAST_ERROR_KEY, ""), notices

    return _run


def test_one_run_is_one_message_with_caption_on_the_last_file(run):
    calls, error, notices = run([("de1.example.com", None), ("nl1.example.com", "LV1")])

    assert [call["method"] for call in calls] == ["sendMediaGroup"]
    media = calls[0]["media"]
    assert [item["type"] for item in media] == ["document"] * 3
    assert [item["media"] for item in media] == [f"attach://{key}" for key in calls[0]["files"]]
    assert list(calls[0]["files"].values()) == ["panel.tar.gz", "backup-1.tar.gz", "backup-2.tar.gz"]
    assert ["caption" in item for item in media] == [False, False, True]
    caption = media[-1]["caption"]
    assert "✅ Панель: 500" in caption and "✅ DE1: 400" in caption and "✅ LV1: 400" in caption
    assert "NL1" not in caption and "example.com" not in caption
    assert (error, notices) == ("", [])


def test_silent_node_is_marked_and_the_rest_still_goes_as_a_group(run):
    calls, error, notices = run([("de1", None), ("silent", "LV1"), ("de4", None)])

    assert len(calls) == 1 and len(calls[0]["media"]) == 3
    assert "⚠️ LV1: архив не собран" in calls[0]["media"][-1]["caption"]
    assert "LV1" in error and "node down" in error
    assert [n["settings_key"] for n in notices] == ["settings_backup_incomplete"]


def test_more_than_ten_files_are_split_and_captioned_once(run):
    calls, _, _ = run([(f"n{i}", None) for i in range(12)])

    assert [len(call["files"]) for call in calls] == [10, 3]
    assert [item for item in calls[0]["media"] if "caption" in item] == []
    assert "✅ n11" in calls[1]["media"][-1]["caption"]


def test_eleventh_file_goes_as_a_plain_document_with_the_caption(run):
    calls, _, _ = run([(f"n{i}", None) for i in range(10)])

    assert [call["method"] for call in calls] == ["sendMediaGroup", "sendDocument"]
    assert "✅ Панель" in calls[1]["caption"]


def test_group_never_exceeds_the_request_limit(run, monkeypatch):
    monkeypatch.setattr(privacy, "TELEGRAM_UPLOAD_LIMIT_BYTES", 64 * 1024 + 900)
    calls, error, _ = run([("a", None), ("b", None), ("c", None)])

    assert [list(call["files"].values()) for call in calls] == [
        ["panel.tar.gz", "backup-1.tar.gz"],
        ["backup-2.tar.gz", "backup-3.tar.gz"],
    ]
    assert error == ""


def test_every_chat_gets_its_own_single_message_and_refusal_is_recorded(run):
    calls, error, notices = run([("a", None)], reply={"ok": False, "description": "chat not found"}, chats=("1", "2"))

    assert [(call["method"], call["chat"]) for call in calls] == [("sendMediaGroup", "1"), ("sendMediaGroup", "2")]
    assert "чатов с ошибкой отправки — 2" in error
    assert [n["settings_key"] for n in notices] == ["settings_backup_telegram_failed"]


def test_long_caption_is_shortened_not_cut_inside_a_tag():
    message = backup_scheduler.AutoBackupMessage()
    message.failed = [(f"узел {i} <{'x' * 40}>", "архив не собран") for i in range(30)]
    caption = message.caption([], "сегодня")

    assert len(caption) <= 1000 and "Не собрано: 30" in caption


def test_node_label_prefers_the_panel_label():
    assert Node(name="nl1.example.com", portal_label=" LV1 ").label == "LV1"
    assert Node(name="nl1.example.com").label == "NL1"
    assert Node(name="RU1_DE2").label == "RU1_DE2"
