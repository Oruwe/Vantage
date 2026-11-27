"""Backup/restore utilities for shadow-replica storage.

Handles both SQLite (chat_memory.db) and Qdrant (vantage_received).
"""
from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shadow_replica.storage.received_store import ReceivedStore

logger = logging.getLogger(__name__)

# Tables in chat_memory.db
SQLITE_TABLES = [
    "conversations",
    "conversation_turns",
    "_schema_version",
]

# Qdrant collection
QDRANT_COLLECTION = "vantage_received"


def backup_sqlite(db_path: Path, out_dir: Path) -> Path:
    """Export SQLite database to JSON files (one per table)."""
    out_dir.mkdir(parents=True, exist_ok=True)

    if not db_path.exists():
        logger.warning("SQLite database not found at %s", db_path)
        return out_dir

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row

        for table in SQLITE_TABLES:
            try:
                rows = conn.execute(f"SELECT * FROM {table}").fetchall()
                data = [dict(row) for row in rows]
                out_file = out_dir / f"{table}.json"
                out_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                logger.info("Backed up table %s (%d rows)", table, len(data))
            except sqlite3.OperationalError as exc:
                logger.debug("Table %s not found or empty: %s", table, exc)

    # Also copy the raw database file for exact restore
    db_copy = out_dir / "chat_memory.db"
    shutil.copy2(db_path, db_copy)
    return out_dir


def restore_sqlite(backup_dir: Path, db_path: Path) -> None:
    """Restore SQLite database from backup."""
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # First try to restore from raw database copy (exact)
    db_copy = backup_dir / "chat_memory.db"
    if db_copy.exists():
        shutil.copy2(db_copy, db_path)
        logger.info("Restored chat_memory.db from raw copy")
        return

    # Fallback: recreate from JSON exports
    from sqlmodel import SQLModel, create_engine

    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    SQLModel.metadata.create_all(engine)

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row

        for table in SQLITE_TABLES:
            json_file = backup_dir / f"{table}.json"
            if not json_file.exists():
                continue
            rows = json.loads(json_file.read_text(encoding="utf-8"))
            if not rows:
                continue

            cols = list(rows[0].keys())
            placeholders = ", ".join(["?"] * len(cols))
            col_names = ", ".join(cols)

            for row in rows:
                values = [row[c] for c in cols]
                conn.execute(
                    f"INSERT OR REPLACE INTO {table} ({col_names}) VALUES ({placeholders})",
                    values,
                )
            logger.info("Restored table %s (%d rows)", table, len(rows))
        conn.commit()


def backup_qdrant(received_store: "ReceivedStore", out_dir: Path) -> None:
    """Export Qdrant collection to JSONL file."""
    if not received_store._ensure_client():
        logger.warning("Qdrant not available, skipping backup")
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{QDRANT_COLLECTION}.jsonl"
    count = 0

    try:
        offset = None
        while True:
            results, next_offset = received_store._client.scroll(
                collection_name=QDRANT_COLLECTION,
                limit=1000,
                offset=offset,
                with_payload=True,
                with_vectors=True,
            )
            if not results:
                break

            with out_file.open("a", encoding="utf-8") as f:
                for r in results:
                    point = {
                        "id": str(r.id),
                        "vector": r.vector,
                        "payload": r.payload,
                    }
                    f.write(json.dumps(point, ensure_ascii=False) + "\n")
                    count += 1

            if next_offset is None:
                break
            offset = next_offset

        logger.info("Backed up Qdrant collection %s (%d points)", QDRANT_COLLECTION, count)
    except Exception as exc:
        logger.warning("Failed to backup Qdrant collection %s: %s", QDRANT_COLLECTION, exc)


