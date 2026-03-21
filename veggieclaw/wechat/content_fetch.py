"""Fetch and extract clean text from WeChat article URLs.

WeChat articles are publicly accessible HTML pages on mp.weixin.qq.com.
This module uses only stdlib (urllib + html.parser) to extract article content
and update the materials table with clean_text and summary.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import DEFAULT_DB_PATH
from ..db import connect, initialize

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
_FETCH_TIMEOUT = 20


class _WechatArticleParser(HTMLParser):
    """Extract readable content from a WeChat article HTML page.

    WeChat articles embed the main content inside:
      <div id="js_content" class="rich_media_content">...</div>

    The parser collects text nodes within that container while stripping
    script, style, and other noise tags.
    """

    _SKIP_TAGS = {"script", "style", "noscript", "iframe", "head", "nav", "footer"}
    _BLOCK_TAGS = {
        "p", "div", "section", "article", "h1", "h2", "h3", "h4", "h5",
        "h6", "li", "blockquote", "td", "th", "br",
    }

    def __init__(self) -> None:
        super().__init__()
        self._in_content = False
        self._skip_depth = 0
        self._content_depth = 0
        self._parts: List[str] = []
        self._title: str = ""
        self._in_title = False

    # ── HTMLParser overrides ──────────────────────────────────────────────

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_dict = dict(attrs)
        tag_lower = tag.lower()

        # Capture <title>
        if tag_lower == "title":
            self._in_title = True
            return

        if tag_lower in self._SKIP_TAGS:
            self._skip_depth += 1
            return

        # Enter article content container
        if tag_lower == "div":
            tag_id = attr_dict.get("id", "") or ""
            tag_class = attr_dict.get("class", "") or ""
            if "js_content" in tag_id or "rich_media_content" in tag_class:
                self._in_content = True
                self._content_depth = 1
                return

        if self._in_content:
            self._content_depth += 1
            if tag_lower in self._BLOCK_TAGS:
                self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self._in_title = False
            return
        if tag_lower in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._in_content:
            self._content_depth -= 1
            if self._content_depth <= 0:
                self._in_content = False
                self._content_depth = 0

    def handle_data(self, data: str) -> None:
        if self._in_title and not self._title:
            self._title = data.strip()
            return
        if not self._in_content or self._skip_depth > 0:
            return
        stripped = data.strip()
        if stripped:
            self._parts.append(stripped)

    # ── Output ─────────────────────────────────────────────────────────────

    @property
    def clean_text(self) -> str:
        raw = " ".join(self._parts)
        # Collapse multiple whitespace / newlines
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        raw = re.sub(r"[ \t]+", " ", raw)
        return raw.strip()

    @property
    def title(self) -> str:
        return self._title


def fetch_article_text(url: str) -> Dict[str, str]:
    """Fetch a WeChat article URL and return {title, clean_text, content_hash}."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT) as resp:
            charset = _detect_charset(resp.headers.get("Content-Type", ""))
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} fetching {url}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error fetching {url}: {exc.reason}") from exc

    html_text = raw_bytes.decode(charset, errors="replace")
    parser = _WechatArticleParser()
    parser.feed(html_text)

    clean = parser.clean_text
    content_hash = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16] if clean else ""

    return {
        "title": parser.title,
        "clean_text": clean,
        "raw_text": html_text[:50_000],  # cap raw storage
        "content_hash": content_hash,
    }


def _detect_charset(content_type: str) -> str:
    m = re.search(r"charset=([^\s;]+)", content_type, re.I)
    if m:
        return m.group(1).strip()
    return "utf-8"


def _build_summary(clean_text: str, max_chars: int = 200) -> str:
    """Return the first meaningful paragraph as a summary."""
    for para in clean_text.split("\n"):
        para = para.strip()
        if len(para) >= 20:
            return para[:max_chars]
    return clean_text[:max_chars]


# ── DB helpers ────────────────────────────────────────────────────────────────

def fetch_and_store(
    conn: sqlite3.Connection,
    *,
    material_id: int,
    url: str,
    delay_seconds: float = 2.0,
) -> Dict[str, Any]:
    """Fetch content for one material and update the DB row."""
    result = fetch_article_text(url)
    clean_text = result["clean_text"]
    summary = _build_summary(clean_text) if clean_text else ""

    conn.execute(
        """
        UPDATE materials
        SET raw_text = ?,
            clean_text = ?,
            summary = ?,
            content_hash = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (
            result["raw_text"],
            clean_text,
            summary,
            result["content_hash"],
            material_id,
        ),
    )
    if delay_seconds > 0:
        time.sleep(delay_seconds)
    return {
        "material_id": material_id,
        "url": url,
        "clean_text_length": len(clean_text),
        "summary_length": len(summary),
        "content_hash": result["content_hash"],
    }


def batch_fetch_content(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    limit: int = 20,
    platform: str = "wechat",
    source_id: Optional[int] = None,
    delay_seconds: float = 2.0,
    progress_callback=None,
) -> Dict[str, Any]:
    """Fetch content for materials that have no clean_text yet.

    Returns a summary dict with counts of success/failure.
    """
    initialize(db_path)
    success = 0
    failed = 0
    errors: List[Dict[str, Any]] = []

    where_parts = ["m.platform = ?", "m.url != ''", "(m.clean_text IS NULL OR m.clean_text = '')"]
    params: List[Any] = [platform]
    if source_id is not None:
        where_parts.append("m.source_id = ?")
        params.append(source_id)

    with connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT m.id, m.url, m.title
            FROM materials m
            WHERE {" AND ".join(where_parts)}
            ORDER BY m.id DESC
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()

    total = len(rows)
    for i, row in enumerate(rows, 1):
        if progress_callback:
            progress_callback(f"[{i}/{total}] {row['title'][:40]}")
        try:
            with connect(db_path) as conn:
                result = fetch_and_store(
                    conn,
                    material_id=row["id"],
                    url=row["url"],
                    delay_seconds=delay_seconds,
                )
                conn.commit()
            success += 1
        except Exception as exc:
            failed += 1
            errors.append({"material_id": row["id"], "url": row["url"], "error": str(exc)})
            if progress_callback:
                progress_callback(f"  ERROR: {exc}")

    return {
        "ok": True,
        "total": total,
        "success": success,
        "failed": failed,
        "errors": errors,
    }
