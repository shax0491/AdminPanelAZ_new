"""proxy_agent на сервере, где проброс сделан нативным nftables (без proxy.sh и iptables)."""
import os
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

os.environ.setdefault("PROXY_AGENT_MODE", "dev")  # агент проверяет ключ при импорте

from proxy_agent import main as agent  # noqa: E402
from proxy_agent import nft_dest  # noqa: E402

DE4, LV1, NEW = "203.0.113.10", "203.0.113.1", "198.51.100.7"
RULESET = f"""\
table ip relay {{ # handle 1
\tchain pre {{ # handle 1
\t\ttype nat hook prerouting priority dstnat; policy accept;
\t\tip daddr 192.0.2.5 tcp dport 6500 counter packets 3 bytes 180 dnat to {DE4}:50080 # handle 3
\t\tip daddr 192.0.2.5 udp dport 6506 counter packets 0 bytes 0 dnat to {DE4}:51821 # handle 4
\t\tip daddr 192.0.2.5 udp dport 6306 counter packets 0 bytes 0 dnat to {LV1}:51821 # handle 5
\t}}

\tchain post {{ # handle 2
\t\ttype nat hook postrouting priority srcnat; policy accept;
\t\tip daddr {{ {LV1}, {DE4} }} oifname "eth0" counter packets 9 bytes 9 snat to 192.0.2.5 # handle 7
\t}}
}}
table ip nat {{ # handle 9
\tchain PREROUTING {{ # handle 1
\t\tudp dport 540 counter packets 0 bytes 0 dnat to {DE4}:51443 # handle 2
\t}}
}}
"""
CONF = f"""\
#!/usr/sbin/nft -f
# DE4 {DE4}
table ip relay {{
\tchain pre {{
\t\tip daddr 192.0.2.5 tcp dport 6500 counter dnat to {DE4}:50080
\t\tip daddr 192.0.2.5 udp dport 6306 counter dnat to {LV1}:51821
\t}}
\tchain post {{
\t\tip daddr {{ {DE4}, {LV1} }} oifname "eth0" counter snat to 192.0.2.5
\t}}
}}
"""


@pytest.fixture
def host(tmp_path, monkeypatch):
    """Сервер на nftables: iptables-save пуст, сценарии nft меняют действующие правила."""
    conf = tmp_path / "nftables.conf"
    conf.write_text(CONF, encoding="utf-8")
    state = SimpleNamespace(ruleset=RULESET, scripts=[], check_error="", conf=conf)

    def run(args, input=None, **_kwargs):  # noqa: A002 - имя параметра subprocess.run
        out, code, err = "", 0, ""
        if args[:2] == ["nft", "-a"]:
            out = state.ruleset
        elif args[:3] == ["nft", "-f", "-"]:
            state.scripts.append(input)
            for line in input.splitlines():
                handle, rule = line.split(" handle ", 1)[1].split(" ", 1)
                state.ruleset = "\n".join(
                    f"\t\t{rule} # handle {handle}" if raw.endswith(f"# handle {handle}") and "{ #" not in raw else raw
                    for raw in state.ruleset.splitlines()
                )
        elif args[:2] == ["nft", "-c"]:
            code, err = (1, state.check_error) if state.check_error else (0, "")
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(nft_dest, "NFT_CONF", conf)
    monkeypatch.setenv("PROXY_AGENT_ONLY_DEST", DE4)
    monkeypatch.setattr(agent.shutil, "which", lambda name: f"/usr/sbin/{name}")
    return state


def test_status_sees_native_nftables_rules_of_own_node_only(host):
    status = agent.proxy_status(None)
    assert status["installed"] is True and status["backend"] == "nftables" and status["detail"] is None
    assert status["destination_ip"] == DE4
    assert status["rules"] == [
        {"proto": "tcp", "port": "6500", "to": f"{DE4}:50080"},
        {"proto": "udp", "port": "6506", "to": f"{DE4}:51821"},
    ]


def test_status_without_rules_and_with_ambiguous_nodes(host, monkeypatch):
    monkeypatch.delenv("PROXY_AGENT_ONLY_DEST")
    assert agent.proxy_status(None)["destination_ip"] is None  # два узла: наугад не выбираем
    host.ruleset = ""
    status = agent.proxy_status(None)
    assert status["installed"] is False and "nftables" in status["detail"]


def test_iptables_proxy_keeps_working_and_reports_both_backends():
    save = f"-A PREROUTING -p udp -m udp --dport 540 -j DNAT --to-destination {DE4}:51443\n"
    plain = agent._status_from_rules(save)
    assert (plain["installed"], plain["destination_ip"], plain["backend"], plain["rules"]) == (True, DE4, "iptables", [])
    both = agent._status_from_rules(save, nft_dest.parse_ruleset(RULESET))
    assert both["backend"] == "iptables+nftables" and len(both["rules"]) == 2


def test_save_destination_changes_live_rules_and_config(host):
    status = agent.proxy_destination(agent.DestinationBody(destination_ip=NEW), None)
    assert status["destination_ip"] == NEW and len(status["rules"]) == 2 and status["detail"] is None
    conf = host.conf.read_text(encoding="utf-8")
    assert f"dnat to {NEW}:50080" in conf and f"dnat to {LV1}:51821" in conf
    assert f"{{ {DE4}, {NEW}, {LV1} }}" in conf
    assert f"# DE4 {DE4}" in conf
    assert f"dnat to {LV1}:51821" in host.ruleset and f"{{ {LV1}, {DE4}, {NEW} }}" in host.ruleset
    assert host.conf.with_name("nftables.conf.bak-panel").read_text(encoding="utf-8") == CONF


def test_bad_config_rolls_back_live_rules(host):
    host.check_error = "syntax error"
    with pytest.raises(HTTPException) as caught:
        agent.proxy_destination(agent.DestinationBody(destination_ip=NEW), None)
    assert caught.value.status_code == 500
    assert host.conf.read_text(encoding="utf-8") == CONF
    assert nft_dest.parse_ruleset(host.ruleset) == nft_dest.parse_ruleset(RULESET)


def test_destination_of_another_proxy_is_refused(host):
    with pytest.raises(HTTPException) as caught:
        agent.proxy_destination(agent.DestinationBody(destination_ip=LV1), None)
    assert caught.value.status_code == 409 and host.scripts == []


def test_retarget_line_does_not_touch_similar_addresses():
    line = "udp dport 1 dnat to 203.0.113.100:5"
    assert nft_dest.retarget_line(line, DE4, NEW) == line
    assert nft_dest.retarget_line(f"ip daddr {DE4} snat to 192.0.2.5", DE4, NEW) == f"ip daddr {{ {DE4}, {NEW} }} snat to 192.0.2.5"
