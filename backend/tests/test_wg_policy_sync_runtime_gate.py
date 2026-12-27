"""WG policy sync worker runtime gate for the wg_policy_sync toggle."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import app.services.wg_policy_sync_worker as worker


class SimpleEnabled:
    def __init__(self, enabled: bool):
        self._enabled = enabled

    def is_enabled(self, key: str) -> bool:
        assert key == "wg_policy_sync"
        return self._enabled


def test_wg_policy_loop_skips_when_toggle_disabled(monkeypatch):
    monkeypatch.setattr(worker, "_is_wg_policy_sync_enabled", lambda: False)
    monkeypatch.setattr(worker, "_startup_full_sync_done", True)
    called = {"n": 0}

    def boom(*_a, **_k):
        called["n"] += 1
        raise AssertionError("reconcile must not run while wg_policy_sync is disabled")

    monkeypatch.setattr(worker, "_reconcile_all_nodes_once", boom)

    class _Settings:
        wg_policy_sync_interval_seconds = 0

    monkeypatch.setattr(worker, "get_settings", lambda: _Settings())

    sleeps = 0

    async def fake_sleep(_seconds):
        nonlocal sleeps
        sleeps += 1
        if sleeps >= 2:
            raise asyncio.CancelledError()

    async def run():
        with patch.object(worker.asyncio, "sleep", side_effect=fake_sleep):
            await worker.run_wg_policy_sync_loop()

    try:
        asyncio.run(run())
    except asyncio.CancelledError:
        pass

    assert called["n"] == 0
    assert sleeps >= 2


def test_is_wg_policy_sync_enabled_delegates(monkeypatch):
    monkeypatch.setattr(
        "app.services.feature_guards.get_feature_service",
        lambda: SimpleEnabled(False),
    )
    assert worker._is_wg_policy_sync_enabled() is False
    monkeypatch.setattr(
        "app.services.feature_guards.get_feature_service",
        lambda: SimpleEnabled(True),
    )
    assert worker._is_wg_policy_sync_enabled() is True


def test_should_start_wg_policy_sync_always_true():
    from app.services import worker_lifecycle as lifecycle

    assert lifecycle.should_start_wg_policy_sync() is True
