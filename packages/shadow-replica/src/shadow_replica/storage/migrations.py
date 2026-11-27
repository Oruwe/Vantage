"""Database migration framework for the shadow-replica.

Only the manager agent's conversation memory uses SQLite (chat_memory.db).
The main artifact store is Qdrant, which is schema-less.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

# Current schema version. Increment when adding a new migration function.
SCHEMA_VERSION = 2

def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    """v1 → v2: Add model_used column to conversations table.

    Tracks which LLM model was used for the conversation (e.g., "gpt-4o-mini",
    "claude-3-5-sonnet"). Useful for analytics and debugging.
    """
    # Check if conversations table exists (fresh DB may not have it yet)
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='conversations'")
    if not cur.fetchone():
        return  # Table will be created by _init_schema with v2 schema
    # Check if column already exists (idempotent for fresh DBs with v2 schema)
    cur = conn.execute("PRAGMA table_info(conversations)")
    columns = [row[1] for row in cur.fetchall()]
    if "model_used" not in columns:
        conn.execute("ALTER TABLE conversations ADD COLUMN model_used TEXT")
    # Backfill with a sensible default for existing conversations
    conn.execute(
        "UPDATE conversations SET model_used = 'unknown' WHERE model_used IS NULL"
    )


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    # Version 1: initial schema (created by ChatMemory._init_schema)
    # No migration function needed for v1 — it's the baseline.
    2: _migrate_v1_to_v2,
}


def _ensure_version_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS _schema_version (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    # Insert baseline if empty
    cur = conn.execute("SELECT version FROM _schema_version ORDER BY version DESC LIMIT 1")
    row = cur.fetchone()
    if row is None:
        conn.execute("INSERT INTO _schema_version (version) VALUES (0)")


def _current_version(conn: sqlite3.Connection) -> int:
    cur = conn.execute("SELECT version FROM _schema_version ORDER BY version DESC LIMIT 1")
    row = cur.fetchone()
    return row[0] if row else 0


def migrate(db_path: Path | str) -> int:
    """Run any pending migrations. Returns the final schema version.

    Idempotent: safe to call on every startup.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(str(path), isolation_level=None, timeout=5) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")

        _ensure_version_table(conn)
        current = _current_version(conn)

        for version in range(current + 1, SCHEMA_VERSION + 1):
            mig = _MIGRATIONS.get(version)
            if mig is None:
                # No explicit migration function — assume the schema is created
                # by the owning module's init_schema (e.g. ChatMemory).
                # Just bump the version marker.
                conn.execute(
                    "INSERT INTO _schema_version (version) VALUES (?)",
                    (version,),
                )
                continue
            mig(conn)
            conn.execute(
                "INSERT INTO _schema_version (version) VALUES (?)",
                (version,),
            )

        return _current_version(conn)


def current_schema_version(db_path: Path | str) -> int:
    """Read the current schema version without migrating."""
    path = Path(db_path)
    if not path.exists():
        return 0
    try:
        with sqlite3.connect(str(path), timeout=5) as conn:
            _ensure_version_table(conn)
            return _current_version(conn)
    except Exception:
        return 0