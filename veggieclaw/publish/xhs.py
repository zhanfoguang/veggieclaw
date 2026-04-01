"""XiaoHongShu (小红书) publishing adapter.

Converts VeggieClaw pipeline output into Xiaohongshu-compatible format:
  - Title: ≤20 chars (40 display units, Chinese=2 units each)
  - Content: ≤1000 chars
  - Hashtags: #xxx format, auto-generated from content keywords
  - Images: passed through from pipeline

Integration with xhs-mcp CLI for publishing.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

# Auto-load .env so PUPPETEER_EXECUTABLE_PATH is available in subprocesses
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv not installed; PUPPETEER_EXECUTABLE_PATH must be set in shell env


@dataclass
class XhsPost:
    """Ready-to-publish XiaoHongshu post."""
    title: str           # ≤20 chars
    content: str         # ≤1000 chars
    tags: List[str]      # ["素食", "健康", ...]
    image_paths: List[str]  # local file paths


# ── Character counting ─────────────────────────────────────────────────────────

def _display_units(text: str) -> int:
    """Count Xiaohongshu display units (CJK=2, ASCII=1)."""
    units = 0
    for ch in text:
        units += 2 if _is_cjk(ch) else 1
    return units


def _is_cjk(ch: str) -> bool:
    return '\u4e00' <= ch <= '\u9fff' or '\u3400' <= ch <= '\u4dbf'


# ── Title shortening ───────────────────────────────────────────────────────────

def shorten_title(title: str, max_units: int = 36) -> str:
    """Truncate title to fit Xiaohongshu display unit limit.

    Tries to preserve full words; falls back to hard truncation.
    max_units=36 leaves 4 display units headroom for user-added emoji (up to 2 emoji). Xiaohongshu hard limit is 40 display units.
    """
    if _display_units(title) <= max_units:
        return title

    result = []
    units = 0
    for ch in title:
        ch_units = 2 if _is_cjk(ch) else 1
        if units + ch_units > max_units:
            break
        result.append(ch)
        units += ch_units

    return ''.join(result) + '…'


# ── Content adaptation ───────────────────────────────────────────────────────

XHS_TAG_POOL = [
    "素食", "素食主义", "健康饮食", "vegan", "素食餐厅",
    "植物性生活", "养生", "时令食养", "食疗", "轻食",
    "健康生活", "素食料理", "无肉食谱", "蔬食", "素食日记",
    "健康打卡", "减脂餐", "抗炎饮食", "有机生活", "环保素食",
]


def extract_xhs_hook(content: str) -> str:
    """Extract first compelling paragraph as hook (≤200 chars, for display only)."""
    # Split on double newlines, find first substantive paragraph
    paragraphs = re.split(r'\n\n+', content.strip())
    for para in paragraphs:
        para = para.strip()
        if len(para) > 20:
            if len(para) <= 200:
                return para
            return para[:200] + '…'
    return content[:200]


def _get_hook_and_body(content: str) -> tuple[str, str]:
    """Return (raw_hook, remaining_body) where raw_hook is the first para untruncated."""
    paragraphs = re.split(r'\n\n+', content.strip())
    for para in paragraphs:
        para = para.strip()
        if len(para) > 20:
            # Return full hook and everything after this paragraph
            hook_end = content.find(para) + len(para)
            return para, content[hook_end:].strip()
    # Fallback: first 200 chars as hook
    return content[:200], content[200:]


def build_xhs_content(
    full_body: str,
    hook: Optional[str] = None,
    extra_tags: Optional[List[str]] = None,
    title: Optional[str] = None,
) -> XhsPost:
    """Convert full-length article body into a Xiaohongshu post.

    Logic:
    1. Hook: first compelling paragraph (raw, untruncated)
    2. Core body: remaining key points compressed into bullet-style summary
    3. CTA: soft call-to-action (not pushy)
    4. Tags: auto 5-8 relevant tags + user-supplied tags
    """
    raw_hook, remaining = _get_hook_and_body(full_body)
    hook_text = hook or extract_xhs_hook(full_body)

    # Compress remaining into bullet-style summary (Xiaohongshu format)
    body_parts = []

    # Hook paragraph (display version, may be truncated to 200 chars)
    body_parts.append(hook_text)

    # Compressed summary from rest
    if remaining:
        # Split by double newlines to get paragraphs (not single lines)
        paras = [p.strip() for p in re.split(r'\n{2,}', remaining) if p.strip()]
        # Clean up each paragraph
        clean_paras = []
        for p in paras:
            # Remove markdown headers
            p = re.sub(r'^#{1,6}\s+', '', p)
            # Remove bold/italic markers
            p = re.sub(r'\*\*(.+?)\*\*', r'\1', p)
            p = re.sub(r'\*(.+?)\*', r'\1', p)
            if len(p) > 5:
                clean_paras.append(p)

        # Take first 4 paragraphs as bullets (max ~600 chars of summary)
        char_count = 0
        for p in clean_paras[:4]:
            if char_count + len(p) > 580:
                truncated = p[:580 - char_count] + '…'
                body_parts.append('· ' + truncated)
                break
            body_parts.append('· ' + p)
            char_count += len(p)

    # Soft CTA
    body_parts.append('')
    body_parts.append('我是你的素食顾问，主页有更多素食灵感 🌱')
    body_parts.append('喜欢记得关注哦～')

    raw_content = '\n'.join(body_parts)

    # Truncate to 1000 chars
    if len(raw_content) > 1000:
        raw_content = raw_content[:997] + '…'

    # Auto-select tags
    auto_tags = _infer_tags(full_body)

    # Prefer an explicitly curated title when present; fall back to the first hook.
    title_candidate = re.sub(r"\s+", " ", (title or "")).strip()
    if not title_candidate:
        title_candidate = raw_hook[:30].replace('\n', ' ').strip()
    publish_title = shorten_title(title_candidate, max_units=36)

    return XhsPost(
        title=publish_title,
        content=raw_content,
        tags=(extra_tags or []) + auto_tags[:8],
        image_paths=[],
    )


def _infer_tags(body: str) -> List[str]:
    """Infer relevant Xiaohongshu tags from article body."""
    body_lower = body.lower()
    scored = []
    for tag in XHS_TAG_POOL:
        # Simple keyword presence scoring
        count = body_lower.count(tag.lower())
        if count > 0:
            scored.append((count, tag))
    scored.sort(key=lambda x: -x[0])
    return [t for _, t in scored[:5]]


# ── xhs-mcp CLI publisher ────────────────────────────────────────────────────

XHS_CLI = Path.home() / '.nvm' / 'versions' / 'node' / '*' / 'bin' / 'xhs-mcp'
# Fallback to whatever xhs-mcp is in PATH
XHS_MCP_CMD = 'xhs-mcp'


def _xhs_env() -> dict:
    """Return env dict with PUPPETEER_EXECUTABLE_PATH if set."""
    env = {**os.environ}
    chrome = env.get("PUPPETEER_EXECUTABLE_PATH") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    env["PUPPETEER_EXECUTABLE_PATH"] = chrome
    return env


def check_xhs_login() -> dict:
    """Check if Xiaohongshu is logged in via xhs-mcp."""
    result = subprocess.run(
        ['xhs-mcp', 'status', '--compact'],
        capture_output=True, text=True, timeout=30,
        env=_xhs_env(),
    )
    import json
    try:
        return json.loads(result.stdout.strip())
    except Exception:
        return {'logged_in': False, 'raw': result.stdout.strip()}


def publish_xhs(post: XhsPost, browser_path: str = "") -> dict:
    """Publish a XhsPost via xhs-mcp CLI.

    Args:
        post: XhsPost with title, content, tags, image_paths
        browser_path: optional Chromium executable path

    Returns:
        dict with publish result (note_id, url, etc.)
    """
    # Build tag string
    tag_str = ','.join(f'#{t}' for t in post.tags[:8])

    # Build publish command
    cmd = ['xhs-mcp', 'publish', '--compact',
           '--type', 'image',
           '--title', post.title,
           '--content', post.content,
           '--tags', tag_str,
           ]

    # Add images if present
    if post.image_paths:
        cmd += ['--media', ','.join(post.image_paths)]

    if browser_path:
        cmd += ['--browser', browser_path]

    env = _xhs_env()
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )

    import json
    try:
        return json.loads(result.stdout.strip())
    except Exception:
        return {
            'success': False,
            'error': result.stdout.strip() or result.stderr.strip(),
            'returncode': result.returncode,
        }


# ── Stats fetching ──────────────────────────────────────────────────────────

def fetch_xhs_user_notes(limit: int = 20) -> dict:
    """Fetch the current user's published Xiaohongshu notes via xhs-mcp.

    Returns dict with 'data' (list of note dicts) from xhs-mcp usernote list.
    """
    cmd = ['xhs-mcp', 'usernote', 'list', '--compact', '-l', str(limit)]
    env = _xhs_env()
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    import json
    try:
        return json.loads(result.stdout.strip())
    except Exception:
        return {'success': False, 'error': result.stdout.strip() or result.stderr}


def match_notes_to_publish_jobs(
    xhs_notes: list,
    publish_jobs: list,
) -> list:
    """Match xhs notes to publish_jobs by note_id in result_json.

    Returns list of (publish_job_id, xhs_note) matches.
    """
    import json
    matched = []
    # Build a dict of note_id -> xhs_note
    notes_by_id = {n.get('id'): n for n in xhs_notes}

    for job in publish_jobs:
        result_json_str = job.get('result_json', '')
        if not result_json_str:
            continue
        try:
            result = json.loads(result_json_str) if isinstance(result_json_str, str) else result_json_str
        except Exception:
            continue
        note_id = result.get('note_id')
        if note_id and note_id in notes_by_id:
            matched.append((job['id'], notes_by_id[note_id]))
    return matched
