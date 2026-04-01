"""Generation pipeline orchestrator.

Implements the multi-step content generation workflow:
  Step 1:  Validate & enrich input
  Step 2:  Detect promo angle
  Step 3:  Retrieve & summarize knowledge context
  Step 4:  Judge seasonal / TCM fit
  Step 5:  Generate outline(s)
  Step 6:  Generate draft (wechat)
  Step 7:  Rewrite for xiaohongshu
  Step 8:  Humanize content (remove AI taste)
  Step 9:  Pre-review check
  Step 10: Generate cover images

Results are saved to the DB (promo_tasks, content_projects, content_versions, content_reviews).
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..config import DEFAULT_DB_PATH
from ..db import (
    connect,
    create_content_image,
    create_content_project,
    create_content_review,
    create_content_version,
    create_promo_task,
    create_task_run,
    get_top_performing_content,
    initialize,
    update_promo_task,
    update_task_run,
)
from ..knowledge.retrieval import get_material_context, search_materials
from ..llm.client import LLMClient, LLMMessage, get_default_client
from .inputs import CampaignPromoInput, DishPromoInput, PromoInput, StorePromoInput
from .prompts import (
    KNOWLEDGE_SUMMARY_SYSTEM,
    KNOWLEDGE_SUMMARY_USER,
    MATERIAL_CLEANUP_SYSTEM,
    MATERIAL_CLEANUP_USER,
    OUTLINE_SYSTEM,
    OUTLINE_USER,
    PRE_REVIEW_SYSTEM,
    PRE_REVIEW_USER,
    PROMO_ANGLE_SYSTEM,
    PROMO_ANGLE_USER,
    SEASONAL_FIT_SYSTEM,
    SEASONAL_FIT_USER,
    SYSTEM_BASE,
    TITLE_OPTIMIZER_USER,
    WECHAT_DRAFT_SYSTEM,
    WECHAT_DRAFT_USER,
    XIAOHONGSHU_REWRITE_SYSTEM,
    XIAOHONGSHU_REWRITE_USER,
    HUMANIZE_SYSTEM,
    HUMANIZE_USER,
)


@dataclass
class GenerationResult:
    promo_task_id: int
    content_project_id: int
    # Step 1 cleanup
    cleanup_result: Dict[str, Any] = field(default_factory=dict)
    # Per-platform version IDs
    wechat_version_id: Optional[int] = None
    xiaohongshu_version_id: Optional[int] = None
    # Generated content
    promo_angle: Dict[str, Any] = field(default_factory=dict)
    seasonal_fit: Dict[str, Any] = field(default_factory=dict)
    wechat_outline: str = ""
    wechat_draft: str = ""
    xiaohongshu_draft: str = ""
    # Humanized versions (消 AI 味)
    humanized_wechat: str = ""
    humanized_xhs: str = ""
    titles: List[str] = field(default_factory=list)
    pre_review_wechat: Dict[str, Any] = field(default_factory=dict)
    pre_review_xhs: Dict[str, Any] = field(default_factory=dict)
    # Image paths
    cover_image_path: str = ""
    xhs_image_paths: List[str] = field(default_factory=list)
    illustration_paths: List[str] = field(default_factory=list)
    # Execution log
    steps_completed: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


class GenerationPipeline:
    """Orchestrates the multi-step content generation pipeline."""

    PROMPT_VERSION = "v1"

    def __init__(
        self,
        *,
        db_path: Path = DEFAULT_DB_PATH,
        llm: Optional[LLMClient] = None,
        knowledge_limit: int = 5,
        current_season: str = "",
        progress_callback: Optional[Callable[[str], None]] = None,
        generate_cover: bool = True,
        store_id: int = 1,
    ) -> None:
        self.db_path = db_path
        self._llm = llm
        self.knowledge_limit = knowledge_limit
        self.current_season = current_season or _detect_season()
        self.progress = progress_callback or (lambda _: None)
        self.generate_cover = generate_cover
        self.store_id = store_id

    @property
    def llm(self) -> LLMClient:
        if self._llm is None:
            self._llm = get_default_client()
        return self._llm

    def run(
        self,
        promo_input: PromoInput,
        *,
        platforms: Optional[List[str]] = None,
    ) -> GenerationResult:
        """Run the full generation pipeline and return results."""
        initialize(self.db_path)

        if isinstance(promo_input, DishPromoInput):
            promo_type = "dish"
            topic = promo_input.dish_name
        elif isinstance(promo_input, StorePromoInput):
            promo_type = "store"
            topic = promo_input.store_name
        else:
            promo_type = "campaign"
            topic = promo_input.campaign_name  # type: ignore[union-attr]

        if platforms is None:
            raw_platform = getattr(promo_input, "platform", "both")
            if raw_platform == "both":
                platforms = ["wechat", "xiaohongshu"]
            else:
                platforms = [raw_platform]

        with connect(self.db_path) as conn:
            task_run_id = create_task_run(
                conn,
                task_type=f"generate.{promo_type}",
                task_key=topic,
                input_data=promo_input.to_dict(),
            )
            promo_task_id = create_promo_task(
                conn,
                promo_type=promo_type,
                input_data=promo_input.to_dict(),
                store_id=self.store_id,
            )
            conn.commit()

        result = GenerationResult(
            promo_task_id=promo_task_id,
            content_project_id=0,
        )

        try:
            with connect(self.db_path) as conn:
                result = self._run_pipeline(
                    conn=conn,
                    promo_input=promo_input,
                    promo_task_id=promo_task_id,
                    promo_type=promo_type,
                    topic=topic,
                    platforms=platforms,
                    result=result,
                    store_id=self.store_id,
                )
                conn.commit()
        except Exception as exc:
            result.errors.append(str(exc))
            with connect(self.db_path) as conn:
                update_task_run(
                    conn,
                    task_run_id=task_run_id,
                    status="failed",
                    error_message=str(exc),
                )
                update_promo_task(conn, promo_task_id=promo_task_id, status="failed")
                conn.commit()
            raise

        with connect(self.db_path) as conn:
            update_task_run(
                conn,
                task_run_id=task_run_id,
                status="succeeded",
                output_data={
                    "promo_task_id": promo_task_id,
                    "content_project_id": result.content_project_id,
                    "wechat_version_id": result.wechat_version_id,
                    "xiaohongshu_version_id": result.xiaohongshu_version_id,
                    "steps": result.steps_completed,
                },
            )
            conn.commit()

        return result

    def _run_pipeline(
        self,
        *,
        conn: sqlite3.Connection,
        promo_input: PromoInput,
        promo_task_id: int,
        promo_type: str,
        topic: str,
        platforms: List[str],
        result: GenerationResult,
        store_id: int = 1,
    ) -> GenerationResult:
        material_text = promo_input.to_prompt_text()
        brand_voice = getattr(promo_input, "brand_voice", "温和自然，有生活感，不说教，不过度夸张")

        # ── Step 1: Material cleanup ─────────────────────────────────────
        self.progress("[1/9] 清洗素材...")
        cleanup = self._cleanup_material(material_text)
        result.cleanup_result = cleanup
        result.steps_completed.append("material_cleanup")
        cleaned = cleanup.get("structured_material")
        if cleaned and len(cleaned) > 50:
            material_text = cleaned

        # ── Step 1.5: Past performance insights ──────────────────────────
        self.progress("[1.5/10] 分析历史高表现内容...")
        past_top = get_top_performing_content(conn, store_id=store_id, limit=3)
        past_insights = self._format_past_insights(past_top)
        result.steps_completed.append("past_performance")

        # ── Step 2: Promo angle ──────────────────────────────────────────
        self.progress("[3/11] 分析宣发角度（含历史表现参考）...")
        promo_angle = self._detect_promo_angle(material_text, past_insights=past_insights)
        result.promo_angle = promo_angle
        result.steps_completed.append("promo_angle")

        # Override angle if user specified one
        user_angle = getattr(promo_input, "promo_angle", "") or ""
        if user_angle:
            promo_angle["main_angle"] = user_angle

        # ── Step 3: Knowledge retrieval ──────────────────────────────────
        self.progress("[4/11] 检索知识库...")
        search_query = topic
        materials = search_materials(search_query, conn=conn, limit=self.knowledge_limit)
        material_ids = [m["id"] for m in materials]
        knowledge_context = get_material_context(conn, material_ids)
        knowledge_tips = ""
        if knowledge_context:
            knowledge_tips = self._summarize_knowledge(knowledge_context, topic)
        result.steps_completed.append("knowledge_retrieval")

        # ── Step 4: Seasonal fit ──────────────────────────────────────────
        self.progress("[5/11] 判断季节/食养适配...")
        has_seasonal = bool(getattr(promo_input, "seasonal_context", ""))
        material_summary = material_text[:300]
        seasonal_fit = self._judge_seasonal_fit(material_summary, has_seasonal)
        result.seasonal_fit = seasonal_fit
        seasonal_keywords = " / ".join(seasonal_fit.get("season_keywords") or [])
        seasonal_framework = seasonal_fit.get("opening_angle", "")
        result.steps_completed.append("seasonal_fit")

        # ── Create content project ────────────────────────────────────────
        project_id = create_content_project(
            conn,
            topic=topic,
            platform="/".join(platforms),
            target_audience=promo_angle.get("audience_fit", ""),
            goal=promo_angle.get("main_angle", ""),
            brief={
                "promo_type": promo_type,
                "promo_angle": promo_angle,
                "seasonal_fit": seasonal_fit,
                "material_ids": material_ids,
            },
            store_id=store_id,
        )
        result.content_project_id = project_id
        update_promo_task(
            conn,
            promo_task_id=promo_task_id,
            status="generating",
            promo_angle=promo_angle,
            content_project_id=project_id,
        )

        # ── Step 5: Outline ──────────────────────────────────────────────
        self.progress("[6/11] 生成文章提纲...")
        outline = self._generate_outline(
            material_text=material_text,
            platform="wechat" if "wechat" in platforms else platforms[0],
            promo_angle=promo_angle.get("main_angle", ""),
            seasonal_framework=seasonal_framework,
            writing_tips=knowledge_tips,
        )
        result.wechat_outline = outline
        result.steps_completed.append("outline")

        # ── Step 6: WeChat draft ─────────────────────────────────────────
        wechat_version_id = None
        wechat_draft = ""
        if "wechat" in platforms:
            self.progress("[7/11] 生成公众号文章...")
            wechat_draft = self._generate_wechat_draft(
                material_text=material_text,
                outline=outline,
                promo_angle=promo_angle.get("main_angle", ""),
                emotional_tone=promo_angle.get("emotional_tone", "温和、有生活感"),
                seasonal_keywords=seasonal_keywords,
                brand_voice=brand_voice,
            )
            result.wechat_draft = wechat_draft
            result.steps_completed.append("wechat_draft")

            titles = self._generate_titles(
                platform="wechat",
                promo_angle=promo_angle.get("main_angle", ""),
                content_summary=wechat_draft[:200],
            )
            result.titles = titles

            wechat_version_id = create_content_version(
                conn,
                project_id=project_id,
                title=titles[0] if titles else topic,
                body=wechat_draft,
                outline={"text": outline, "titles": titles},
                prompt_version=self.PROMPT_VERSION,
                model_name=self.llm.model,
                source_refs=material_ids,
                status="pending_review",
                store_id=store_id,
            )
            create_content_review(conn, content_version_id=wechat_version_id)
            result.wechat_version_id = wechat_version_id

        # ── Step 7: Xiaohongshu rewrite ──────────────────────────────────
        xhs_version_id = None
        if "xiaohongshu" in platforms:
            self.progress("[8/11] 改写小红书版本...")
            source_for_xhs = wechat_draft or self._quick_summary(material_text)
            xhs_draft = self._rewrite_xiaohongshu(source_for_xhs)
            result.xiaohongshu_draft = xhs_draft
            result.steps_completed.append("xiaohongshu_draft")

            xhs_titles = self._generate_titles(
                platform="xiaohongshu",
                promo_angle=promo_angle.get("main_angle", ""),
                content_summary=xhs_draft[:200],
            )
            if not result.titles:
                result.titles = xhs_titles

            xhs_version_id = create_content_version(
                conn,
                project_id=project_id,
                title=xhs_titles[0] if xhs_titles else topic,
                body=xhs_draft,
                outline={"titles": xhs_titles},
                prompt_version=self.PROMPT_VERSION,
                model_name=self.llm.model,
                source_refs=material_ids,
                status="pending_review",
                store_id=store_id,
            )
            create_content_review(conn, content_version_id=xhs_version_id)
            result.xiaohongshu_version_id = xhs_version_id

        # ── 辅助步骤: 人性化润色（消 AI 味）───────────────────────────────
        self.progress("[9/11] 人性化润色（消AI味）...")
        if result.wechat_draft:
            result.humanized_wechat = self._humanize_content(result.wechat_draft)
        if result.xiaohongshu_draft:
            result.humanized_xhs = self._humanize_content(result.xiaohongshu_draft)
        result.steps_completed.append("humanize")

        # ── Step 9: Pre-review check ─────────────────────────────────────
        self.progress("[10/11] 执行审核前检查...")
        if result.wechat_draft:
            content_for_review = result.humanized_wechat or result.wechat_draft
            result.pre_review_wechat = self._pre_review_check(
                "微信公众号", content_for_review
            )
        if result.xiaohongshu_draft:
            content_for_review = result.humanized_xhs or result.xiaohongshu_draft
            result.pre_review_xhs = self._pre_review_check(
                "小红书", content_for_review
            )
        result.steps_completed.append("pre_review")

        # ── Step 10: Cover image generation ──────────────────────────────
        if self.generate_cover:
            self.progress("[11/11] 生成封面图...")
            try:
                result = self._generate_cover_images(conn, result, platforms)
            except Exception as exc:
                self.progress(f"[10/10] 封面图生成失败（不影响文章）: {exc}")
                result.errors.append(f"cover_image: {exc}")

        update_promo_task(conn, promo_task_id=promo_task_id, status="completed")
        return result

    # ── LLM helpers ──────────────────────────────────────────────────────

    def _cleanup_material(self, raw_material: str) -> Dict[str, Any]:
        prompt = MATERIAL_CLEANUP_USER.format(raw_material=raw_material[:2000])
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=MATERIAL_CLEANUP_SYSTEM,
            max_tokens=1024,
            temperature=0.2,
        )
        return _parse_json_response(resp.content, default={
            "structured_material": raw_material,
            "key_facts": [],
            "missing_fields": [],
            "warnings": [],
        })

    def _detect_promo_angle(self, material_text: str, past_insights: str = "") -> Dict[str, Any]:
        prompt_extra = ""
        if past_insights:
            prompt_extra = f"\n\n历史高表现内容参考（小红书数据）：\n{past_insights}\n\n以上内容在素食领域表现优秀，可作为角度参考。"
        prompt = PROMO_ANGLE_USER.format(material_text=material_text) + prompt_extra
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=PROMO_ANGLE_SYSTEM,
            max_tokens=1024,
            temperature=0.3,
        )
        return _parse_json_response(resp.content, default={
            "main_angle": "食欲感型",
            "audience_fit": "综合",
            "emotional_tone": "温和、有生活感",
            "seasonal_fit": False,
            "tcm_expression_level": "无",
            "supporting_points": [],
            "risk_notes": [],
        })

    def _format_past_insights(self, top_content: List[Dict[str, Any]]) -> str:
        """Format top performing content as insights text for LLM."""
        if not top_content:
            return ""
        lines = []
        for i, item in enumerate(top_content, 1):
            title = item.get("title", "无标题")[:40]
            engagement = (
                item.get("likes") or 0
            ) + (
                item.get("comments") or 0
            ) + (
                item.get("shares") or 0
            ) + (
                item.get("favorites") or 0
            )
            body = (item.get("body") or "")[:150].replace("\n", " ")
            lines.append(
                f"{i}. 标题：「{title}」总互动:{engagement} 摘要:{body}…"
            )
        return "\n".join(lines)

    def _summarize_knowledge(self, knowledge_context: str, topic: str) -> str:
        prompt = KNOWLEDGE_SUMMARY_USER.format(
            knowledge_context=knowledge_context[:3000],
            write_goal=f'宣传与"{topic}"相关的素食内容',
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=KNOWLEDGE_SUMMARY_SYSTEM,
            max_tokens=512,
            temperature=0.3,
        )
        return resp.content.strip()

    def _judge_seasonal_fit(self, material_summary: str, has_seasonal: bool) -> Dict[str, Any]:
        prompt = SEASONAL_FIT_USER.format(
            material_summary=material_summary,
            current_season=self.current_season,
            has_seasonal_info="是" if has_seasonal else "否",
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=SEASONAL_FIT_SYSTEM,
            max_tokens=512,
            temperature=0.3,
        )
        return _parse_json_response(resp.content, default={
            "should_include_seasonal": False,
            "season_keywords": [],
            "tcm_expression_keywords": [],
            "opening_angle": "",
            "avoid_expressions": [],
            "tcm_level": "无",
        })

    def _generate_outline(
        self,
        *,
        material_text: str,
        platform: str,
        promo_angle: str,
        seasonal_framework: str,
        writing_tips: str,
    ) -> str:
        prompt = OUTLINE_USER.format(
            material_text=material_text,
            promo_angle=promo_angle or "自然切入",
            platform=platform,
            seasonal_framework=seasonal_framework or "不特别强调季节",
            writing_tips=writing_tips or "保持真实自然的品牌感",
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=OUTLINE_SYSTEM,
            max_tokens=1024,
            temperature=0.5,
        )
        return resp.content.strip()

    def _generate_wechat_draft(
        self,
        *,
        material_text: str,
        outline: str,
        promo_angle: str,
        emotional_tone: str,
        seasonal_keywords: str,
        brand_voice: str,
    ) -> str:
        prompt = WECHAT_DRAFT_USER.format(
            material_text=material_text,
            outline=outline,
            promo_angle=promo_angle or "自然真实",
            emotional_tone=emotional_tone or "温和、有生活感",
            seasonal_keywords=seasonal_keywords or "无特定季节关键词",
            brand_voice=brand_voice,
            word_count_range="1200–2200字",
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=WECHAT_DRAFT_SYSTEM,
            max_tokens=3500,
            temperature=0.7,
        )
        return resp.content.strip()

    def _rewrite_xiaohongshu(self, source_text: str) -> str:
        prompt = XIAOHONGSHU_REWRITE_USER.format(
            wechat_draft=source_text[:3000],
            word_count_range="600–1500字",
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=XIAOHONGSHU_REWRITE_SYSTEM,
            max_tokens=2000,
            temperature=0.8,
        )
        return resp.content.strip()

    def _humanize_content(self, draft: str) -> str:
        """消 AI 味：让文章读起来更像真人所写。"""
        if not draft or len(draft) < 50:
            return draft
        prompt = HUMANIZE_USER.format(article=draft[:4000])
        try:
            resp = self.llm.chat(
                [LLMMessage(role="user", content=prompt)],
                system=HUMANIZE_SYSTEM,
                max_tokens=3500,
                temperature=0.6,
            )
            return resp.content.strip()
        except Exception as exc:
            self.progress(f"[humanize] 失败，使用原始版本: {exc}")
            return draft

    def _generate_titles(
        self, *, platform: str, promo_angle: str, content_summary: str
    ) -> List[str]:
        prompt = TITLE_OPTIMIZER_USER.format(
            platform=platform,
            promo_angle=promo_angle or "自然真实",
            content_summary=content_summary,
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=SYSTEM_BASE,
            max_tokens=512,
            temperature=0.9,
        )
        lines = [l.strip() for l in resp.content.strip().splitlines() if l.strip()]
        return [_clean_title_line(l) for l in lines[:5]]

    def _pre_review_check(self, platform: str, draft_content: str) -> Dict[str, Any]:
        prompt = PRE_REVIEW_USER.format(
            platform=platform,
            draft_content=draft_content[:3000],
        )
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=PRE_REVIEW_SYSTEM,
            max_tokens=1024,
            temperature=0.3,
        )
        return _parse_json_response(resp.content, default={
            "review_conclusion": "小改后发布",
            "issue_tags": [],
            "priority_fixes": [],
            "strengths": [],
        })

    def _quick_summary(self, material_text: str) -> str:
        """Generate a brief content if no wechat draft is available."""
        prompt = f"请用 600 字内简洁描述以下素材的核心内容，作为小红书文案的基础：\n\n{material_text[:1000]}"
        resp = self.llm.chat(
            [LLMMessage(role="user", content=prompt)],
            system=SYSTEM_BASE,
            max_tokens=800,
            temperature=0.6,
        )
        return resp.content.strip()

    def _generate_cover_images(
        self,
        conn: sqlite3.Connection,
        result: "GenerationResult",
        platforms: List[str],
    ) -> "GenerationResult":
        """Generate cover images for each content version."""
        from ..image.cover import generate_cover

        # Generate cover for wechat version
        if result.wechat_version_id and result.wechat_draft:
            cover_result = generate_cover(
                result.wechat_draft,
                aspect="16:9",
                palette="warm",
            )
            if cover_result["ok"] and cover_result.get("image_path"):
                result.cover_image_path = cover_result["image_path"]
                create_content_image(
                    conn,
                    content_version_id=result.wechat_version_id,
                    image_type="cover",
                    image_path=cover_result["image_path"],
                    prompt_text=cover_result.get("prompt", ""),
                    style="warm",
                    metadata={"aspect": "16:9", "provider": "seedream"},
                )
                self.progress(f"[10/10] 公众号封面图已生成: {cover_result['image_path']}")
            else:
                error_msg = cover_result.get("error", "unknown error")
                self.progress(f"[10/10] 公众号封面图生成失败: {error_msg}")
                result.errors.append(f"wechat_cover: {error_msg}")

        # Generate cover for xiaohongshu version (3:4 ratio)
        if result.xiaohongshu_version_id and result.xiaohongshu_draft:
            xhs_cover_result = generate_cover(
                result.xiaohongshu_draft,
                aspect="3:4",
                palette="warm",
            )
            if xhs_cover_result["ok"] and xhs_cover_result.get("image_path"):
                if not result.cover_image_path:
                    result.cover_image_path = xhs_cover_result["image_path"]
                create_content_image(
                    conn,
                    content_version_id=result.xiaohongshu_version_id,
                    image_type="cover",
                    image_path=xhs_cover_result["image_path"],
                    prompt_text=xhs_cover_result.get("prompt", ""),
                    style="warm",
                    metadata={"aspect": "3:4", "provider": "seedream"},
                )
                self.progress(f"[10/10] 小红书封面图已生成: {xhs_cover_result['image_path']}")
            else:
                error_msg = xhs_cover_result.get("error", "unknown error")
                self.progress(f"[10/10] 小红书封面图生成失败: {error_msg}")
                result.errors.append(f"xhs_cover: {error_msg}")

        if result.cover_image_path:
            result.steps_completed.append("cover_image")

        return result


# ── Utilities ─────────────────────────────────────────────────────────────────

def _parse_json_response(text: str, *, default: Dict[str, Any]) -> Dict[str, Any]:
    """Extract and parse the first JSON object from LLM response text."""
    # Try to find JSON block
    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    # Try raw parse
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        return default


def _clean_title_line(line: str) -> str:
    """Strip leading numbers, dashes, quotes from title lines."""
    return re.sub(r"^[\d\.\-\*\s「」「」'\"]+", "", line).strip()


def _detect_season() -> str:
    """Detect the current season based on the system date."""
    from datetime import date

    month = date.today().month
    if month in (3, 4, 5):
        return "春季"
    if month in (6, 7, 8):
        return "夏季"
    if month in (9, 10, 11):
        return "秋季"
    return "冬季"
