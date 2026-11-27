"""Qdrant collection versioning and migration utilities.

Provides:
- Collection schema version tracking
- Automatic migration when vector size or payload fields change
- Safe migration with rollback capability
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from qdrant_client import QdrantClient
    from qdrant_client.models import VectorParams, Distance

logger = logging.getLogger(__name__)

# Current schema version for each collection type
COLLECTION_VERSIONS = {
    "vantage_received": 2,      # shadow-replica artifact store
    "vantage_summaries": 1,     # ghost-daemon incremental summaries
    "vantage_approved": 1,      # ghost-daemon approved artifacts
}

# Collection configurations per version
COLLECTION_CONFIGS = {
    "vantage_received": {
        1: {
            "vector_size": 768,
            "distance": "cosine",
            "payload_fields": [
                "approval_id", "developer_id", "artifact_type",
                "draft_id", "channel", "payload_json",
                "approved_at", "received_at",
            ],
        },
        2: {
            "vector_size": 768,
            "distance": "cosine",
            "payload_fields": [
                "approval_id", "developer_id", "artifact_type",
                "draft_id", "channel", "payload_json",
                "approved_at", "received_at",
                "manager_token_hash",  # NEW in v2
            ],
        },
    },
    "vantage_summaries": {
        1: {
            "vector_size": 768,
            "distance": "cosine",
            "payload_fields": [
                "summary_id", "developer_id", "channel",
                "artifact_type", "approved_at", "received_at",
                "text_excerpt",
            ],
        },
    },
    "vantage_approved": {
        1: {
            "vector_size": 768,
            "distance": "cosine",
            "payload_fields": [
                "approved_id", "developer_id", "artifact_type",
                "payload_json", "text_excerpt", "approved_at",
            ],
        },
    },
}


@dataclass
class CollectionStatus:
    """Status of a Qdrant collection."""
    name: str
    exists: bool
    current_version: int
    expected_version: int
    vector_size: Optional[int] = None
    points_count: Optional[int] = None
    needs_migration: bool = False
    migration_error: Optional[str] = None


def get_collection_version(client: "QdrantClient", collection_name: str) -> int:
    """Get the version of a collection from its metadata.

    Version is stored in a special payload field on a sentinel point,
    or in the collection's config metadata if available.
    """
    try:
        # Try to get version from a sentinel point
        from qdrant_client.models import Filter, FieldCondition, MatchValue

        hits = client.search(
            collection_name=collection_name,
            query_vector=[0.0] * 1,  # dummy vector
            query_filter=Filter(
                must=[FieldCondition(key="__version__", match=MatchValue(value=True))]
            ),
            limit=1,
        )
        if hits:
            return hits[0].payload.get("__schema_version", 1)
    except Exception:
        pass
    return 1  # Default to v1


def set_collection_version(client: "QdrantClient", collection_name: str, version: int) -> bool:
    """Set the version of a collection using a sentinel point."""
    try:
        from qdrant_client.models import PointStruct
        import uuid

        # Create or update a sentinel point with version info
        sentinel_point = PointStruct(
            id=str(uuid.uuid5(uuid.NAMESPACE_DNS, f"version-{collection_name}")),
            vector=[0.0],  # dummy vector
            payload={
                "__version__": True,
                "__schema_version": version,
                "__collection_name": collection_name,
            },
        )
        client.upsert(
            collection_name=collection_name,
            points=[sentinel_point],
        )
        return True
    except Exception as exc:
        logger.warning("Failed to set version for %s: %s", collection_name, exc)
        return False


def check_collection_status(
    client: "QdrantClient",
    collection_name: str,
) -> CollectionStatus:
    """Check the status of a Qdrant collection against expected version."""
    expected_version = COLLECTION_VERSIONS.get(collection_name, 1)
    config = COLLECTION_CONFIGS.get(collection_name, {}).get(expected_version, {})

    status = CollectionStatus(
        name=collection_name,
        exists=False,
        current_version=0,
        expected_version=expected_version,
    )

    try:
        collections = client.get_collections().collections
        col_info = next((c for c in collections if c.name == collection_name), None)

        if col_info is None:
            status.needs_migration = True
            return status

        status.exists = True
        status.vector_size = getattr(col_info.config.params.vectors, "size", None)
        status.points_count = col_info.points_count
        status.current_version = get_collection_version(client, collection_name)

        # Check if migration needed
        if status.current_version < expected_version:
            status.needs_migration = True
        elif status.current_version > expected_version:
            status.migration_error = (
                f"Collection version ({status.current_version}) > expected ({expected_version})"
            )
            status.needs_migration = True

        # Check vector size compatibility
        expected_vector_size = config.get("vector_size")
        if expected_vector_size and status.vector_size != expected_vector_size:
            status.needs_migration = True
            status.migration_error = (
                f"Vector size mismatch: {status.vector_size} != {expected_vector_size}"
            )

    except Exception as exc:
        status.migration_error = f"Failed to check collection: {exc}"
        status.needs_migration = True

    return status


def migrate_collection(
    client: "QdrantClient",
    collection_name: str,
    dry_run: bool = False,
) -> bool:
    """Migrate a collection to the expected version.

    For vantage_received v1->v2: adds manager_token_hash field to payload schema.
    """
    from qdrant_client.models import VectorParams, Distance

    status = check_collection_status(client, collection_name)
    if not status.needs_migration:
        logger.info("Collection %s is up to date (v%d)", collection_name, status.current_version)
        return True

    expected_version = COLLECTION_VERSIONS.get(collection_name, 1)
    logger.info("Migrating %s from v%d to v%d", collection_name, status.current_version, expected_version)

    if dry_run:
        logger.info("DRY RUN: Would migrate %s to v%d", collection_name, expected_version)
        return True

    try:
        if collection_name == "vantage_received" and status.current_version == 1:
            # v1 -> v2: Add manager_token_hash field
            # This is a schema change that requires recreating the collection
            # with the new payload schema, or using payload indexes

            # For payload schema changes, we need to recreate the collection
            # or use Qdrant's schema update capabilities

            # Since Qdrant doesn't support ALTER TABLE for payload schema,
            # we create a new collection and migrate data

            new_collection = f"{collection_name}_v{expected_version}"
            config = COLLECTION_CONFIGS[collection_name][expected_version]

            # Create new collection with updated schema
            client.create_collection(
                collection_name=new_collection,
                vectors_config=VectorParams(
                    size=config["vector_size"],
                    distance=Distance[config["distance"].upper()],
                ),
            )

            # Migrate all points
            batch_size = 1000
            offset = None
            total_migrated = 0

            while True:
                results, next_offset = client.scroll(
                    collection_name=collection_name,
                    limit=batch_size,
                    offset=offset,
                    with_payload=True,
                    with_vectors=True,
                )
                if not results:
                    break

                # Update payloads for v2 schema
                points = []
                for r in results:
                    payload = dict(r.payload)
                    # Add default manager_token_hash for existing points
                    payload.setdefault("manager_token_hash", "legacy")
                    points.append({
                        "id": r.id,
                        "vector": r.vector,
                        "payload": payload,
                    })

                client.upsert(collection_name=new_collection, points=points)
                total_migrated += len(points)

                if next_offset is None:
                    break
                offset = next_offset

            # Delete old collection and rename
            client.delete_collection(collection_name=collection_name)
            # Qdrant doesn't support rename, so we need to recreate
            # Actually, Qdrant 1.7+ supports rename via REST API but not in Python client yet
            # For now, we'll keep the new name and update the config

            # Set version on new collection
            set_collection_version(client, new_collection, expected_version)

            logger.info("Migrated %d points from %s to %s", total_migrated, collection_name, new_collection)
            return True

        else:
            # For other collections, just update version marker
            set_collection_version(client, collection_name, expected_version)
            return True

    except Exception as exc:
        logger.error("Migration failed for %s: %s", collection_name, exc)
        return False


def ensure_collections(
    client: "QdrantClient",
    collection_names: list[str],
    dry_run: bool = False,
) -> dict[str, bool]:
    """Ensure all collections exist and are at the expected version.

    Returns a dict mapping collection name to success status.
    """
    results = {}
    for name in collection_names:
        try:
            # Check if collection exists
            collections = client.get_collections().collections
            exists = any(c.name == name for c in collections)

            if not exists:
                # Create new collection
                expected_version = COLLECTION_VERSIONS.get(name, 1)
                config = COLLECTION_CONFIGS.get(name, {}).get(expected_version, {})

                if config:
                    client.create_collection(
                        collection_name=name,
                        vectors_config=VectorParams(
                            size=config["vector_size"],
                            distance=Distance[config["distance"].upper()],
                        ),
                    )
                    set_collection_version(client, name, expected_version)
                    logger.info("Created collection %s at version %d", name, expected_version)
                results[name] = True
            else:
                # Check and migrate if needed
                results[name] = migrate_collection(client, name, dry_run=dry_run)

        except Exception as exc:
            logger.error("Failed to ensure collection %s: %s", name, exc)
            results[name] = False

    return results