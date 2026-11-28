"""Memory lifecycle: provenance, retention, encryption, verified deletion, backup/restore."""
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from auth_helpers import ADMIN_HEADERS, API_HEADERS, API_PRINCIPAL
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from jarvis_core import main, memory_cli
from jarvis_core.config import Settings
from jarvis_core.main import app
from jarvis_core.memory import (
    REDACTED,
    BackupError,
    DecryptionError,
    EncryptionUnavailable,
    MemoryCipher,
    MemoryCreate,
    RetentionPolicy,
    SQLiteMemoryStore,
    restore_backup,
)
from jarvis_core.semantic import HashingEmbedder, run_evaluation, semantic_search
from jarvis_core.storage import SQLAlchemyMemoryStore, memory_metadata

api = TestClient(app, headers=API_HEADERS)
admin = TestClient(app, headers=ADMIN_HEADERS)
T0 = datetime(2030, 1, 1, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path: Path, clock: Clock) -> SQLiteMemoryStore:
    return SQLiteMemoryStore(
        str(tmp_path / "m.db"),
        retention=RetentionPolicy(session_seconds=60, standard_seconds=3600),
        cipher=MemoryCipher.from_key(MemoryCipher.generate_key()),
        clock=clock,
    )


def test_provenance_is_stored_validated_and_stamped_by_the_server():
    created = api.post("/v1/memory", json={
        "content": "provenance-stamp-check",
        "provenance": {"origin": "forged", "actor": "root", "ticket": "T-1"},
    }).json()
    assert created["provenance"] == {"origin": "api", "actor": API_PRINCIPAL, "ticket": "T-1"}
    assert created["expires_at"]
    for bad in ({"Bad Key": "x"}, {"k": "v" * 201}, {f"k{i}": "v" for i in range(11)}):
        assert api.post("/v1/memory", json={"content": "x", "provenance": bad}).status_code == 422


def test_retention_classes_expire_and_expired_records_are_never_returned(store, clock):
    session = store.add(MemoryCreate(content="session note", retention="session"))
    standard = store.add(MemoryCreate(content="standard note", retention="standard"))
    forever = store.add(MemoryCreate(content="forever note", retention="long_term"))
    assert forever["expires_at"] is None
    assert len(store.search()) == 3

    clock.advance(seconds=61)
    assert {item["id"] for item in store.search()} == {standard["id"], forever["id"]}
    assert store.search("session") == []
    assert session["id"] not in {item["id"] for item in store.export_all()}
    assert store.reveal(session["id"]) is None
    assert store.verify_deleted(session["id"])["in_primary_store"] is True  # not yet purged

    assert store.purge_expired() == 1
    check = store.verify_deleted(session["id"])
    assert check["clean"] and check["ledger"]["reason"] == "expired"
    assert store.purge_expired() == 0
    clock.advance(hours=2)
    assert store.purge_expired() == 1
    assert [item["id"] for item in store.search()] == [forever["id"]]


def test_sensitive_records_are_encrypted_redacted_and_not_searchable(tmp_path, store):
    secret = store.add(MemoryCreate(content="the vault code is 8675309", sensitive=True))
    assert secret["content"] == REDACTED and secret["sensitive"] is True
    assert store.search("vault") == [] and store.search("8675309") == []
    assert [item["content"] for item in store.search()] == [REDACTED]
    assert [item["content"] for item in store.export_all()] == [REDACTED]
    assert "8675309" not in Path(store.database_path).read_bytes().decode("latin-1")
    assert store.reveal(secret["id"])["content"] == "the vault code is 8675309"
    assert store.indexable() == []

    with closing_connection(store) as connection:
        stored = connection.execute("SELECT content FROM memories").fetchone()[0]
        assert stored.startswith("enc:v1:")
        flipped = stored[:-4] + ("AAAA" if not stored.endswith("AAAA") else "BBBB")
        connection.execute("UPDATE memories SET content = ?", (flipped,))
        connection.commit()
    with pytest.raises(DecryptionError):
        store.reveal(secret["id"])


