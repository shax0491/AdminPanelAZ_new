"""Regression tests for a real production bug: the panel's "create client" dialog calls
add_openvpn_client/add_wireguard_client/add_amneziawg2_client separately, once per selected
protocol checkbox. client.sh has no per-protocol "add" anymore (option 1 creates OpenVPN +
WireGuard + AmneziaWG 1.5 + native AmneziaWG 2 together), so the second call for the same
client name used to re-hit client.sh's addOpenVPN() "already exists" branch, which — with no
cert-expire-days carried over — falls into an interactive `read` that dies on closed stdin
under `set -e`, surfacing as "Client with that name already exists!" and a hard failure.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.antizapret import AntiZapretService


def _make_service(tmp_path: Path) -> AntiZapretService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "client.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    return AntiZapretService(base_path=tmp_path)


def test_not_provisioned_for_a_brand_new_name(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    monkeypatch.setattr("app.services.antizapret.EASYRSA3_ROOT", tmp_path / "easyrsa3")
    monkeypatch.setattr("app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR", tmp_path / "wireguard")
    monkeypatch.setattr("app.services.antizapret.NATIVE_AWG2_SERVER_DIR", tmp_path / "amneziawg")
    monkeypatch.setattr(
        "app.services.antizapret.NATIVE_AWG2_TUNNELS",
        {
            "antizapret": (tmp_path / "amneziawg" / "antizapret2.conf", "antizapret"),
            "vpn": (tmp_path / "amneziawg" / "vpn2.conf", "vpn"),
        },
    )
    assert service._client_already_provisioned("newbie") is False


def test_provisioned_when_openvpn_cert_already_issued(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    issued = tmp_path / "easyrsa3" / "pki" / "issued"
    issued.mkdir(parents=True)
    (issued / "alice.crt").write_text("cert", encoding="utf-8")
    monkeypatch.setattr("app.services.antizapret.EASYRSA3_ROOT", tmp_path / "easyrsa3")
    monkeypatch.setattr("app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR", tmp_path / "wireguard")
    monkeypatch.setattr("app.services.antizapret.NATIVE_AWG2_SERVER_DIR", tmp_path / "amneziawg")
    monkeypatch.setattr(
        "app.services.antizapret.NATIVE_AWG2_TUNNELS",
        {"antizapret": (tmp_path / "amneziawg" / "antizapret2.conf", "antizapret")},
    )
    assert service._client_already_provisioned("alice") is True


def test_provisioned_when_wireguard_peer_already_exists(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    wg_dir = tmp_path / "wireguard"
    wg_dir.mkdir()
    (wg_dir / "antizapret.conf").write_text("# Client = bob\n[Peer]\n", encoding="utf-8")
    (wg_dir / "vpn.conf").write_text("", encoding="utf-8")
    monkeypatch.setattr("app.services.antizapret.EASYRSA3_ROOT", tmp_path / "easyrsa3")
    monkeypatch.setattr("app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR", wg_dir)
    monkeypatch.setattr("app.services.antizapret.NATIVE_AWG2_SERVER_DIR", tmp_path / "amneziawg")
    monkeypatch.setattr(
        "app.services.antizapret.NATIVE_AWG2_TUNNELS",
        {"antizapret": (tmp_path / "amneziawg" / "antizapret2.conf", "antizapret")},
    )
    assert service._client_already_provisioned("bob") is True
    assert service._client_already_provisioned("carol") is False


def test_provisioned_when_native_awg2_peer_already_exists(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    az_dir = tmp_path / "amneziawg"
    az_dir.mkdir()
    (az_dir / "antizapret2.conf").write_text("# Client = dave\n[Peer]\n", encoding="utf-8")
    monkeypatch.setattr("app.services.antizapret.EASYRSA3_ROOT", tmp_path / "easyrsa3")
    monkeypatch.setattr("app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR", tmp_path / "wireguard")
    monkeypatch.setattr("app.services.antizapret.NATIVE_AWG2_SERVER_DIR", az_dir)
    monkeypatch.setattr(
        "app.services.antizapret.NATIVE_AWG2_TUNNELS",
        {"antizapret": (az_dir / "antizapret2.conf", "antizapret")},
    )
    assert service._client_already_provisioned("dave") is True


def test_add_wireguard_client_skips_client_sh_when_already_provisioned(tmp_path, monkeypatch):
    """The exact bug: openvpn was added first (real client.sh call), then the panel's second
    call — for wireguard, same name — must NOT re-invoke client.sh."""
    service = _make_service(tmp_path)
    monkeypatch.setattr(service, "_wireguard_client_provisioned", lambda _name: True)
    calls: list[tuple] = []
    monkeypatch.setattr(
        AntiZapretService, "_run_client_script", lambda self, *a, **kw: calls.append(a) or "unexpected"
    )

    result = service.add_wireguard_client("existing")

    assert calls == []
    assert "уже существует" in result


def test_add_amneziawg2_client_skips_but_still_syncs_obfuscation(tmp_path, monkeypatch):
    """AWG2 peer already exists for this name - pure no-op (just resync obfuscation/MTU)."""
    service = _make_service(tmp_path)
    monkeypatch.setattr(service, "_awg2_client_provisioned", lambda _name: True)
    override_calls: list[str] = []
    monkeypatch.setattr(service, "_apply_native_awg2_overrides", lambda name: override_calls.append(name))
    monkeypatch.setattr(
        AntiZapretService, "_run_client_script", lambda self, *a, **kw: (_ for _ in ()).throw(AssertionError("must not run client.sh"))
    )

    result = service.add_amneziawg2_client("existing")

    assert override_calls == ["existing"]
    assert "уже существует" in result


def test_add_amneziawg2_client_backfills_via_option_10_when_other_protocol_exists(tmp_path, monkeypatch):
    """Regression: a client created before native AWG2 shipped (or that only ever got
    OpenVPN/WireGuard) has NO AWG2 peer yet, but _client_already_provisioned is True because
    of the other protocols. Must call option 10 (AWG2-only add), never option 1 (which would
    re-run addOpenVPN for an existing cert and crash on closed stdin)."""
    service = _make_service(tmp_path)
    monkeypatch.setattr(service, "_awg2_client_provisioned", lambda _name: False)
    monkeypatch.setattr(service, "_client_already_provisioned", lambda _name: True)
    override_calls: list[str] = []
    monkeypatch.setattr(service, "_apply_native_awg2_overrides", lambda name: override_calls.append(name))
    calls: list[tuple] = []
    monkeypatch.setattr(
        AntiZapretService, "_run_client_script", lambda self, *a, **kw: calls.append(a) or "ok"
    )

    result = service.add_amneziawg2_client("legacy_client")

    assert calls == [("10", "legacy_client")]
    assert override_calls == ["legacy_client"]
    assert result == "ok"


def test_add_amneziawg2_client_full_add_for_brand_new_name(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    monkeypatch.setattr(service, "_awg2_client_provisioned", lambda _name: False)
    monkeypatch.setattr(service, "_client_already_provisioned", lambda _name: False)
    monkeypatch.setattr(service, "_apply_native_awg2_overrides", lambda name: None)
    calls: list[tuple] = []
    monkeypatch.setattr(
        AntiZapretService, "_run_client_script", lambda self, *a, **kw: calls.append(a) or "ok"
    )

    service.add_amneziawg2_client("brand_new")

    assert calls == [("1", "brand_new", "3650")]


def test_add_openvpn_client_skips_when_provisioned_and_not_forced(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    monkeypatch.setattr(service, "_openvpn_client_provisioned", lambda _name: True)
    monkeypatch.setattr(
        AntiZapretService, "_run_client_script", lambda self, *a, **kw: (_ for _ in ()).throw(AssertionError("must not run client.sh"))
    )

    result = service.add_openvpn_client("existing", 3650)

    assert "уже существует" in result


def test_add_openvpn_client_force_bypasses_guard_for_cert_renewal(tmp_path, monkeypatch):
    """renew_cert / PATCH-config-with-cert_expire_days legitimately need to re-hit client.sh
    (addOpenVPN's "already exists" branch re-signs when a valid days value is supplied) —
    force=True must skip the idempotency guard entirely."""
    service = _make_service(tmp_path)
    monkeypatch.setattr(service, "_client_already_provisioned", lambda _name: True)
    calls: list[tuple] = []
    monkeypatch.setattr(
        AntiZapretService,
        "_run_client_script",
        lambda self, *a, **kw: calls.append(a) or "renewed",
    )

    result = service.add_openvpn_client("existing", 30, force=True)

    assert calls == [("1", "existing", "30")]
    assert result == "renewed"


# Устроен как настоящий client.sh: set -e, setup, функции протоколов, затем разбор OPTION
CLIENT_SH = """#!/bin/bash
set -e
cd "$(dirname "$0")"
source setup
OPTION="$1"
CLIENT_NAME="$2"
CLIENT_CERT_EXPIRE="$3"
initOpenVPN(){ :; }
addOpenVPN(){
	[[ ! -f easyrsa3/pki/issued/$CLIENT_NAME.crt ]] || { echo 'already exists'; exit 9; }
	echo "$CLIENT_CERT_EXPIRE" > "easyrsa3/pki/issued/$CLIENT_NAME.crt"
}
initWireGuard(){ :; }
addWireGuard(){
	for i in antizapret vpn; do
		grep -qx "# Client = $CLIENT_NAME" wireguard/$i.conf || echo "# Client = $CLIENT_NAME" >> wireguard/$i.conf
	done
}

if ! [[ "$OPTION" =~ ^([1-9]|10)$ ]]; then
	echo 'menu must not open'; exit 7
fi
addOpenVPN
addWireGuard
"""


@pytest.fixture()
def node(tmp_path, monkeypatch):
    """Узел с настоящим запуском bash: alice только с OpenVPN, bob только с WireGuard, есть и alice_phone."""
    issued = tmp_path / "easyrsa3" / "pki" / "issued"
    issued.mkdir(parents=True)
    (issued / "alice.crt").write_text("cert", encoding="utf-8")
    (tmp_path / "wireguard").mkdir()
    for name in ("antizapret", "vpn"):
        (tmp_path / "wireguard" / f"{name}.conf").write_text("# Client = bob\n# Client = alice_phone\n", encoding="utf-8", newline="\n")
    (tmp_path / "setup").write_text("", encoding="utf-8")
    script = tmp_path / "client.sh"
    script.write_text(CLIENT_SH, encoding="utf-8", newline="\n")
    script.chmod(0o755)
    monkeypatch.setattr("app.services.antizapret.EASYRSA3_ROOT", tmp_path / "easyrsa3")
    monkeypatch.setattr("app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR", tmp_path / "wireguard")
    monkeypatch.setattr("app.services.antizapret.NATIVE_AWG2_TUNNELS", {})
    return AntiZapretService(base_path=tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="нужен bash узла")
def test_missing_protocol_is_really_created_for_an_existing_client(node, tmp_path):
    """alice уже есть под OpenVPN: пир WireGuard появляется, сертификат не перевыпускается. И наоборот для bob."""
    node.add_wireguard_client("alice")
    for name in ("antizapret", "vpn"):
        assert (tmp_path / "wireguard" / f"{name}.conf").read_text(encoding="utf-8").splitlines().count("# Client = alice") == 1
    assert (tmp_path / "easyrsa3/pki/issued/alice.crt").read_text(encoding="utf-8") == "cert"

    node.add_openvpn_client("bob", 30)
    assert (tmp_path / "easyrsa3/pki/issued/bob.crt").read_text(encoding="utf-8").strip() == "30"

    node.add_wireguard_client("carol")  # новый клиент - прежний путь через пункт 1
    assert node._wireguard_client_provisioned("carol") and node._openvpn_client_provisioned("carol")
    assert "уже существует" in node.add_wireguard_client("alice")


def test_wireguard_creation_fails_loudly_when_the_node_made_no_peer(node, monkeypatch):
    monkeypatch.setattr(AntiZapretService, "_add_single_protocol", lambda self, *_a, **_kw: "ok")
    with pytest.raises(HTTPException) as error:
        node.add_wireguard_client("alice")
    assert error.value.status_code == 500


def test_panel_rejects_a_phantom_profile_reported_by_an_old_agent(monkeypatch):
    from app.services.node_adapter import RemoteNodeAdapter

    adapter = RemoteNodeAdapter.__new__(RemoteNodeAdapter)
    peers = ["alice_phone"]
    monkeypatch.setattr(
        adapter, "_request", lambda method, *_a, **_kw: {"clients": peers} if method == "GET" else {"message": "уже существует"}
    )
    with pytest.raises(HTTPException) as error:
        adapter.add_wireguard_client("alice")
    assert error.value.status_code == 502
    peers.append("alice")
    assert adapter.add_wireguard_client("alice") == "уже существует"
