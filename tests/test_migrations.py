"""Alembic migrations stay in step with the SQLAlchemy table definitions."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from jarvis_core.memory import MemoryCreate
from jarvis_core.storage import SQLAlchemyMemoryStore, memory_metadata

ROOT = Path(__file__).resolve().parent.parent


def _config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def test_upgrade_matches_metadata_and_downgrade_round_trips(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    monkeypatch.setenv("JARVIS_DATABASE_URL", url)
    command.upgrade(_config(), "head")

    inspector = inspect(create_engine(url))
    for table in memory_metadata.sorted_tables:
        migrated = {column["name"] for column in inspector.get_columns(table.name)}
        assert migrated == {column.name for column in table.columns}, table.name

    store = SQLAlchemyMemoryStore(url)
    saved = store.add(MemoryCreate(content="migrated schema works", provenance={"origin": "t"}))
    assert store.search("migrated")[0]["id"] == saved["id"]

    command.downgrade(_config(), "0001_create_memories")
    columns = {c["name"] for c in inspect(create_engine(url)).get_columns("memories")}
    assert "provenance" not in columns and "expires_at" not in columns
    command.upgrade(_config(), "head")