def closing_connection(store):
    from contextlib import closing

    return closing(sqlite3.connect(store.database_path))


def test_sensitive_writes_fail_closed_without_a_key_and_wrong_key_cannot_read(tmp_path, store):
    keyless = SQLiteMemoryStore(str(tmp_path / "keyless.db"))
    with pytest.raises(EncryptionUnavailable):
        keyless.add(MemoryCreate(content="secret", sensitive=True))
    stored = store.add(MemoryCreate(content="private", sensitive=True))
    other = SQLiteMemoryStore(
        store.database_path, cipher=MemoryCipher.from_key(MemoryCipher.generate_key())
    )
    with pytest.raises(DecryptionError):
        other.reveal(stored["id"])
    with pytest.raises(EncryptionUnavailable):
        SQLiteMemoryStore(store.database_path).reveal(stored["id"])
    with pytest.raises(ValueError):
        MemoryCipher.from_key("not-base64-32-bytes")
    with pytest.raises(DecryptionError):
        store.cipher.decrypt("plain text")


def test_delete_removes_primary_index_cache_and_leaves_no_plaintext(store):
    needle = "zebra-unique-phrase-for-deletion"
    kept = store.add(MemoryCreate(content="a harmless neighbour record"))
    doomed = store.add(MemoryCreate(content=f"{needle} remember this"))
    assert [i["id"] for i in store.search("zebra unique")] == [doomed["id"]]  # primes the cache
    assert store.verify_deleted(doomed["id"])["in_cache"] is True

    assert store.delete(doomed["id"]) is True
    assert store.delete(doomed["id"]) is False
    check = store.verify_deleted(doomed["id"])
    assert check == {
        "id": doomed["id"], "in_primary_store": False, "in_search_index": False,
        "in_cache": False, "ledger": check["ledger"], "clean": True,
    }
    assert check["ledger"]["reason"] == "user"
    assert store.search("zebra unique") == []
    assert [i["id"] for i in store.search()] == [kept["id"]]
    assert needle not in Path(store.database_path).read_bytes().decode("latin-1")


def test_backup_restore_drill_reapplies_deletions_and_refuses_tampering(tmp_path, store, clock):
    first = store.add(MemoryCreate(content="alpha record", retention="long_term"))
    second = store.add(MemoryCreate(content="bravo record", retention="long_term"))
    secret = store.add(
        MemoryCreate(content="charlie secret", sensitive=True, retention="long_term")
    )
    backup_path = tmp_path / "backups" / "mem.bak"
    manifest = store.backup(str(backup_path))
    assert manifest["records"] == 3 and manifest["encrypted_records"] == 1
    assert (backup_path.stat().st_mode & 0o777) == 0o600
    with pytest.raises(BackupError):
        store.backup(str(backup_path))  # never overwrite

    # Changes after the backup: a new record, and a deletion that must survive restore.
    store.add(MemoryCreate(content="delta later", retention="long_term"))
    assert store.delete(second["id"])

    result = restore_backup(str(backup_path), store.database_path)
    assert result["reapplied_deletions"] == 1 and result["restored_records"] == 2
    restored = SQLiteMemoryStore(store.database_path, cipher=store.cipher, clock=clock)
    ids = {item["id"] for item in restored.export_all()}
    assert ids == {first["id"], secret["id"]}  # `later` was after the backup; `second` stays gone
    assert restored.search("bravo") == [] and restored.verify_deleted(second["id"])["clean"]
    assert restored.search("alpha")[0]["id"] == first["id"]
    assert restored.reveal(secret["id"])["content"] == "charlie secret"
    # Ids are not recycled even though the restored sequence was older.
    fresh = restored.add(MemoryCreate(content="epsilon"))
    assert fresh["id"] > second["id"]  # a deleted id is never handed out again
    with closing_connection(restored) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not list(Path(store.database_path).parent.glob("*.restore"))

    tampered = tmp_path / "tampered.bak"
    tampered.write_bytes(backup_path.read_bytes())
    (tmp_path / "tampered.bak.manifest.json").write_text(
        (tmp_path / "backups" / "mem.bak.manifest.json").read_text()
    )
    with tampered.open("r+b") as handle:
        handle.seek(2048)
        handle.write(b"\xff\xff\xff\xff")
    with pytest.raises(BackupError, match="checksum"):
        restore_backup(str(tampered), store.database_path)
    with pytest.raises(BackupError, match="missing"):
        restore_backup(str(tmp_path / "nope.bak"), store.database_path)
    (tmp_path / "bad.bak").write_bytes(b"x")
    (tmp_path / "bad.bak.manifest.json").write_text(json.dumps({"format": "other"}))
    with pytest.raises(BackupError, match="unrecognised"):
        restore_backup(str(tmp_path / "bad.bak"), store.database_path)


