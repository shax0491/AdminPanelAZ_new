"""AntiZapret backups of a remote node reach Telegram: the archive is fetched from the node first."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppSetting
from app.routers import backups as backups_router
from app.services import backup_scheduler
from app.services.node_adapter import LocalNodeAdapter, RemoteNodeAdapter

NODE_ONLY_PATH = "/nonexistent-node-dir/antizapret/backup-node-1.tar.gz"
ARCHIVE_BYTES = b"az-archive-from-node"


class FakeRemoteAdapter(RemoteNodeAdapter):
    def __init__(self, *, with_name: bool = True):
        self.downloads: list[str] = []
        self._with_name = with_name

    def create_antizapret_backup(self) -> dict[str, str]:
        if not self._with_name:
            return {"archive_path": NODE_ONLY_PATH}
        return {"archive_path": NODE_ONLY_PATH, "archive_name": "backup-node-1.tar.gz"}

    def download_antizapret_backup(self, archive_name: str) -> bytes:
        self.downloads.append(archive_name)
        return ARCHIVE_BYTES


class FakeManager:
    def __init__(self, panel_archive: Path):
        self._panel_archive = panel_archive

    def create_backup(self, **_kwargs):
        return {"file_name": self._panel_archive.name}

    def get_backup_path(self, _name):
        return self._panel_archive


@pytest.fixture()
def sent(monkeypatch):
    calls: list[dict] = []

    def fake_send(token, chat_id, file_path, *, caption="", run_async=True, filename=None):
        path = Path(file_path)
        calls.append(
            {
                "chat_id": chat_id,
                "path": path,
                "exists": path.is_file(),
                "data": path.read_bytes() if path.is_file() else None,
                "filename": filename,
                "caption": caption,
            }
        )
        return True

    monkeypatch.setattr(backups_router, "send_tg_document", fake_send)
    monkeypatch.setattr(backup_scheduler, "send_tg_document", fake_send)
    return calls


@pytest.fixture()
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()


def _az_calls(calls):
    return [c for c in calls if "AntiZapret" in c["caption"]]


def test_local_adapter_uses_the_archive_in_place(tmp_path):
    archive = tmp_path / "backup-local.tar.gz"
    archive.write_bytes(b"local")
    adapter = LocalNodeAdapter.__new__(LocalNodeAdapter)

    with adapter.antizapret_backup_file({"archive_path": str(archive), "archive_name": archive.name}) as path:
        assert path == archive

    assert archive.read_bytes() == b"local"
