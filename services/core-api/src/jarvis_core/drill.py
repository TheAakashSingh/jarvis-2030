"""Disaster-recovery drill: seed data, back up, destroy, restore, verify, time it.

Run `python scripts/dr_drill.py` after every release. The drill uses a throwaway directory and
never touches real data. It also proves that tampered archives and wrong passphrases are refused.
"""
import shutil
import time
from pathlib import Path
from typing import Any

from jarvis_core import envelopes
from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.backup import BackupError, create_backup, restore_backup, verify_backup
from jarvis_core.config import Settings
from jarvis_core.evidence import EvidenceStore
from jarvis_core.memory import MemoryCipher, MemoryCreate, SQLiteMemoryStore
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.schemas import TaskRecord
from jarvis_core.security import ActionProposal, PermissionTier

PASSPHRASE = "drill-passphrase-not-a-secret"  # noqa: S105 - throwaway drill data


def _settings(root: Path, cipher_key: str) -> Settings:
    return Settings(
        api_token="t" * 40, memory_encryption_key=cipher_key,
        memory_db_path=str(root / "memory.db"), task_db_path=str(root / "tasks.db"),
        approval_db_path=str(root / "approvals.db"), audit_db_path=str(root / "audit.db"),
        conversation_db_path=str(root / "conversations.db"),
        remote_db_path=str(root / "remote_workers.db"), evidence_dir=str(root / "evidence"),
        remote_signing_key_path=str(root / "remote_signing.key"),
    )


def run_drill(workdir: str | Path, rto_budget_seconds: float = 900.0) -> dict[str, Any]:
    work = Path(workdir)
    live, backups, restored = work / "live", work / "backups", work / "restored"
    live.mkdir(parents=True)
    key = MemoryCipher.generate_key()
    settings = _settings(live, key)
    cipher = MemoryCipher.from_key(key)

    audit = AuditLog(settings.audit_db_path)
    orchestrator = TaskOrchestrator(settings.task_db_path, audit)
    memory = SQLiteMemoryStore(settings.memory_db_path, cipher=cipher)
    approvals = ApprovalStore(settings.approval_db_path)
    evidence = EvidenceStore(settings.evidence_dir)
    signing = envelopes.load_or_create_private_key(settings.remote_signing_key_path)

    tasks = [orchestrator.accept(TaskRecord(goal=f"drill task {n}"), actor="drill")
             for n in range(3)]
    memory.add(MemoryCreate(content="drill public note", retention="long_term"))
    secret = memory.add(MemoryCreate(content="drill secret note", sensitive=True,
                                     retention="long_term"))
    approvals.issue(ActionProposal(tool_name="x", tier=PermissionTier.PRIVILEGED,
                                   target="t", rationale="r", arguments={}), "drill")
    evidence_id, directory = evidence.create()
    (directory / "note.txt").write_text("evidence body")
    evidence.seal(evidence_id, {"kind": "drill"})
    events_before = audit.verify()["events_checked"]
    pubkey = envelopes.public_key_b64(signing)

    started = time.perf_counter()
    archive = create_backup(settings, backups, PASSPHRASE)
    backup_seconds = time.perf_counter() - started
    verification = verify_backup(archive, PASSPHRASE)

    shutil.rmtree(live)  # the disaster
    restore = restore_backup(archive, restored, PASSPHRASE)

    checks: dict[str, bool] = {}
    new = _settings(restored, key)
    new_audit = AuditLog(new.audit_db_path)
    report = new_audit.verify()
    checks["audit_chain_valid"] = bool(report["valid"])
    checks["audit_events_preserved"] = report["events_checked"] == events_before
    checks["tasks_preserved"] = {t.id for t in tasks} == {
        t.id for t in TaskOrchestrator(new.task_db_path, new_audit).list(limit=100)}
    new_memory = SQLiteMemoryStore(new.memory_db_path, cipher=cipher)
    checks["memory_searchable"] = bool(new_memory.search("drill public"))
    revealed = new_memory.reveal(secret["id"])
    checks["memory_secret_decrypts"] = (
        revealed is not None and revealed["content"] == "drill secret note")
    checks["evidence_verifies"] = EvidenceStore(new.evidence_dir).verify(evidence_id)
    checks["signing_key_preserved"] = envelopes.public_key_b64(
        envelopes.load_or_create_private_key(new.remote_signing_key_path)) == pubkey
    checks["verify_reported_ok"] = bool(verification["ok"])

    refused: dict[str, bool] = {}
    for label, attempt in {
        "wrong_passphrase": lambda: restore_backup(archive, work / "r2", "not the passphrase"),
        "no_passphrase": lambda: restore_backup(archive, work / "r3", None),
        "non_empty_target": lambda: restore_backup(archive, restored, PASSPHRASE),
    }.items():
        try:
            attempt()
            refused[label] = False
        except BackupError:
            refused[label] = True
    tampered = backups / "tampered.tar.gz.enc"
    blob = bytearray(archive.read_bytes())
    blob[len(blob) // 2] ^= 0xFF
    tampered.write_bytes(bytes(blob))
    try:
        restore_backup(tampered, work / "r4", PASSPHRASE)
        refused["tampered_archive"] = False
    except BackupError:
        refused["tampered_archive"] = True

    rto = restore["restore_seconds"]
    ok = all(checks.values()) and all(refused.values()) and rto <= rto_budget_seconds
    return {
        "ok": ok, "checks": checks, "refused": refused,
        "backup_seconds": round(backup_seconds, 3), "restore_seconds": rto,
        "rto_budget_seconds": rto_budget_seconds, "archive_bytes": archive.stat().st_size,
        "audit_events": events_before,
    }
