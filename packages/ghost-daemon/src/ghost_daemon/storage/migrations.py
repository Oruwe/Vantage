"""Database migration framework for the ghost-daemon.

The daemon uses a single SQLite file (vantage.db) with tables created by:
  - SQLModel metadata (digest_drafts, subscribers, token_history)
  - Raw CREATE TABLE (scrubber_hits, scrubber_overrides)

This module provides a version table + ordered migration functions so schema
changes can be rolled out safely across deployments.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

# Current schema version. Increment when adding a new migration function.
SCHEMA_VERSION = 1

_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    # Version 1: initial schema (created by SQLModel.metadata.create_all +
    # ScrubberHitStore._init). No explicit migration needed for v1.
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

        _ensure_version_table(conn)
        current = _current_version(conn)

        for version in range(current + 1, SCHEMA_VERSION + 1):
            mig = _MIGRATIONS.get(version)
            if mig is None:
                # No explicit migration function — assume the schema is created
                # by the owning module's init (SQLModel.create_all, etc.).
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


# ── Compatibility helpers for modules that create tables directly ──────────────

def ensure_scrubber_tables(db_path: Path | str) -> None:
    """Create scrubber tables if they don't exist.

    Called by ScrubberHitStore.__init__ — idempotent and safe to run
    before or after migrate().
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(path), timeout=5) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS scrubber_hits (
                kind         TEXT    NOT NULL,
                occurred_at  TEXT    NOT NULL,
                file_path    TEXT,
                PRIMARY KEY (kind, occurred_at, file_path)
            );
            CREATE INDEX IF NOT EXISTS idx_scrubber_hits_at ON scrubber_hits(occurred_at);

            CREATE TABLE IF NOT EXISTS scrubber_overrides (
                pattern      TEXT    NOT NULL,
                kind         TEXT    NOT NULL,
                overridden_at TEXT   NOT NULL,
                PRIMARY KEY (pattern, kind)
            );
            """
        )


def ensure_sqlmodel_tables(db_path: Path | str) -> None:
    """Create SQLModel tables (digest_drafts, subscribers, token_history).

    This wraps SQLModel.metadata.create_all and is called by SQLiteStore
    and SubscriberRegistry constructors.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    from sqlmodel import SQLModel, create_engine

    engine = create_engine(f"sqlite:///{path}", echo=False)
    SQLModel.metadata.create_all(engine)