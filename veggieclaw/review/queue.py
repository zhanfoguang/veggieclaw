"""Review queue for content versions.

Provides functions to list pending reviews, approve, and reject content.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import DEFAULT_DB_PATH
from ..db import connect, initialize, update_content_review


def list_pending_reviews(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    status: str = "pending_review",
    limit: int = 20,
    platform: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """List content versions awaiting review."""
    initialize(db_path)
    with connect(db_path) as conn:
        return _query_reviews(conn, status=status, limit=limit, platform=platform)


def get_review_detail(
    content_version_id: int,
    *,
    db_path: Path = DEFAULT_DB_PATH,
) -> Optional[Dict[str, Any]]:
    """Get full content and review status for a version."""
    initialize(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                cv.id AS version_id,
                cv.project_id,
                cv.version_no,
                cv.title,
                cv.body,
                cv.outline_json,
                cv.model_name,
                cv.source_refs_json,
                cv.status,
                cv.created_at,
                cp.topic,
                cp.platform,
                cp.target_audience,
                cp.brief_json,
                cr.review_status,
                cr.reviewer,
                cr.review_notes,
                cr.issue_tags,
                cr.reviewed_at,
                cr.created_at AS review_created_at
            FROM content_versions cv
            JOIN content_projects cp ON cp.id = cv.project_id
            LEFT JOIN content_reviews cr ON cr.content_version_id = cv.id
            WHERE cv.id = ?
            """,
            (content_version_id,),
        ).fetchone()
        if row is None:
            return None
        return dict(row)


REVIEW_CHECKPOINTS = (
    "factual",        # 事实是否明显错误
    "platform_risk",  # 是否存在平台风险表达
    "ai_taste",       # 是否有过强 AI 味
    "brand_tone",     # 是否符合品牌与受众语气
    "title_hook",     # 标题与开头是否足够吸引人
)


def approve_review(
    content_version_id: int,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    reviewer: Optional[str] = None,
    notes: Optional[str] = None,
    checkpoints: Optional[Dict[str, str]] = None,
) -> None:
    """Mark a content version as approved.

    checkpoints: dict mapping checkpoint name to result.
      Keys: factual, platform_risk, ai_taste, brand_tone, title_hook
      Values: "pass", "minor_issue", "fail"
    """
    initialize(db_path)
    with connect(db_path) as conn:
        update_content_review(
            conn,
            content_version_id=content_version_id,
            review_status="approved",
            reviewer=reviewer,
            review_notes=notes,
            checkpoints=checkpoints,
        )
        conn.execute(
            "UPDATE content_versions SET status = 'approved' WHERE id = ?",
            (content_version_id,),
        )
        conn.commit()


def reject_review(
    content_version_id: int,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    reviewer: Optional[str] = None,
    notes: str,
    issue_tags: Optional[str] = None,
    checkpoints: Optional[Dict[str, str]] = None,
) -> None:
    """Mark a content version as rejected and record notes."""
    initialize(db_path)
    with connect(db_path) as conn:
        update_content_review(
            conn,
            content_version_id=content_version_id,
            review_status="rejected",
            reviewer=reviewer,
            review_notes=notes,
            issue_tags=issue_tags,
            checkpoints=checkpoints,
        )
        conn.execute(
            "UPDATE content_versions SET status = 'rejected' WHERE id = ?",
            (content_version_id,),
        )
        conn.commit()


def mark_published(
    content_version_id: int,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    platform: Optional[str] = None,
) -> int:
    """Create a publish_job record for an approved version."""
    initialize(db_path)
    with connect(db_path) as conn:
        # Pull store_id from the content_version so publish_jobs is correctly isolated
        row = conn.execute(
            "SELECT store_id FROM content_versions WHERE id = ?",
            (content_version_id,),
        ).fetchone()
        store_id = int(row["store_id"]) if row else 1
        cursor = conn.execute(
            """
            INSERT INTO publish_jobs
                (content_version_id, platform, publish_mode, status, store_id)
            VALUES (?, ?, 'manual', 'pending', ?)
            """,
            (content_version_id, platform or "", store_id),
        )
        conn.execute(
            "UPDATE content_versions SET status = 'published' WHERE id = ?",
            (content_version_id,),
        )
        conn.commit()
        return int(cursor.lastrowid)


def _query_reviews(
    conn: sqlite3.Connection,
    *,
    status: str,
    limit: int,
    platform: Optional[str],
) -> List[Dict[str, Any]]:
    where_parts = ["cr.review_status = ?"]
    params: List[Any] = [status]

    if platform:
        where_parts.append("cp.platform LIKE ?")
        params.append(f"%{platform}%")

    where_clause = " AND ".join(where_parts)
    params.append(limit)

    rows = conn.execute(
        f"""
        SELECT
            cv.id AS version_id,
            cv.project_id,
            cv.version_no,
            cv.title,
            SUBSTR(cv.body, 1, 200) AS body_preview,
            cv.status,
            cv.created_at,
            cp.topic,
            cp.platform,
            cp.target_audience,
            cr.review_status,
            cr.reviewer,
            cr.review_notes,
            cr.issue_tags,
            cr.reviewed_at,
            cr.created_at AS queued_at
        FROM content_reviews cr
        JOIN content_versions cv ON cv.id = cr.content_version_id
        JOIN content_projects cp ON cp.id = cv.project_id
        WHERE {where_clause}
        ORDER BY cr.created_at DESC
        LIMIT ?
        """,
        params,
    ).fetchall()

    return [dict(row) for row in rows]
