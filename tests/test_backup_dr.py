"""Backup, restore and the disaster-recovery drill."""
import importlib.util
import io
import sqlite3
import tarfile
from pathlib import Path

import pytest

from jarvis_core.audit import AuditLog
from jarvis_core.backup import (
    BackupError,
    create_backup,
    decrypt,
    encrypt,
    restore_backup,
    verify_backup,
)
from jarvis_core.config import Settings
from jarvis_core.drill import PASSPHRASE, _settings, run_drill
from jarvis_core.memory import MemoryCipher


def test_the_full_drill_passes_within_the_rto_budget(tmp_path):
    report = run_drill(tmp_path / "drill")
    assert report["ok"], report
    assert all(report["checks"].values()) and all(report["refused"].values())
    assert report["restore_seconds"] < 30


@pytest.fixture
def live(tmp_path):
    root = tmp_path / "live"
    root.mkdir()
    settings = _settings(root, MemoryCipher.generate_key())
    audit = AuditLog(settings.audit_db_path)
    for n in range(3):
        audit.append("test.event", "tester", f"s{n}", {"n": n})
    return settings, audit


def test_unencrypted_round_trip_and_verify(live, tmp_path):
    settings, _ = live
    archive = create_backup(settings, tmp_path / "b")
    assert archive.name.endswith(".tar.gz") and (archive.stat().st_mode & 0o777) == 0o600
    report = verify_backup(archive)
    assert report["ok"] and report["audit_events"] == 3
    restored = restore_backup(archive, tmp_path / "r")
    assert restored["ok"] and (tmp_path / "r" / "audit.db").is_file()
    assert ((tmp_path / "r" / "audit.db").stat().st_mode & 0o777) == 0o600
    assert AuditLog(str(tmp_path / "r" / "audit.db")).verify()["valid"]


def test_a_tampered_audit_chain_is_caught_by_verify_and_blocks_restore(live, tmp_path):
    settings, _ = live
    with sqlite3.connect(settings.audit_db_path) as connection:
        connection.execute("UPDATE audit_events SET actor='mallory' WHERE sequence=2")
    archive = create_backup(settings, tmp_path / "b")
    report = verify_backup(archive)
    assert report["ok"] is False and any("audit chain" in p for p in report["problems"])
    with pytest.raises(BackupError, match="failed verification"):
        restore_backup(archive, tmp_path / "r")
    assert not (tmp_path / "r").exists()


def test_encryption_rejects_wrong_keys_and_corruption():
    blob = encrypt(b"payload", "right")
    assert decrypt(blob, "right") == b"payload"
    with pytest.raises(BackupError):
        decrypt(blob, "wrong")
    with pytest.raises(BackupError):
        decrypt(blob[:-1] + bytes([blob[-1] ^ 1]), "right")
    with pytest.raises(BackupError):
        decrypt(b"nonsense", "right")
    assert blob != encrypt(b"payload", "right")  # fresh salt and nonce each time


@pytest.mark.parametrize("name", ["../escape.txt", "/etc/passwd", "ok/../../x"])
def test_archives_with_path_traversal_members_are_refused(tmp_path, name):
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(BackupError, match="Unsafe"):
        restore_backup(archive, tmp_path / "r")
    assert not (tmp_path.parent / "escape.txt").exists()


def test_symlink_members_are_refused(tmp_path):
    archive = tmp_path / "link.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("evidence/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    with pytest.raises(BackupError, match="Unsafe"):
        verify_backup(archive)


def test_manifest_hash_mismatch_and_missing_manifest_are_detected(live, tmp_path):
    settings, _ = live
    archive = create_backup(settings, tmp_path / "b")
    with tarfile.open(archive) as tar:
        members = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isreg()}
    members["./audit.db"] += b"tamper"
    forged = tmp_path / "forged.tar.gz"
    with tarfile.open(forged, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    assert verify_backup(forged)["ok"] is False
    empty = tmp_path / "empty.tar.gz"
    with tarfile.open(empty, "w:gz"):
        pass
    with pytest.raises(BackupError, match="manifest"):
        verify_backup(empty)


def test_nothing_to_back_up_is_an_error(tmp_path):
    settings = Settings(api_token="t" * 40, memory_db_path=str(tmp_path / "no.db"),
                        task_db_path=str(tmp_path / "no2.db"),
                        approval_db_path=str(tmp_path / "no3.db"),
                        audit_db_path=str(tmp_path / "no4.db"),
                        conversation_db_path=str(tmp_path / "no5.db"),
                        remote_db_path=str(tmp_path / "no6.db"),
                        evidence_dir=str(tmp_path / "noev"),
                        remote_signing_key_path=str(tmp_path / "nokey"))
    with pytest.raises(BackupError, match="Nothing to back up"):
        create_backup(settings, tmp_path / "b")


def test_cli_create_verify_restore(live, tmp_path, monkeypatch, capsys):
    settings, _ = live
    spec = importlib.util.spec_from_file_location(
        "backup_cli", Path(__file__).resolve().parents[1] / "scripts/backup.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    monkeypatch.setenv("BK_PASS", PASSPHRASE)
    assert cli.main(["create", str(tmp_path / "b"), "--passphrase-env", "BK_PASS"]) == 0
    archive = next((tmp_path / "b").glob("*.enc"))
    assert cli.main(["verify", str(archive), "--passphrase-env", "BK_PASS"]) == 0
    target = str(tmp_path / "r")
    assert cli.main(["restore", str(archive), target, "--passphrase-env", "BK_PASS"]) == 0
    assert cli.main(["restore", str(archive), str(tmp_path / "r2")]) == 1  # no passphrase
    assert cli.main(["verify", str(archive), "--passphrase-env", "MISSING_VAR"]) == 2
    assert "restore_seconds" in capsys.readouterr().out