def test_legacy_database_is_migrated_and_indexed(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL,
               kind TEXT NOT NULL, source TEXT NOT NULL, confidence REAL NOT NULL,
               retention TEXT NOT NULL, created_at TEXT NOT NULL)"""
        )
        connection.execute(
            "INSERT INTO memories VALUES (1, 'legacy phoenix note', 'episodic', 'user', 1.0, "
            "'standard', '2029-01-01T00:00:00+00:00')"
        )
    store = SQLiteMemoryStore(str(path))
    found = store.search("phoenix")
    assert found[0]["id"] == 1 and found[0]["provenance"] == {} and found[0]["sensitive"] is False


def test_sqlalchemy_store_has_the_same_lifecycle(tmp_path):
    url = f"sqlite:///{tmp_path / 'sa.db'}"
    engine = create_engine(url)
    memory_metadata.create_all(engine)
    clock_store = SQLAlchemyMemoryStore(
        url, engine=engine, retention=RetentionPolicy(session_seconds=-1, standard_seconds=None)
    )
    expired = clock_store.add(MemoryCreate(content="gone already", retention="session",
                                           provenance={"origin": "test"}))
    live = clock_store.add(MemoryCreate(content="still here"))
    assert expired["provenance"] == {"origin": "test"}
    assert [i["id"] for i in clock_store.search()] == [live["id"]]
    assert clock_store.reveal(expired["id"]) is None
    assert clock_store.indexable() == [(live["id"], "still here")]
    assert clock_store.purge_expired() == 1
    assert clock_store.verify_deleted(expired["id"])["ledger"]["reason"] == "expired"
    assert clock_store.verify_deleted(live["id"])["clean"] is False
    assert clock_store.delete(live["id"]) and clock_store.verify_deleted(live["id"])["clean"]
    with pytest.raises(EncryptionUnavailable):
        clock_store.add(MemoryCreate(content="x", sensitive=True))
    assert clock_store.export_all() == []


def test_api_sensitive_flow_reveal_is_admin_only_and_audited(monkeypatch):
    monkeypatch.setattr(main.memory_store, "cipher", None)
    refused = api.post("/v1/memory", json={"content": "api secret", "sensitive": True})
    assert refused.status_code == 422 and "ENCRYPTION_KEY" in refused.json()["detail"]

    key = MemoryCipher.from_key(MemoryCipher.generate_key())
    monkeypatch.setattr(main.memory_store, "cipher", key)
    created = api.post(
        "/v1/memory", json={"content": "api secret 424242", "sensitive": True}
    ).json()
    assert created["content"] == REDACTED
    assert api.get("/v1/memory", params={"q": "424242"}).json()["count"] == 0
    assert api.get(f"/v1/memory/{created['id']}/reveal").status_code == 403
    revealed = admin.get(f"/v1/memory/{created['id']}/reveal")
    assert revealed.json()["content"] == "api secret 424242"
    assert any(
        e["subject"] == str(created["id"])
        for e in main.audit_log.events(limit=50, event_type="memory.revealed")
    )
    assert admin.get("/v1/memory/999999/reveal").status_code == 404
    assert api.delete(f"/v1/memory/{created['id']}").status_code == 200
    assert api.get(f"/v1/memory/{created['id']}/verify-deleted").json()["clean"] is True


def test_api_purge_is_admin_only():
    assert api.post("/v1/memory/purge").status_code == 403
    assert admin.post("/v1/memory/purge").json()["purged"] >= 0


def test_hashing_embedder_ranks_related_text_and_evaluation_gate_passes(tmp_path):
    report = run_evaluation()
    assert report["passed"] is True and report["privacy_leaks"] == 0
    assert report["recall_at_k"] >= 0.8

    store = SQLiteMemoryStore(str(tmp_path / "s.db"))
    store.add(MemoryCreate(content="Dentist appointment on Monday morning"))
    store.add(MemoryCreate(content="Recipe for lentil soup with carrots"))
    top = semantic_search(store, "lentil soup recipe", HashingEmbedder(), limit=1)
    assert "lentil" in top[0]["content"]
    assert semantic_search(store, "zzzz qqqq", limit=3) == []


def test_a_failing_embedder_does_not_pass_the_gate():
    class Constant:
        def embed(self, text):
            return [1.0] + [0.0] * 511

    class Leaky(HashingEmbedder):
        pass

    report = run_evaluation(Constant())
    assert report["passed"] is False  # everything scores equally, so recall is not met
    assert run_evaluation(Leaky())["passed"] is True


def test_semantic_endpoint_is_gated(monkeypatch):
    monkeypatch.setattr(main.state, "semantic_enabled", False)
    assert api.get("/v1/memory/semantic", params={"q": "x"}).status_code == 409
    api.post(
        "/v1/memory",
        json={"content": "semantic gate sentinel ocelot", "retention": "long_term"},
    )
    monkeypatch.setattr(main.state, "semantic_enabled", True)
    found = api.get("/v1/memory/semantic", params={"q": "ocelot sentinel"}).json()
    assert found["count"] >= 1 and "ocelot" in found["items"][0]["content"]


def test_startup_runs_the_gate_and_purges(monkeypatch):
    monkeypatch.setattr(main.settings, "semantic_retrieval", True)
    monkeypatch.setattr(main.settings, "memory_purge_interval_seconds", 1)
    monkeypatch.setattr(main.state, "semantic_enabled", False)
    with TestClient(app, headers=API_HEADERS) as client:
        assert main.state.semantic_enabled is True
        assert client.get("/health").status_code == 200
    assert main.audit_log.events(limit=5, event_type="memory.semantic_gate")


def test_cli_backup_verify_purge_and_restore(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(memory_cli.settings, "memory_db_path", str(tmp_path / "cli.db"))
    monkeypatch.setattr(memory_cli.settings, "memory_encryption_key", None)
    store = memory_cli._store()
    record = store.add(MemoryCreate(content="cli record", retention="long_term"))
    destination = str(tmp_path / "cli.bak")
    assert memory_cli.main(["backup", destination]) == 0
    assert memory_cli.main(["backup", destination]) == 2  # refuses to overwrite
    assert memory_cli.main(["purge"]) == 0
    assert memory_cli.main(["verify-deletion", str(record["id"])]) == 1  # still present
    store.delete(record["id"])
    assert memory_cli.main(["verify-deletion", str(record["id"])]) == 0
    assert memory_cli.main(["restore", destination]) == 0
    assert memory_cli._store().search("cli record") == []  # deletion survived the restore
    assert "reapplied_deletions" in capsys.readouterr().out


def test_memory_settings_are_validated():
    with pytest.raises(ValueError):
        Settings(api_token="t" * 40, memory_encryption_key="nope")
    with pytest.raises(ValueError):
        Settings(api_token="t" * 40, memory_session_ttl_seconds=-1)
    ok = Settings(api_token="t" * 40, memory_encryption_key=MemoryCipher.generate_key())
    assert ok.memory_encryption_key
