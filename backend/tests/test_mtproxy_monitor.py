"""Мониторинг MTProxy: разбор вывода MTProxyL и метрики правил оповещений по узлам."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import mtproxy_monitor


def test_parse_status_json_skips_log_lines():
    out = "  [i] something\n{\"status\":\"running\",\"port\":443,\"domain\":\"animal.example.ru\",\"version\":\"1.6.33\"}\n"
    data = mtproxy_monitor.parse_status_json(out)
    assert data["status"] == "running"
    assert data["domain"] == "animal.example.ru"
    assert mtproxy_monitor.parse_status_json("no json here") is None


def test_parse_availability_history_keeps_last_checks():
    lines = "\n".join(
        f'{{"checked_at":"2026-10-08T0{i}:00:00Z","target":"t","percentage":{p},"total_probes":20,"success_probes":{p // 5},"error":""}}'
        for i, p in enumerate([90, 100, 40])
    )
    checks = mtproxy_monitor.parse_availability_history(lines + "\nbroken line\n", limit=2)
    assert [c["percentage"] for c in checks] == [100.0, 40.0]
    assert checks[-1]["success"] == 8
    assert mtproxy_monitor.parse_availability_history("") == []


class _Query:
    def __init__(self, nodes):
        self._nodes = nodes

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def all(self):
        return self._nodes


@pytest.fixture
def fake_nodes(monkeypatch):
    statuses = {
        1: {"installed": True, "running": True, "status": "running", "availability": {"percentage": 100.0}},
        2: {"installed": True, "running": False, "status": "stopped", "availability": {"percentage": 35.0}},
        3: {"installed": False},
        4: None,  # агент недоступен или старый
        5: {"installed": True, "running": False, "status": "unknown", "availability": None},
    }
    nodes = [SimpleNamespace(id=i, name=f"n{i}", label=f"n{i}") for i in statuses]
    monkeypatch.setattr(mtproxy_monitor, "_monitored_nodes", lambda db, node_id: [n for n in nodes if node_id in (None, n.id)])
    monkeypatch.setattr(mtproxy_monitor, "node_mtproxy_status", lambda node, **kw: statuses[node.id])
    monkeypatch.setattr(mtproxy_monitor, "panel_mtproxy_status", lambda db, **kw: None)
    return statuses


def test_down_counts_only_stopped_proxies(fake_nodes):
    assert mtproxy_monitor.mtproxy_down_value(None, None) == 1.0
    assert mtproxy_monitor.mtproxy_down_value(None, 1) == 0.0
    assert mtproxy_monitor.mtproxy_down_value(None, 2) == 1.0
    # без MTProxyL / узел не ответил - метрика пустая, правило не срабатывает
    assert mtproxy_monitor.mtproxy_down_value(None, 3) is None
    assert mtproxy_monitor.mtproxy_down_value(None, 4) is None


def test_availability_is_worst_node(fake_nodes):
    assert mtproxy_monitor.mtproxy_availability_value(None, None) == 35.0
    assert mtproxy_monitor.mtproxy_availability_value(None, 1) == 100.0
    assert mtproxy_monitor.mtproxy_availability_value(None, 5) is None


def test_availability_needs_two_bad_checks_in_a_row(monkeypatch):
    """Одна неудачная проверка (минутный сбой) не роняет показатель; две подряд - роняют, и видно, какой узел."""
    def st(*pcts):
        recent = [{"percentage": p, "target": "cdn.example:443 (SNI: cdn.example)"} for p in pcts]
        return {"installed": True, "running": True, "availability": recent[-1], "availability_recent": recent}

    statuses = {1: st(100, 95, 0), 2: st(100, 0, 0), 3: st(100, 100, 95)}
    nodes = [SimpleNamespace(id=i, name=f"DE{i}", label=f"DE{i}") for i in statuses]
    monkeypatch.setattr(mtproxy_monitor, "_monitored_nodes", lambda db, node_id: [n for n in nodes if node_id in (None, n.id)])
    monkeypatch.setattr(mtproxy_monitor, "node_mtproxy_status", lambda node, **kw: statuses[node.id])
    assert mtproxy_monitor.mtproxy_availability_value(None, 1) == 95.0      # разовый провал - не тревога
    assert mtproxy_monitor.mtproxy_availability_value(None, 2) == 0.0       # два подряд - тревога
    assert mtproxy_monitor.mtproxy_availability_value(None, None) == 0.0    # худший узел
    lines = mtproxy_monitor.mtproxy_availability_lines(None, None, 50.0)
    assert lines == ["DE2 (cdn.example:443): 0% и 0% — 2 проверки подряд"]


def test_overview_lists_only_installed(fake_nodes):
    rows = mtproxy_monitor.mtproxy_overview(None)
    assert [r["node_id"] for r in rows] == [1, 2, 5]


def test_overview_includes_panel_host(fake_nodes, monkeypatch):
    # MTProxyL на сервере самой панели (не VPN-узел) - отдельная строка с node_id 0
    monkeypatch.setattr(mtproxy_monitor, "panel_mtproxy_status", lambda db, **kw: {"installed": True, "running": True})
    monkeypatch.setattr(mtproxy_monitor, "panel_node_name", lambda: "Панель (de3)")
    rows = mtproxy_monitor.mtproxy_overview(None)
    assert rows[-1]["node_id"] == mtproxy_monitor.PANEL_NODE_ID
    assert rows[-1]["node_name"] == "Панель (de3)"


def test_panel_status_skipped_without_mtproxyl_or_with_local_node(monkeypatch):
    mtproxy_monitor.reset_cache()
    monkeypatch.setattr(mtproxy_monitor, "collect_mtproxy_status", lambda: {"installed": True})
    monkeypatch.setattr(mtproxy_monitor, "_mtproxyl_cmd", lambda: None)
    assert mtproxy_monitor.panel_mtproxy_status(None) is None
    monkeypatch.setattr(mtproxy_monitor, "_mtproxyl_cmd", lambda: ["mtproxyl"])
    monkeypatch.setattr(mtproxy_monitor, "panel_has_local_vpn_node", lambda db: True)
    assert mtproxy_monitor.panel_mtproxy_status(None) is None
    monkeypatch.setattr(mtproxy_monitor, "panel_has_local_vpn_node", lambda db: False)
    assert mtproxy_monitor.panel_mtproxy_status(None) == {"installed": True}
    mtproxy_monitor.reset_cache()


def test_node_status_cached(monkeypatch):
    mtproxy_monitor.reset_cache()
    calls = []

    class Adapter:
        def get_mtproxy_status(self):
            calls.append(1)
            return {"installed": True, "running": True}

    import app.services.node_manager as node_manager

    monkeypatch.setattr(node_manager, "get_adapter_for_node", lambda node: Adapter())
    node = SimpleNamespace(id=42)
    assert mtproxy_monitor.node_mtproxy_status(node)["running"] is True
    assert mtproxy_monitor.node_mtproxy_status(node)["running"] is True
    assert len(calls) == 1
    mtproxy_monitor.reset_cache()


def test_alert_metrics_registered():
    from app.models import AlertRuleMetric
    from app.services.alert_rules import ALERT_METRIC_LABELS

    assert AlertRuleMetric.mtproxy_down.value in ALERT_METRIC_LABELS
    assert AlertRuleMetric.mtproxy_availability_pct.value in ALERT_METRIC_LABELS
    assert AlertRuleMetric.mtproxy_quota_pct.value in ALERT_METRIC_LABELS


def test_bot_text_lists_nodes():
    from app.services.telegram_bot_handlers.mtproxy_status import format_mtproxy_text

    text = format_mtproxy_text([
        {"node_name": "NL2", "running": True, "status": "running", "domain": "animal.example.ru", "port": 443,
         "connections": 3, "availability": {"percentage": 100.0, "success": 20, "total": 20, "checked_at": "2026-10-08T08:30:00Z"}},
        {"node_name": "DE1", "running": False, "status": "stopped", "availability": None},
    ])
    assert "NL2" in text and "✅ работает" in text and "<b>100%</b> (20/20 зондов)" in text
    assert "❌ stopped" in text and "нет данных" in text
    assert "не найден" in format_mtproxy_text([])


def test_merge_users_keeps_limits_and_drops_secrets():
    traffic = {"users": [
        {"user": "a", "total": 5_000, "session_in": 100, "session_out": 400, "connections": 3, "unique_ips": 2, "enabled": True},
        {"user": "b", "total": 9, "session_in": 0, "session_out": 0, "connections": 0, "unique_ips": 0},
        {"user": "gone", "total": 1, "deleted": True},
    ]}
    secrets = [
        {"label": "a", "secret": "deadbeef", "max_conns": 25, "max_ips": 4, "quota_bytes": 1000, "ip_history": [{"ip": "1.2.3.4"}]},
        {"label": "b", "secret": "cafe", "max_conns": 35, "max_ips": 8, "quota_bytes": 0},
    ]
    users = mtproxy_monitor.merge_users(traffic, secrets)
    assert [u["label"] for u in users] == ["a", "b"]
    assert users[0]["quota_pct"] == 50.0 and users[0]["connections"] == 3 and users[0]["max_ips"] == 4
    assert users[1]["quota_pct"] is None
    assert all("secret" not in u and "ip_history" not in u for u in users)
    assert mtproxy_monitor.merge_users(None, None) == []


def test_parse_public_port():
    assert mtproxy_monitor.parse_public_port("x|y|1\ngeneral.links|public_port|443\n") == 443
    assert mtproxy_monitor.parse_public_port("") is None


def test_quota_metric_and_users(monkeypatch):
    statuses = {
        1: {"installed": True, "users": [{"label": "a", "quota_pct": 95.0}, {"label": "b", "quota_pct": None}]},
        2: {"installed": True, "users": [{"label": "c", "quota_pct": 101.5}]},
        3: None,
    }
    nodes = [SimpleNamespace(id=i, name=f"n{i}", label=f"n{i}") for i in statuses]
    monkeypatch.setattr(mtproxy_monitor, "_monitored_nodes", lambda db, node_id: [n for n in nodes if node_id in (None, n.id)])
    monkeypatch.setattr(mtproxy_monitor, "node_mtproxy_status", lambda node, **kw: statuses[node.id])
    assert mtproxy_monitor.mtproxy_quota_max_value(None, None) == 101.5
    assert mtproxy_monitor.mtproxy_quota_max_value(None, 3) is None
    assert mtproxy_monitor.mtproxy_quota_users(None, None, 100.0) == ["n2: c — 101.5% квоты"]


def test_bot_text_shows_public_port_and_online_users():
    from app.services.telegram_bot_handlers.mtproxy_status import format_mtproxy_text

    text = format_mtproxy_text([{
        "node_name": "DE2", "running": True, "status": "running", "port": 8083, "public_port": 443, "availability": None,
        "users": [
            {"label": "a", "connections": 6, "quota_pct": None},
            {"label": "b", "connections": 0, "quota_pct": 100.0},
            {"label": "c", "connections": 1, "quota_pct": 92.0},
        ],
    }])
    assert "порт 443 (слушает 8083)" in text
    assert "онлайн 2 из 3: a (6), c (1)" in text
    assert "⛔ b: 100% квоты" in text and "⚠️ c: 92% квоты" in text


class _Proc:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, "", returncode


def test_action_setlimits_builds_command(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        if args[-3:] == ["secret", "list", "--json"]:
            return _Proc('[{"label": "bob"}]')
        return _Proc("ok")

    monkeypatch.setattr(mtproxy_monitor, "_mtproxyl_cmd", lambda: ["mtproxyl"])
    monkeypatch.setattr(mtproxy_monitor.subprocess, "run", fake_run)
    result = mtproxy_monitor.run_mtproxy_action(
        {"action": "setlimits", "label": "bob", "max_conns": 20, "max_ips": 6, "quota_gb": 12, "expires": "2026-12-31"}
    )
    assert result["ok"] is True
    assert calls[-1] == ["mtproxyl", "secret", "setlimits", "bob", "20", "6", "12G", "2026-12-31"]


def test_action_rejects_unknown_user_and_bad_input(monkeypatch):
    monkeypatch.setattr(mtproxy_monitor, "_mtproxyl_cmd", lambda: ["mtproxyl"])
    monkeypatch.setattr(mtproxy_monitor.subprocess, "run", lambda args, **kw: _Proc('[{"label": "bob"}]'))
    with pytest.raises(ValueError):
        mtproxy_monitor.run_mtproxy_action({"action": "enable", "label": "eve"})
    with pytest.raises(ValueError):
        mtproxy_monitor.run_mtproxy_action({"action": "setlimits", "label": "bob", "expires": "30d"})
    with pytest.raises(ValueError):
        mtproxy_monitor.run_mtproxy_action({"action": "rm -rf"})
    assert mtproxy_monitor._quota_arg(0) == "0" and mtproxy_monitor._quota_arg(12.5) == "12.5G"


def test_action_link_extracts_links(monkeypatch):
    def fake_run(args, **kwargs):
        if args[-3:] == ["secret", "list", "--json"]:
            return _Proc('[{"label": "bob"}]')
        return _Proc("  Ссылка:\n  tg://proxy?server=a.example&port=443&secret=ee00\n")

    monkeypatch.setattr(mtproxy_monitor, "_mtproxyl_cmd", lambda: ["mtproxyl"])
    monkeypatch.setattr(mtproxy_monitor.subprocess, "run", fake_run)
    assert mtproxy_monitor.run_mtproxy_action({"action": "link", "label": "bob"})["links"] == [
        "tg://proxy?server=a.example&port=443&secret=ee00"
    ]
