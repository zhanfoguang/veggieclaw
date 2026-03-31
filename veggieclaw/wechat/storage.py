from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Iterable, Optional


def upsert_source(
    conn: sqlite3.Connection,
    *,
    source_type: str,
    name: str,
    account_identifier: Optional[str],
    auth_config: Optional[Dict[str, Any]] = None,
    store_id: int = 1,
) -> int:
    row = conn.execute(
        "SELECT id FROM sources WHERE type = ? AND name = ?",
        (source_type, name),
    ).fetchone()
    auth_json = json.dumps(auth_config, ensure_ascii=False) if auth_config else None
    if row:
        conn.execute(
            """
            UPDATE sources
            SET account_identifier = ?, auth_config = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (account_identifier, auth_json, row["id"]),
        )
        return int(row["id"])

    cursor = conn.execute(
        """
        INSERT INTO sources (type, name, account_identifier, auth_config, store_id)
        VALUES (?, ?, ?, ?, ?)
        """,
        (source_type, name, account_identifier, auth_json, store_id),
    )
    return int(cursor.lastrowid)


def upsert_materials(
    conn: sqlite3.Connection,
    *,
    source_id: int,
    platform: str,
    items: Iterable[Dict[str, Any]],
    store_id: int = 1,
) -> int:
    inserted = 0
    for item in items:
        metadata_json = json.dumps(item, ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO materials (
                source_id, external_id, platform, title, author, url, published_at,
                metadata_json, updated_at, store_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)
            ON CONFLICT(platform, url) DO UPDATE SET
                title = excluded.title,
                author = excluded.author,
                published_at = excluded.published_at,
                metadata_json = excluded.metadata_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                source_id,
                item.get("aid") or item.get("appmsgid"),
                platform,
                item.get("title") or "",
                item.get("author_name") or item.get("author"),
                item.get("link") or item.get("url") or "",
                item.get("create_time") or item.get("published_at"),
                metadata_json,
                store_id,
            ),
        )
        inserted += 1
    return inserted
