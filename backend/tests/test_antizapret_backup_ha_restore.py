"""Tests for HA replica restore (replace VPN/crypto paths, no client.sh 7)."""

import io
import shutil
import tarfile
from pathlib import Path
from unittest.mock import MagicMock


from app.services.antizapret_backup import AntizapretBackupService, ha_vpn_crypto_paths


def test_ha_vpn_crypto_paths_cover_pki_wireguard_and_profiles(tmp_path, monkeypatch):
    install_dir = tmp_path / "antizapret"
    easyrsa = tmp_path / "easyrsa3"
    wg_dir = tmp_path / "wireguard"
    monkeypatch.setattr("app.services.antizapret_backup._HA_EASYRSA3_ROOT", easyrsa)
    monkeypatch.setattr(
        "app.services.wg_runtime.WG_CONFIG_FILES",
        {"antizapret": wg_dir / "antizapret.conf", "vpn": wg_dir / "vpn.conf"},
    )

    assert ha_vpn_crypto_paths(install_dir=install_dir) == [
        easyrsa,
        wg_dir / "antizapret.conf",
        wg_dir / "vpn.conf",
        install_dir / "client" / "openvpn",
        install_dir / "client" / "wireguard",
        install_dir / "client" / "amneziawg",
    ]


def test_restore_backup_for_ha_replica_skips_client_sh_7(tmp_path, monkeypatch):
    install_dir = tmp_path / "antizapret"
    install_dir.mkdir()
    (install_dir / "client.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (install_dir / "client.sh").chmod(0o755)

    archive = tmp_path / "backup.tar.gz"
    import tarfile

    extract_root = tmp_path / "extract"
    (extract_root / "easyrsa3" / "pki").mkdir(parents=True)
    (extract_root / "easyrsa3" / "pki" / "index.txt").write_text("V", encoding="utf-8")
    (extract_root / "wireguard").mkdir()
    (extract_root / "wireguard" / "antizapret.conf").write_text("[Interface]", encoding="utf-8")
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(extract_root / "easyrsa3", arcname="easyrsa3")
        tar.add(extract_root / "wireguard", arcname="wireguard")

    service = AntizapretBackupService(install_dir=install_dir, timeout_seconds=30)
    monkeypatch.setattr("app.services.antizapret_backup._HA_EASYRSA3_ROOT", tmp_path / "dst_easyrsa3")
    monkeypatch.setattr("app.services.antizapret_backup._HA_WIREGUARD_DIR", tmp_path / "dst_wg")
    monkeypatch.setattr(
        "app.services.wg_runtime.WG_CONFIG_FILES",
        {"antizapret": tmp_path / "dst_wg" / "antizapret.conf"},
    )
    monkeypatch.setattr(service, "_run_recreate_profiles", MagicMock(side_effect=AssertionError("client.sh 4 must not run")))
    monkeypatch.setattr(service, "_restart_legacy_services", MagicMock())
    monkeypatch.setattr(service, "_run_doall_sh", lambda: "")

    # Production extracts under /root; keep the test off that path for non-root CI.
    def _extract_to_tmp(archive_path: Path) -> Path:
        out = tmp_path / "extract_out"
        out.mkdir()
        with tarfile.open(archive_path, "r:gz") as tar:
            tar.extractall(path=str(out), filter="data")
        return out

    monkeypatch.setattr(service, "_extract_archive", _extract_to_tmp)

    easyrsa_dst = tmp_path / "dst_easyrsa3"
    wg_dst = tmp_path / "dst_wg"
    monkeypatch.setattr(service, "_copy_tree", lambda src, dst: easyrsa_dst.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(service, "_copy_files", lambda src, dst: wg_dst.mkdir(parents=True, exist_ok=True))

    result = service.restore_backup_for_ha_replica(archive)

    assert result.get("ha_replica") is True


def test_restore_backup_for_ha_replica_prunes_stale_provider_config_and_banned_clients(tmp_path, monkeypatch):
    install_dir = tmp_path / "antizapret"
    replica_config = install_dir / "config"
    replica_config.mkdir(parents=True)
    for name in ("AP-akamai-include-ips.txt", "AP-digitalocean-include-ips.txt"):
        (replica_config / name).write_text("10.0.0.0/8\n", encoding="utf-8")
    (replica_config / "include-hosts.txt").write_text("old\n", encoding="utf-8")
    (replica_config / "custom-ips.txt").write_text("1.1.1.0/24\n", encoding="utf-8")
    (replica_config / "warper-include-ips.txt").write_text("2.2.2.0/24\n", encoding="utf-8")
    # Stale bans from an earlier life of the replica: the archive has no banned_clients,
    # so restoring must not leave one behind either.
    (replica_config / "banned_clients").write_text("old-client\n", encoding="utf-8")

    payload = tmp_path / "payload"
    (payload / "easyrsa3" / "pki").mkdir(parents=True)
    (payload / "easyrsa3" / "pki" / "index.txt").write_text("V", encoding="utf-8")
    (payload / "config").mkdir()
    (payload / "config" / "AP-cloudflare-include-ips.txt").write_text("3.3.3.0/24\n", encoding="utf-8")
    (payload / "config" / "include-hosts.txt").write_text("new\n", encoding="utf-8")
    archive = tmp_path / "backup.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(payload / "easyrsa3", arcname="easyrsa3")
        tar.add(payload / "config", arcname="config")

    monkeypatch.setattr("app.services.antizapret_backup._HA_EASYRSA3_ROOT", tmp_path / "dst_easyrsa3")
    monkeypatch.setattr("app.services.antizapret_backup._HA_WIREGUARD_DIR", tmp_path / "dst_wg")
    monkeypatch.setattr(
        "app.services.wg_runtime.WG_CONFIG_FILES",
        {"antizapret": tmp_path / "dst_wg" / "antizapret.conf"},
    )
    service = AntizapretBackupService(install_dir=install_dir, timeout_seconds=30)
    monkeypatch.setattr(service, "_run_doall_sh", lambda: "")

    service.restore_backup_for_ha_replica(archive)

    assert not (replica_config / "AP-akamai-include-ips.txt").exists()
    assert not (replica_config / "AP-digitalocean-include-ips.txt").exists()
    assert (replica_config / "AP-cloudflare-include-ips.txt").read_text(encoding="utf-8") == "3.3.3.0/24\n"
    assert (replica_config / "include-hosts.txt").read_text(encoding="utf-8") == "new\n"
    assert (replica_config / "custom-ips.txt").read_text(encoding="utf-8") == "1.1.1.0/24\n"
    assert (replica_config / "warper-include-ips.txt").read_text(encoding="utf-8") == "2.2.2.0/24\n"
    assert not (replica_config / "banned_clients").exists()


def test_extract_archive_uses_temp_dir_not_root(tmp_path, monkeypatch):
    archive = tmp_path / "backup.tar.gz"
    payload = b"V\n"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(name="easyrsa3/pki/index.txt")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    captured: dict[str, str] = {}
    original_extractall = tarfile.TarFile.extractall

    def wrapped(self, path=".", **kwargs):
        captured["path"] = str(path)
        if Path(path).resolve() == Path("/root"):
            return None
        return original_extractall(self, path=path, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, "extractall", wrapped)
    service = AntizapretBackupService(install_dir=tmp_path / "az")
    extract_root = service._extract_archive(archive)
    try:
        assert Path(captured["path"]).resolve() != Path("/root")
        assert extract_root.resolve() != Path("/root")
        assert (extract_root / "easyrsa3" / "pki" / "index.txt").read_bytes() == payload
    finally:
        if extract_root.resolve() != Path("/root"):
            shutil.rmtree(extract_root, ignore_errors=True)


def test_create_backup_uses_current_client_sh_backup_option(tmp_path, monkeypatch):
    install_dir = tmp_path / "antizapret"
    install_dir.mkdir()
    client_sh = install_dir / "client.sh"
    client_sh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    client_sh.chmod(0o755)
    service = AntizapretBackupService(install_dir=install_dir)
    run = MagicMock(return_value=MagicMock(returncode=0, stdout="recreated at backup.tar.gz", stderr=""))
    monkeypatch.setattr("app.services.antizapret_backup.subprocess.run", run)
    monkeypatch.setattr(service, "_resolve_archive_path", lambda _stdout: str(tmp_path / "backup.tar.gz"))
    monkeypatch.setattr(service, "_verify_archive", lambda _path: None)

    result = service.create_backup()

    assert run.call_args.args[0] == [str(client_sh), "5"]
    assert result["archive_name"] == "backup.tar.gz"


def test_plain_restore_brings_back_awg_layers_and_recreates_profiles(tmp_path: Path, monkeypatch):
    import tarfile

    from app.services import antizapret_backup as mod

    src = tmp_path / "src"
    for name in ("amneziawg/key", "amneziawg3/clients.json", "amneziawg3/server.key"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(name, encoding="utf-8")
    archive = tmp_path / "backup-1.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name in ("amneziawg", "amneziawg3"):
            tar.add(src / name, arcname=name)
    install_dir = tmp_path / "az"
    install_dir.mkdir()
    (install_dir / "client.sh").write_text("", encoding="utf-8")
    monkeypatch.setattr(mod, "_AWG2_DIR", tmp_path / "awg2")
    monkeypatch.setattr(mod, "_AWG3_DIR", tmp_path / "awg3")
    calls: list[list[str]] = []
    monkeypatch.setattr(
        mod.subprocess, "run", lambda cmd, **_kw: calls.append(cmd) or MagicMock(returncode=0, stdout="", stderr="")
    )

    AntizapretBackupService(install_dir=install_dir).restore_backup(archive)

    assert (tmp_path / "awg2" / "key").is_file()
    assert (tmp_path / "awg3" / "clients.json").is_file() and (tmp_path / "awg3" / "server.key").is_file()
    assert calls[0][1] == "4"  # 7 в client.sh — удаление клиента OpenVPN, а не пересборка профилей
    assert ["systemctl", "restart", "awg3@awg1"] in calls
