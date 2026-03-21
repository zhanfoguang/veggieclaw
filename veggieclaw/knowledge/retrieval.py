"""Knowledge base retrieval using SQLite FTS5."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import DEFAULT_DB_PATH
from ..db import connect, initialize


def search_materials_fts(
    query: str,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    limit: int = 10,
    platform: Optional[str] = None,
    topic: Optional[str] = None,
    audience: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Full-text search across materials using FTS5.

    Falls back to LIKE search if FTS table is not available or query is empty.
    """
    initialize(db_path)
    with connect(db_path) as conn:
        return _do_search(
            conn, query, limit=limit, platform=platform, topic=topic, audience=audience
        )


def search_materials(
    query: str,
    *,
    conn: sqlite3.Connection,
    limit: int = 10,
    platform: Optional[str] = None,
    topic: Optional[str] = None,
    audience: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Search materials using an existing connection."""
    return _do_search(
        conn, query, limit=limit, platform=platform, topic=topic, audience=audience
    )


def _do_search(
    conn: sqlite3.Connection,
    query: str,
    *,
    limit: int,
    platform: Optional[str],
    topic: Optional[str],
    audience: Optional[str],
) -> List[Dict[str, Any]]:
    params: List[Any] = []
    extra_where: List[str] = []

    if platform:
        extra_where.append("m.platform = ?")
        params.append(platform)

    if topic:
        extra_where.append(
            "(ml.topic_primary LIKE ? OR ml.topic_secondary LIKE ?)"
        )
        params.extend([f"%{topic}%", f"%{topic}%"])

    if audience:
        extra_where.append("ml.audience LIKE ?")
        params.append(f"%{audience}%")

    extra_clause = (" AND " + " AND ".join(extra_where)) if extra_where else ""

    if query.strip():
        try:
            # Escape FTS5 special characters
            fts_query = _escape_fts5(query)
            fts_params = [fts_query] + params + [limit]
            rows = conn.execute(
                f"""
                SELECT
                    m.id,
                    m.title,
                    m.author,
                    m.url,
                    m.platform,
                    m.published_at,
                    m.summary,
                    SUBSTR(m.clean_text, 1, 500) AS excerpt,
                    ml.topic_primary,
                    ml.topic_secondary,
                    ml.audience,
                    ml.style,
                    ml.quality_score,
                    bm25(materials_fts) AS score
                FROM materials_fts
                JOIN materials m ON materials_fts.rowid = m.id
                LEFT JOIN material_labels ml ON ml.material_id = m.id
                WHERE materials_fts MATCH ?
                {extra_clause}
                ORDER BY score
                LIMIT ?
                """,
                fts_params,
            ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.OperationalError:
            pass  # FTS not available or bad query, fall through to LIKE

    # Fallback: LIKE search
    like_pattern = f"%{query}%"
    like_params: List[Any]
    if query.strip():
        like_where = "(m.title LIKE ? OR COALESCE(m.clean_text,'') LIKE ? OR COALESCE(m.summary,'') LIKE ?)"
        like_params = [like_pattern, like_pattern, like_pattern] + params + [limit]
        where_sql = like_where + extra_clause
    else:
        like_params = params + [limit]
        where_sql = ("TRUE" + extra_clause) if extra_clause else "TRUE"

    rows = conn.execute(
        f"""
        SELECT
            m.id,
            m.title,
            m.author,
            m.url,
            m.platform,
            m.published_at,
            m.summary,
            SUBSTR(m.clean_text, 1, 500) AS excerpt,
            ml.topic_primary,
            ml.topic_secondary,
            ml.audience,
            ml.style,
            ml.quality_score,
            0.0 AS score
        FROM materials m
        LEFT JOIN material_labels ml ON ml.material_id = m.id
        WHERE {where_sql}
        ORDER BY m.id DESC
        LIMIT ?
        """,
        like_params,
    ).fetchall()
    return [dict(row) for row in rows]


def get_material_context(
    conn: sqlite3.Connection,
    material_ids: List[int],
    *,
    max_chars_each: int = 1500,
) -> str:
    """Build a context string from specific material IDs for use in prompts."""
    if not material_ids:
        return ""
    placeholders = ",".join("?" * len(material_ids))
    rows = conn.execute(
        f"""
        SELECT title, author, platform, published_at,
               SUBSTR(COALESCE(clean_text, summary, ''), 1, ?) AS text
        FROM materials
        WHERE id IN ({placeholders})
        """,
        [max_chars_each] + list(material_ids),
    ).fetchall()
    parts: List[str] = []
    for row in rows:
        parts.append(
            f"【素材】{row['title']} ({row['platform']} · {row['author'] or '匿名'})\n{row['text']}"
        )
    return "\n\n---\n\n".join(parts)


def _escape_fts5(query: str) -> str:
    """Wrap FTS5 query terms in quotes to avoid syntax errors."""
    tokens = query.strip().split()
    escaped = " ".join(f'"{t}"' for t in tokens if t)
    return escaped or '""'
