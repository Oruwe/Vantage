"""Backup/restore utilities for ghost-daemon storage.

Handles both SQLite (vantage.db) and Qdrant (vantage_summaries, vantage_approved).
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
    from ghost_daemon.storage.qdrant_store import QdrantStore

logger = logging.getLogger(__name__)

# Tables in vantage.db that need to be backed up
SQLITE_TABLES = [
    "digest_drafts",
    "subscribers",
    "token_history",
    "scrubber_hits",
    "scrubber_overrides",
    "_schema_version",
]

# Qdrant collections
QDRANT_COLLECTIONS = ["vantage_summaries", "vantage_approved"]


def backup_sqlite(db_path: Path, out_dir: Path) -> Path:
    """Export SQLite database to JSON files (one per table)."""
    out_dir.mkdir(parents=True, exist_ok=True)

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
    db_copy = out_dir / "vantage.db"
    shutil.copy2(db_path, db_copy)
    return out_dir


def restore_sqlite(backup_dir: Path, db_path: Path) -> None:
    """Restore SQLite database from backup."""
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # First try to restore from raw database copy (exact)
    db_copy = backup_dir / "vantage.db"
    if db_copy.exists():
        shutil.copy2(db_copy, db_path)
        logger.info("Restored vantage.db from raw copy")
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

            # Get column names from first row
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


def backup_qdrant(qdrant_store: "QdrantStore", out_dir: Path) -> None:
    """Export Qdrant collections to JSONL files."""
    if not qdrant_store._ensure_client():
        logger.warning("Qdrant not available, skipping backup")
        return

    out_dir.mkdir(parents=True, exist_ok=True)


    for col in QDRANT_COLLECTIONS:
        out_file = out_dir / f"{col}.jsonl"
        count = 0
        try:
            # Scroll through all points
            offset = None
            while True:
                results, next_offset = qdrant_store._client.scroll(
                    collection_name=col,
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

            logger.info("Backed up Qdrant collection %s (%d points)", col, count)
        except Exception as exc:
            logger.warning("Failed to backup Qdrant collection %s: %s", col, exc)


def restore_qdrant(qdrant_store: "QdrantStore", backup_dir: Path) -> None:
    """Restore Qdrant collections from JSONL files."""
    if not qdrant_store._ensure_client():
        logger.warning("Qdrant not available, skipping restore")
        return

    from qdrant_client.models import PointStruct

    for col in QDRANT_COLLECTIONS:
        jsonl_file = backup_dir / f"{col}.jsonl"
        if not jsonl_file.exists():
            logger.debug("No backup file for %s, skipping", col)
            continue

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
                qdrant_store._client.upsert(
                    collection_name=col,
                    points=points,
                )
                logger.info("Restored Qdrant collection %s (%d points)", col, len(points))
            except Exception as exc:
                logger.warning("Failed to restore Qdrant collection %s: %s", col, exc)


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
    # Find the backup directory inside
    for item in extract_dir.iterdir():
        if item.is_dir():
            return item
    return extract_dir


def backup_all(
    sqlite_db: Path,
    qdrant_store: "QdrantStore | None",
    out_dir: Path,
    archive: bool = True,
) -> Path:
    """Complete backup of ghost-daemon state.

    Returns the path to the archive (if archive=True) or backup directory.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_name = f"vantage_backup_{timestamp}"
    backup_path = out_dir / backup_name

    logger.info("Starting backup to %s", backup_path)
    backup_path.mkdir(parents=True, exist_ok=True)

    # Backup SQLite
    sqlite_backup_dir = backup_path / "sqlite"
    backup_sqlite(sqlite_db, sqlite_backup_dir)

    # Backup Qdrant
    if qdrant_store:
        qdrant_backup_dir = backup_path / "qdrant"
        backup_qdrant(qdrant_store, qdrant_backup_dir)

    # Metadata
    meta = {
        "version": "1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "components": {
            "sqlite": True,
            "qdrant": qdrant_store is not None,
        },
    }
    (backup_path / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    if archive:
        archive_path = out_dir / f"{backup_name}.tar.gz"
        create_archive(backup_path, archive_path)
        # Clean up extracted directory
        shutil.rmtree(backup_path)
        logger.info("Backup complete: %s", archive_path)
        return archive_path

    logger.info("Backup complete: %s", backup_path)
    return backup_path


def restore_all(
    source: Path,
    sqlite_db: Path,
    qdrant_store: "QdrantStore | None",
    work_dir: Path,
) -> None:
    """Complete restore of ghost-daemon state.

    Args:
        source: Path to archive (.tar.gz) or backup directory
        sqlite_db: Target SQLite database path
        qdrant_store: Target Qdrant store (or None to skip)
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
    if qdrant_store:
        qdrant_backup_dir = backup_dir / "qdrant"
        if qdrant_backup_dir.exists():
            restore_qdrant(qdrant_store, qdrant_backup_dir)

    logger.info("Restore complete")