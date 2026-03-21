"""Business data objects and enumerations for VeggieClaw.

Defines the core enums (Audience, ContentStyle, etc.) and dataclass wrappers
for database records (DraftContent, PublishRecord, FeedbackRecord, ContentTask).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ── Enumerations ─────────────────────────────────────────────────────────────

class Audience:
    """Four audience segments defined in PRODUCT.md §5."""

    BEGINNER = "入门素食者"
    HEALTH = "健康导向人群"
    VALUES = "价值观导向人群"
    ZEN = "禅意佛学相关人群"

    ALL = (BEGINNER, HEALTH, VALUES, ZEN)

    @classmethod
    def validate(cls, value: str) -> str:
        if value in cls.ALL:
            return value
        raise ValueError(
            f"Invalid audience '{value}'. Must be one of: {', '.join(cls.ALL)}"
        )


class ContentStyle:
    """Style labels for materials (PRODUCT.md §8 第二层)."""

    POPULAR_SCIENCE = "科普"
    EMOTIONAL = "情感"
    PRACTICAL = "实用"
    CONTROVERSIAL = "争议"
    ZEN = "禅意"
    BUDDHIST = "佛学表达"

    ALL = (POPULAR_SCIENCE, EMOTIONAL, PRACTICAL, CONTROVERSIAL, ZEN, BUDDHIST)


class ClaimType:
    """Claim types for material labeling."""

    FACTUAL = "事实性"
    OPINION = "观点性"
    EXPERIENTIAL = "经验性"
    EMOTIONAL = "情绪性"

    ALL = (FACTUAL, OPINION, EXPERIENTIAL, EMOTIONAL)


class EvidenceLevel:
    """Evidence strength for material claims."""

    HIGH = "高"
    MEDIUM = "中"
    LOW = "低"

    ALL = (HIGH, MEDIUM, LOW)


class ReuseMode:
    """How a material may be reused."""

    DIRECT_QUOTE = "可直接引用"
    REWRITE_ONLY = "仅可改写"
    INSPIRATION_ONLY = "仅供启发"

    ALL = (DIRECT_QUOTE, REWRITE_ONLY, INSPIRATION_ONLY)


class ReviewResult:
    """Possible review outcomes (PRODUCT.md §8 第四层)."""

    APPROVED = "approved"
    MINOR_FIX = "minor_fix"
    REJECTED = "rejected"

    ALL = (APPROVED, MINOR_FIX, REJECTED)


class ReviewCheckpoint:
    """The 5 review checkpoints (PRODUCT.md §8 第四层 审核闸门)."""

    FACTUAL = "factual"             # 事实是否明显错误
    PLATFORM_RISK = "platform_risk" # 是否存在平台风险表达
    AI_TASTE = "ai_taste"           # 是否有过强 AI 味
    BRAND_TONE = "brand_tone"       # 是否符合品牌与受众语气
    TITLE_HOOK = "title_hook"       # 标题与开头是否足够吸引人

    ALL = (FACTUAL, PLATFORM_RISK, AI_TASTE, BRAND_TONE, TITLE_HOOK)


# ── Business Data Objects ────────────────────────────────────────────────────

@dataclass
class ContentTask:
    """Represents a single content creation task (PRODUCT.md §8 第三层 ContentTask)."""

    task_id: int = 0
    target_platform: str = "both"
    target_audience: str = ""
    topic: str = ""
    secondary_topic: str = ""
    target_length: str = "标准版"
    style_profile: str = ""
    evidence_requirement: str = ""
    tone: str = ""
    publish_goal: str = ""
    deadline: str = ""
    status: str = "pending"

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> ContentTask:
        return cls(
            task_id=row.get("id", 0),
            target_platform=row.get("platform", "both"),
            target_audience=row.get("target_audience", ""),
            topic=row.get("topic", ""),
            style_profile=row.get("goal", ""),
            status=row.get("status", "pending"),
        )


@dataclass
class DraftContent:
    """Represents a content draft / version (PRODUCT.md §11.3)."""

    version_id: int = 0
    project_id: int = 0
    version_no: int = 1
    title: str = ""
    body: str = ""
    outline: str = ""
    prompt_version: str = ""
    model_name: str = ""
    source_refs: List[int] = field(default_factory=list)
    quality_score: Optional[float] = None
    status: str = "draft"
    created_at: str = ""

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> DraftContent:
        import json as _json
        refs = row.get("source_refs_json") or "[]"
        try:
            source_refs = _json.loads(refs) if isinstance(refs, str) else refs
        except Exception:
            source_refs = []
        return cls(
            version_id=row.get("id", 0),
            project_id=row.get("project_id", 0),
            version_no=row.get("version_no", 1),
            title=row.get("title", ""),
            body=row.get("body", ""),
            outline=row.get("outline_json", ""),
            prompt_version=row.get("prompt_version", ""),
            model_name=row.get("model_name", ""),
            source_refs=source_refs,
            quality_score=row.get("quality_score"),
            status=row.get("status", "draft"),
            created_at=row.get("created_at", ""),
        )


@dataclass
class PublishRecord:
    """Represents a publish event (PRODUCT.md §11.4)."""

    publish_id: int = 0
    content_version_id: int = 0
    platform: str = ""
    publish_mode: str = "manual"
    scheduled_at: str = ""
    published_at: str = ""
    status: str = "pending"
    result: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> PublishRecord:
        import json as _json
        result = {}
        raw = row.get("result_json")
        if raw:
            try:
                result = _json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                pass
        return cls(
            publish_id=row.get("id", 0),
            content_version_id=row.get("content_version_id", 0),
            platform=row.get("platform", ""),
            publish_mode=row.get("publish_mode", "manual"),
            scheduled_at=row.get("scheduled_at", "") or "",
            published_at=row.get("published_at", "") or "",
            status=row.get("status", "pending"),
            result=result,
        )


@dataclass
class FeedbackRecord:
    """Represents content performance feedback (PRODUCT.md §11.5)."""

    feedback_id: int = 0
    publish_job_id: int = 0
    captured_at: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    favorites: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> FeedbackRecord:
        import json as _json
        raw = {}
        raw_str = row.get("raw_json")
        if raw_str:
            try:
                raw = _json.loads(raw_str) if isinstance(raw_str, str) else raw_str
            except Exception:
                pass
        return cls(
            feedback_id=row.get("id", 0),
            publish_job_id=row.get("publish_job_id", 0),
            captured_at=row.get("captured_at", ""),
            views=row.get("views") or 0,
            likes=row.get("likes") or 0,
            comments=row.get("comments") or 0,
            shares=row.get("shares") or 0,
            favorites=row.get("favorites") or 0,
            raw=raw,
        )