def restore_qdrant(received_store: "ReceivedStore", backup_dir: Path) -> None:
    """Restore Qdrant collection from JSONL file."""
    if not received_store._ensure_client():
        logger.warning("Qdrant not available, skipping restore")
        return

    from qdrant_client.models import PointStruct

    jsonl_file = backup_dir / f"{QDRANT_COLLECTION}.jsonl"
    if not jsonl_file.exists():
        logger.debug("No backup file for %s, skipping", QDRANT_COLLECTION)
        return

    points = []
    with jsonl_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            point = json.loads(line)
            points.append(PointStruct(
                id=point["id"],
                vector=point["vector"],
                payload=point["payload"],
            ))

    if points:
        try:
            received_store._client.upsert(
                collection_name=QDRANT_COLLECTION,
                points=points,
            )
            logger.info("Restored Qdrant collection %s (%d points)", QDRANT_COLLECTION, len(points))
        except Exception as exc:
            logger.warning("Failed to restore Qdrant collection %s: %s", QDRANT_COLLECTION, exc)


def create_archive(backup_dir: Path, archive_path: Path) -> None:
    """Create a compressed tar.gz archive of the backup directory."""
    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(backup_dir, arcname=backup_dir.name)
    logger.info("Created archive: %s (%.1f MB)", archive_path, archive_path.stat().st_size / 1e6)


def extract_archive(archive_path: Path, extract_dir: Path) -> Path:
    """Extract a compressed tar.gz archive."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(extract_dir)
    for item in extract_dir.iterdir():
        if item.is_dir():
            return item
    return extract_dir


def backup_all(
    sqlite_db: Path,
    received_store: "ReceivedStore | None",
    out_dir: Path,
    archive: bool = True,
) -> Path:
    """Complete backup of shadow-replica state.

    Returns the path to the archive (if archive=True) or backup directory.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_name = f"shadow_replica_backup_{timestamp}"
    backup_path = out_dir / backup_name

    logger.info("Starting backup to %s", backup_path)
    backup_path.mkdir(parents=True, exist_ok=True)

    # Backup SQLite
    sqlite_backup_dir = backup_path / "sqlite"
    backup_sqlite(sqlite_db, sqlite_backup_dir)

    # Backup Qdrant
    if received_store:
        qdrant_backup_dir = backup_path / "qdrant"
        backup_qdrant(received_store, qdrant_backup_dir)

    # Metadata
    meta = {
        "version": "1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "components": {
            "sqlite": True,
            "qdrant": received_store is not None,
        },
    }
    (backup_path / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    if archive:
        archive_path = out_dir / f"{backup_name}.tar.gz"
        create_archive(backup_path, archive_path)
        shutil.rmtree(backup_path)
        logger.info("Backup complete: %s", archive_path)
        return archive_path

    logger.info("Backup complete: %s", backup_path)
    return backup_path


def restore_all(
    source: Path,
    sqlite_db: Path,
    received_store: "ReceivedStore | None",
    work_dir: Path,
) -> None:
    """Complete restore of shadow-replica state.

    Args:
        source: Path to archive (.tar.gz) or backup directory
        sqlite_db: Target SQLite database path
        received_store: Target ReceivedStore (or None to skip)
        work_dir: Temporary directory for extraction
    """
    logger.info("Starting restore from %s", source)

    # Handle archive
    if source.suffix == ".gz" or source.suffix == ".tgz":
        backup_dir = extract_archive(source, work_dir)
    else:
        backup_dir = source

    # Verify metadata
    meta_file = backup_dir / "meta.json"
    if meta_file.exists():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        logger.info("Backup metadata: %s", meta)

    # Restore SQLite
    sqlite_backup_dir = backup_dir / "sqlite"
    if sqlite_backup_dir.exists():
        restore_sqlite(sqlite_backup_dir, sqlite_db)

    # Restore Qdrant
    if received_store:
        qdrant_backup_dir = backup_dir / "qdrant"
        if qdrant_backup_dir.exists():
            restore_qdrant(received_store, qdrant_backup_dir)

    logger.info("Restore complete")