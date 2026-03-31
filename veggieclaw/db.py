from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from .config import DEFAULT_DB_PATH, ensure_runtime_dirs


SCHEMA_MIGRATIONS: Iterable[str] = (
    # FTS5 virtual table for full-text search on materials
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS materials_fts USING fts5(
        title,
        clean_text,
        summary,
        content=materials,
        content_rowid=id,
        tokenize='unicode61'
    )
    """,
    # Trigger: keep FTS in sync on insert
    """
    CREATE TRIGGER IF NOT EXISTS materials_fts_ai
    AFTER INSERT ON materials BEGIN
        INSERT INTO materials_fts(rowid, title, clean_text, summary)
        VALUES (new.id, new.title, COALESCE(new.clean_text,''), COALESCE(new.summary,''));
    END
    """,
    # Trigger: keep FTS in sync on delete
    """
    CREATE TRIGGER IF NOT EXISTS materials_fts_ad
    AFTER DELETE ON materials BEGIN
        INSERT INTO materials_fts(materials_fts, rowid, title, clean_text, summary)
        VALUES ('delete', old.id, old.title, COALESCE(old.clean_text,''), COALESCE(old.summary,''));
    END
    """,
    # Trigger: keep FTS in sync on update
    """
    CREATE TRIGGER IF NOT EXISTS materials_fts_au
    AFTER UPDATE ON materials BEGIN
        INSERT INTO materials_fts(materials_fts, rowid, title, clean_text, summary)
        VALUES ('delete', old.id, old.title, COALESCE(old.clean_text,''), COALESCE(old.summary,''));
        INSERT INTO materials_fts(rowid, title, clean_text, summary)
        VALUES (new.id, new.title, COALESCE(new.clean_text,''), COALESCE(new.summary,''));
    END
    """,
    # Structured labels for materials (topic, audience, style, etc.)
    """
    CREATE TABLE IF NOT EXISTS material_labels (
        material_id INTEGER NOT NULL PRIMARY KEY,
        topic_primary TEXT,
        topic_secondary TEXT,
        audience TEXT,
        style TEXT,
        claim_type TEXT,
        evidence_level TEXT,
        reuse_mode TEXT,
        quality_score REAL,
        seasonal_tags TEXT,
        tcm_keywords TEXT,
        labelled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(material_id) REFERENCES materials(id)
    )
    """,
    # Separate review records for content versions
    """
    CREATE TABLE IF NOT EXISTS content_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_version_id INTEGER NOT NULL,
        reviewer TEXT,
        review_status TEXT NOT NULL DEFAULT 'pending_review',
        review_notes TEXT,
        issue_tags TEXT,
        -- 5 review checkpoints (PRODUCT.md §8 第四层)
        -- each: pass / fail / minor_issue
        check_factual TEXT,
        check_platform_risk TEXT,
        check_ai_taste TEXT,
        check_brand_tone TEXT,
        check_title_hook TEXT,
        reviewed_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(content_version_id) REFERENCES content_versions(id)
    )
    """,
    # Migration: add checkpoint columns to existing content_reviews tables
    """
    CREATE TABLE IF NOT EXISTS _migration_review_checkpoints (id INTEGER PRIMARY KEY)
    """,
    # Promo tasks: structured inputs for dish/store/campaign promo
    """
    CREATE TABLE IF NOT EXISTS promo_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        promo_type TEXT NOT NULL,
        input_json TEXT NOT NULL,
        promo_angle_json TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        content_project_id INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(content_project_id) REFERENCES content_projects(id)
    )
    """,
    # Image records linked to content versions
    """
    CREATE TABLE IF NOT EXISTS content_images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_version_id INTEGER,
        image_type TEXT NOT NULL,
        image_path TEXT NOT NULL,
        prompt_text TEXT,
        style TEXT,
        metadata_json TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(content_version_id) REFERENCES content_versions(id)
    )
    """,
)

SCHEMA_STATEMENTS: Iterable[str] = (
    """
    CREATE TABLE IF NOT EXISTS sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT NOT NULL,
        name TEXT NOT NULL,
        account_identifier TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        auth_config TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS materials (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id INTEGER,
        external_id TEXT,
        platform TEXT NOT NULL,
        title TEXT NOT NULL,
        author TEXT,
        url TEXT NOT NULL,
        published_at TEXT,
        raw_text TEXT,
        clean_text TEXT,
        summary TEXT,
        content_hash TEXT,
        metadata_json TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(platform, url),
        FOREIGN KEY(source_id) REFERENCES sources(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS material_chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        material_id INTEGER NOT NULL,
        chunk_index INTEGER NOT NULL,
        content TEXT NOT NULL,
        token_count INTEGER,
        embedding_model TEXT,
        embedding_vector_ref TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(material_id, chunk_index),
        FOREIGN KEY(material_id) REFERENCES materials(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tags (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS material_tags (
        material_id INTEGER NOT NULL,
        tag_id INTEGER NOT NULL,
        PRIMARY KEY(material_id, tag_id),
        FOREIGN KEY(material_id) REFERENCES materials(id),
        FOREIGN KEY(tag_id) REFERENCES tags(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS content_projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL,
        platform TEXT NOT NULL,
        target_audience TEXT,
        goal TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        brief_json TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS content_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        version_no INTEGER NOT NULL,
        title TEXT,
        body TEXT,
        outline_json TEXT,
        prompt_version TEXT,
        model_name TEXT,
        source_refs_json TEXT,
        quality_score REAL,
        status TEXT NOT NULL DEFAULT 'draft',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(project_id, version_no),
        FOREIGN KEY(project_id) REFERENCES content_projects(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS publish_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_version_id INTEGER NOT NULL,
        platform TEXT NOT NULL,
        account_id TEXT,
        publish_mode TEXT NOT NULL DEFAULT 'manual',
        scheduled_at TEXT,
        published_at TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        result_json TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(content_version_id) REFERENCES content_versions(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS performance_metrics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        publish_job_id INTEGER NOT NULL,
        captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        views INTEGER,
        likes INTEGER,
        comments INTEGER,
        shares INTEGER,
        favorites INTEGER,
        raw_json TEXT,
        FOREIGN KEY(publish_job_id) REFERENCES publish_jobs(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS task_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_type TEXT NOT NULL,
        task_key TEXT,
        input_json TEXT,
        output_json TEXT,
        status TEXT NOT NULL,
        error_message TEXT,
        started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        finished_at TEXT
    )
    """,
)


def connect(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    ensure_runtime_dirs()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def initialize(db_path: Path = DEFAULT_DB_PATH) -> Path:
    with connect(db_path) as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)
        for statement in SCHEMA_MIGRATIONS:
            conn.execute(statement)
        # Migrate: add review checkpoint columns if missing
        _migrate_review_checkpoints(conn)
        # Migrate: add store_id for multi-tenant isolation
        _migrate_store_id(conn)
        conn.commit()
    return db_path


def _migrate_review_checkpoints(conn: sqlite3.Connection) -> None:
    """Add check_* columns to content_reviews if they don't exist yet."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(content_reviews)").fetchall()}
    new_cols = ["check_factual", "check_platform_risk", "check_ai_taste", "check_brand_tone", "check_title_hook"]
    for col in new_cols:
        if col not in cols:
            conn.execute(f"ALTER TABLE content_reviews ADD COLUMN {col} TEXT")


# ── Store / multi-tenant migration helpers ────────────────────────────────────

_STORE_TABLES = [
    "sources",
    "materials",
    "content_projects",
    "content_versions",
    "publish_jobs",
    "performance_metrics",
    "promo_tasks",
]


def _migrate_store_id(conn: sqlite3.Connection) -> None:
    """Add store_id column to multi-tenant tables if not present."""
    for table in _STORE_TABLES:
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if "store_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN store_id INTEGER DEFAULT 1")


def get_default_store_id() -> int:
    """Return the default store ID for single-store usage."""
    return 1


def create_task_run(
    conn: sqlite3.Connection,
    *,
    task_type: str,
    task_key: Optional[str] = None,
    input_data: Optional[Dict[str, Any]] = None,
    status: str = "running",
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO task_runs (task_type, task_key, input_json, status)
        VALUES (?, ?, ?, ?)
        """,
        (
            task_type,
            task_key,
            json.dumps(input_data, ensure_ascii=False) if input_data is not None else None,
            status,
        ),
    )
    return int(cursor.lastrowid)


def rebuild_fts(conn: sqlite3.Connection) -> None:
    """Rebuild FTS index from existing materials (idempotent)."""
    conn.execute("INSERT INTO materials_fts(materials_fts) VALUES ('rebuild')")


def upsert_material_labels(
    conn: sqlite3.Connection,
    *,
    material_id: int,
    topic_primary: Optional[str] = None,
    topic_secondary: Optional[str] = None,
    audience: Optional[str] = None,
    style: Optional[str] = None,
    claim_type: Optional[str] = None,
    evidence_level: Optional[str] = None,
    reuse_mode: Optional[str] = None,
    quality_score: Optional[float] = None,
    seasonal_tags: Optional[str] = None,
    tcm_keywords: Optional[str] = None,
) -> None:
    conn.execute(
        """
        INSERT INTO material_labels (
            material_id, topic_primary, topic_secondary, audience, style,
            claim_type, evidence_level, reuse_mode, quality_score,
            seasonal_tags, tcm_keywords
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(material_id) DO UPDATE SET
            topic_primary = COALESCE(excluded.topic_primary, topic_primary),
            topic_secondary = COALESCE(excluded.topic_secondary, topic_secondary),
            audience = COALESCE(excluded.audience, audience),
            style = COALESCE(excluded.style, style),
            claim_type = COALESCE(excluded.claim_type, claim_type),
            evidence_level = COALESCE(excluded.evidence_level, evidence_level),
            reuse_mode = COALESCE(excluded.reuse_mode, reuse_mode),
            quality_score = COALESCE(excluded.quality_score, quality_score),
            seasonal_tags = COALESCE(excluded.seasonal_tags, seasonal_tags),
            tcm_keywords = COALESCE(excluded.tcm_keywords, tcm_keywords),
            labelled_at = CURRENT_TIMESTAMP
        """,
        (
            material_id, topic_primary, topic_secondary, audience, style,
            claim_type, evidence_level, reuse_mode, quality_score,
            seasonal_tags, tcm_keywords,
        ),
    )


def create_promo_task(
    conn: sqlite3.Connection,
    *,
    promo_type: str,
    input_data: Dict[str, Any],
    store_id: int = 1,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO promo_tasks (promo_type, input_json, status, store_id)
        VALUES (?, ?, 'pending', ?)
        """,
        (promo_type, json.dumps(input_data, ensure_ascii=False), store_id),
    )
    return int(cursor.lastrowid)


def update_promo_task(
    conn: sqlite3.Connection,
    *,
    promo_task_id: int,
    status: str,
    promo_angle: Optional[Dict[str, Any]] = None,
    content_project_id: Optional[int] = None,
) -> None:
    conn.execute(
        """
        UPDATE promo_tasks
        SET status = ?,
            promo_angle_json = ?,
            content_project_id = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (
            status,
            json.dumps(promo_angle, ensure_ascii=False) if promo_angle is not None else None,
            content_project_id,
            promo_task_id,
        ),
    )


def create_content_project(
    conn: sqlite3.Connection,
    *,
    topic: str,
    platform: str,
    target_audience: Optional[str] = None,
    goal: Optional[str] = None,
    brief: Optional[Dict[str, Any]] = None,
    store_id: int = 1,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO content_projects (topic, platform, target_audience, goal, status, brief_json, store_id)
        VALUES (?, ?, ?, ?, 'in_progress', ?, ?)
        """,
        (
            topic,
            platform,
            target_audience,
            goal,
            json.dumps(brief, ensure_ascii=False) if brief is not None else None,
            store_id,
        ),
    )
    return int(cursor.lastrowid)


def create_content_version(
    conn: sqlite3.Connection,
    *,
    project_id: int,
    title: Optional[str] = None,
    body: Optional[str] = None,
    outline: Optional[Dict[str, Any]] = None,
    prompt_version: Optional[str] = None,
    model_name: Optional[str] = None,
    source_refs: Optional[Any] = None,
    status: str = "draft",
    store_id: int = 1,
) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) + 1 AS next_v FROM content_versions WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    version_no = row["next_v"] if row else 1
    cursor = conn.execute(
        """
        INSERT INTO content_versions
            (project_id, version_no, title, body, outline_json, prompt_version,
             model_name, source_refs_json, status, store_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project_id,
            version_no,
            title,
            body,
            json.dumps(outline, ensure_ascii=False) if outline is not None else None,
            prompt_version,
            model_name,
            json.dumps(source_refs, ensure_ascii=False) if source_refs is not None else None,
            status,
            store_id,
        ),
    )
    return int(cursor.lastrowid)


def create_content_review(
    conn: sqlite3.Connection,
    *,
    content_version_id: int,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO content_reviews (content_version_id, review_status)
        VALUES (?, 'pending_review')
        """,
        (content_version_id,),
    )
    return int(cursor.lastrowid)


def update_content_review(
    conn: sqlite3.Connection,
    *,
    content_version_id: int,
    review_status: str,
    reviewer: Optional[str] = None,
    review_notes: Optional[str] = None,
    issue_tags: Optional[str] = None,
    checkpoints: Optional[Dict[str, str]] = None,
) -> None:
    check_factual = None
    check_platform_risk = None
    check_ai_taste = None
    check_brand_tone = None
    check_title_hook = None
    if checkpoints:
        check_factual = checkpoints.get("factual")
        check_platform_risk = checkpoints.get("platform_risk")
        check_ai_taste = checkpoints.get("ai_taste")
        check_brand_tone = checkpoints.get("brand_tone")
        check_title_hook = checkpoints.get("title_hook")
    conn.execute(
        """
        UPDATE content_reviews
        SET review_status = ?,
            reviewer = ?,
            review_notes = ?,
            issue_tags = ?,
            check_factual = COALESCE(?, check_factual),
            check_platform_risk = COALESCE(?, check_platform_risk),
            check_ai_taste = COALESCE(?, check_ai_taste),
            check_brand_tone = COALESCE(?, check_brand_tone),
            check_title_hook = COALESCE(?, check_title_hook),
            reviewed_at = CURRENT_TIMESTAMP
        WHERE content_version_id = ?
        """,
        (
            review_status, reviewer, review_notes, issue_tags,
            check_factual, check_platform_risk, check_ai_taste,
            check_brand_tone, check_title_hook,
            content_version_id,
        ),
    )


def create_content_image(
    conn: sqlite3.Connection,
    *,
    content_version_id: Optional[int] = None,
    image_type: str,
    image_path: str,
    prompt_text: Optional[str] = None,
    style: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO content_images
            (content_version_id, image_type, image_path, prompt_text, style, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            content_version_id,
            image_type,
            image_path,
            prompt_text,
            style,
            json.dumps(metadata, ensure_ascii=False) if metadata is not None else None,
        ),
    )
    return int(cursor.lastrowid)


def update_task_run(
    conn: sqlite3.Connection,
    *,
    task_run_id: int,
    status: str,
    output_data: Optional[Dict[str, Any]] = None,
    error_message: Optional[str] = None,
) -> None:
    conn.execute(
        """
        UPDATE task_runs
        SET status = ?,
            output_json = ?,
            error_message = ?,
            finished_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (
            status,
            json.dumps(output_data, ensure_ascii=False) if output_data is not None else None,
            error_message,
            task_run_id,
        ),
    )
