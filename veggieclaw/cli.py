from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import DEFAULT_DB_PATH, DEFAULT_WECHAT_SERVICE_URL
from .db import (
    connect,
    create_content_image,
    create_task_run,
    initialize,
    rebuild_fts,
    update_task_run,
    upsert_material_labels,
)
from .ui import serve_ui
from .wechat.client import WechatApiError, WechatClient
from .wechat.service import read_recent_log, start_service
from .wechat.storage import upsert_materials, upsert_source


def _print(data: Dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _progress(message: str) -> None:
    print(message, flush=True)


def _normalize_publish_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())


def _merge_multiline_text(existing: str, addition: str) -> str:
    left = (existing or "").strip()
    right = (addition or "").strip()
    if left and right:
        return left + "\n" + right
    return left or right


def _collect_image_args(args: argparse.Namespace) -> List[str]:
    raw_items = getattr(args, "image", None) or []
    paths: List[str] = []
    for item in raw_items:
        for piece in str(item).split(","):
            path = piece.strip()
            if path:
                paths.append(path)
    return paths


def _default_topic_from_images(promo_type: str, subject_guess: str) -> str:
    if subject_guess:
        return subject_guess
    if promo_type == "dish":
        return "现场菜品随拍"
    if promo_type == "store":
        return "门店现场随拍"
    return "现场活动随拍"


def _analyze_write_images(args: argparse.Namespace, *, promo_type: str) -> Dict[str, Any]:
    image_paths = _collect_image_args(args)
    if not image_paths:
        return {}

    from .vision import analyze_promo_images

    analysis = analyze_promo_images(
        image_paths,
        promo_type=promo_type,
        extra_context=getattr(args, "image_context", "") or "",
    )
    setattr(args, "_image_analysis", analysis)
    return analysis


def _apply_image_analysis_to_input(
    promo_input: Any,
    *,
    promo_type: str,
    analysis: Dict[str, Any],
    image_context: str = "",
) -> None:
    if not analysis:
        return

    from .vision import format_promo_image_brief

    field_map = {
        "dish": "image_assets",
        "store": "environment_photos",
        "campaign": "campaign_assets",
    }
    target_field = field_map[promo_type]
    existing = getattr(promo_input, target_field, "") or ""
    brief = format_promo_image_brief(analysis)
    setattr(promo_input, target_field, _merge_multiline_text(existing, brief))

    if image_context:
        promo_input.owner_notes = _merge_multiline_text(
            getattr(promo_input, "owner_notes", "") or "",
            f"图片补充上下文：{image_context}",
        )


def cmd_db_init(args: argparse.Namespace) -> None:
    path = initialize(Path(args.db_path))
    _print({"ok": True, "db_path": str(path)})


def cmd_wechat_service_start(args: argparse.Namespace) -> None:
    result = start_service(host=args.host, port=args.port, wait_seconds=args.wait_seconds)
    if not result["ok"]:
        result["recent_log"] = read_recent_log()
        raise SystemExit(json.dumps(result, ensure_ascii=False, indent=2))
    _print(result)


def cmd_wechat_auth_status(args: argparse.Namespace) -> None:
    client = WechatClient(base_url=args.base_url, auth_key=args.auth_key)
    _print(client.check_login())


def cmd_wechat_search(args: argparse.Namespace) -> None:
    client = WechatClient(base_url=args.base_url, auth_key=args.auth_key)
    _print(client.search_account(keyword=args.keyword, begin=args.begin, size=args.size))


def cmd_wechat_sync_index(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    client = WechatClient(
        base_url=args.base_url,
        auth_key=args.auth_key,
        page_delay_seconds=args.page_delay_seconds,
        retry_attempts=args.retry_attempts,
        retry_backoff_seconds=args.retry_backoff_seconds,
    )

    if not args.fakeid and not args.keyword:
        raise SystemExit("either --fakeid or --keyword is required")

    if args.fakeid:
        fakeid = args.fakeid
        account_name = args.account_name or args.fakeid
        account_metadata: Dict[str, Any] = {"fakeid": fakeid}
    else:
        search_data = client.search_account(keyword=args.keyword, size=args.search_size)
        accounts = search_data.get("list") or []
        if not accounts:
            raise SystemExit(f"no account found for keyword: {args.keyword}")
        target = accounts[0]
        fakeid = target["fakeid"]
        account_name = target.get("nickname") or args.keyword
        account_metadata = target

    from .db import connect

    total_upserted = 0
    total_articles = 0
    begin = 0
    page_no = 0
    task_run_id = None
    with connect(db_path) as conn:
        task_input = {
            "base_url": args.base_url,
            "keyword": args.keyword,
            "fakeid": args.fakeid,
            "account_name": args.account_name,
            "page_size": args.page_size,
        }
        task_run_id = create_task_run(
            conn,
            task_type="wechat.sync_index",
            task_key=fakeid if args.fakeid else (args.keyword or "wechat"),
            input_data=task_input,
            status="running",
        )
        source_id = upsert_source(
            conn,
            source_type="wechat",
            name=account_name,
            account_identifier=fakeid,
            auth_config={"base_url": args.base_url, "auth_key": args.auth_key},
            store_id=getattr(args, "store_id", 1),
        )
        try:
            _progress(f"[wechat.sync-index] start account={account_name} fakeid={fakeid}")
            while True:
                data = client.list_articles(fakeid=fakeid, begin=begin, size=args.page_size)
                batch = data.get("articles") or []
                if not batch:
                    break
                page_no += 1
                total_articles += len(batch)
                total_upserted += upsert_materials(
                    conn,
                    source_id=source_id,
                    platform="wechat",
                    items=batch,
                    store_id=getattr(args, "store_id", 1),
                )
                conn.commit()
                _progress(
                    f"[wechat.sync-index] page={page_no} batch={len(batch)} total={total_articles}"
                )
                if len(batch) < args.page_size:
                    break
                begin += args.page_size
                if args.page_delay_seconds > 0:
                    import time

                    time.sleep(args.page_delay_seconds)
        except Exception as exc:
            update_task_run(
                conn,
                task_run_id=task_run_id,
                status="failed",
                output_data={
                    "account": account_name,
                    "fakeid": fakeid,
                    "page_no": page_no,
                    "article_count": total_articles,
                    "upserted": total_upserted,
                },
                error_message=str(exc),
            )
            conn.commit()
            raise

        result = {
            "ok": True,
            "db_path": str(db_path),
            "account": account_metadata,
            "fakeid": fakeid,
            "article_count": total_articles,
            "upserted": total_upserted,
            "task_run_id": task_run_id,
            "page_count": page_no,
        }
        update_task_run(
            conn,
            task_run_id=task_run_id,
            status="succeeded",
            output_data=result,
        )
        conn.commit()

    _print(result)


def cmd_wechat_list_recent(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .db import connect

    query = """
        SELECT
            m.id,
            s.name AS source,
            m.title,
            m.author,
            m.published_at,
            m.url
        FROM materials m
        LEFT JOIN sources s ON s.id = m.source_id
        WHERE m.platform = 'wechat'
        ORDER BY m.id DESC
        LIMIT ?
    """

    with connect(db_path) as conn:
        rows = conn.execute(query, (args.limit,)).fetchall()

    _print(
        {
            "ok": True,
            "db_path": str(db_path),
            "count": len(rows),
            "items": [dict(row) for row in rows],
        }
    )


def cmd_wechat_sources(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .db import connect

    query = """
        SELECT
            s.id,
            s.name,
            s.account_identifier,
            COUNT(m.id) AS article_count
        FROM sources s
        LEFT JOIN materials m ON m.source_id = s.id AND m.platform = 'wechat'
        WHERE s.type = 'wechat'
        GROUP BY s.id, s.name, s.account_identifier
        ORDER BY article_count DESC, s.id DESC
    """

    with connect(db_path) as conn:
        rows = conn.execute(query).fetchall()

    _print(
        {
            "ok": True,
            "db_path": str(db_path),
            "count": len(rows),
            "items": [dict(row) for row in rows],
        }
    )


def cmd_wechat_tasks(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .db import connect

    query = """
        SELECT
            id,
            task_type,
            task_key,
            status,
            error_message,
            started_at,
            finished_at
        FROM task_runs
        ORDER BY id DESC
        LIMIT ?
    """

    with connect(db_path) as conn:
        rows = conn.execute(query, (args.limit,)).fetchall()

    _print(
        {
            "ok": True,
            "db_path": str(db_path),
            "count": len(rows),
            "items": [dict(row) for row in rows],
        }
    )


def cmd_viewer_serve(args: argparse.Namespace) -> None:
    serve_ui(host=args.host, port=args.port, db_path=Path(args.db_path))


def cmd_wechat_fetch_content(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .wechat.content_fetch import batch_fetch_content

    result = batch_fetch_content(
        db_path=db_path,
        limit=args.limit,
        platform="wechat",
        source_id=args.source_id or None,
        delay_seconds=args.delay_seconds,
        progress_callback=_progress,
    )
    _print(result)


# ── Knowledge base commands ────────────────────────────────────────────────────

def cmd_kb_search(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .knowledge.retrieval import search_materials_fts

    results = search_materials_fts(
        args.query,
        db_path=db_path,
        limit=args.limit,
        platform=args.platform or None,
        topic=args.topic or None,
        audience=args.audience or None,
    )
    _print({"ok": True, "query": args.query, "count": len(results), "items": results})


def cmd_kb_reindex(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .db import connect

    with connect(db_path) as conn:
        rebuild_fts(conn)
        conn.commit()
    _print({"ok": True, "message": "FTS index rebuilt"})


def cmd_kb_label(args: argparse.Namespace) -> None:
    """Manually assign labels to a material."""
    db_path = initialize(Path(args.db_path))
    from .db import connect

    with connect(db_path) as conn:
        upsert_material_labels(
            conn,
            material_id=args.material_id,
            topic_primary=args.topic_primary or None,
            topic_secondary=args.topic_secondary or None,
            audience=args.audience or None,
            style=args.style or None,
            quality_score=float(args.quality_score) if args.quality_score is not None else None,
            reuse_mode=args.reuse_mode or None,
        )
        conn.commit()
    _print({"ok": True, "material_id": args.material_id})


def cmd_kb_autolabel(args: argparse.Namespace) -> None:
    """Use LLM to auto-label materials missing labels."""
    db_path = initialize(Path(args.db_path))
    from .db import connect
    from .llm.client import get_default_client
    from .llm.client import LLMMessage

    label_prompt_system = (
        "你是内容分类助手。根据素材内容，输出分类标签，严格按 JSON 输出，不要有额外说明。"
    )
    label_prompt_user = """请为以下素材打标签：

标题：{title}
内容摘要（前500字）：{excerpt}

请输出 JSON：
{{
  "topic_primary": "素食入门|营养科学|健康生活方式|食谱与日常饮食|环保与可持续|动物伦理|人物故事|禅意生活|佛学与饮食观|四季时令养生|节气饮食灵感|门店宣发|菜品介绍|其他",
  "topic_secondary": "次级主题（可选，简短描述）",
  "audience": "入门素食者|健康导向人群|价值观导向人群|禅意佛学相关人群|综合",
  "style": "科普|情感|实用|争议|禅意|佛学表达|宣发",
  "quality_score": 0.0到1.0的评分（内容完整、观点清晰、表达自然得高分）,
  "reuse_mode": "可直接引用|仅可改写|仅供启发"
}}"""

    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT m.id, m.title, SUBSTR(COALESCE(m.clean_text, m.summary, ''), 1, 500) AS excerpt
            FROM materials m
            LEFT JOIN material_labels ml ON ml.material_id = m.id
            WHERE ml.material_id IS NULL
            LIMIT ?
            """,
            (args.limit,),
        ).fetchall()

    if not rows:
        _print({"ok": True, "message": "No unlabelled materials found"})
        return

    llm = get_default_client()
    labelled = 0
    with connect(db_path) as conn:
        for row in rows:
            prompt = label_prompt_user.format(
                title=row["title"] or "",
                excerpt=row["excerpt"] or "",
            )
            try:
                resp = llm.chat(
                    [LLMMessage(role="user", content=prompt)],
                    system=label_prompt_system,
                    max_tokens=512,
                    temperature=0.2,
                )
                import re
                match = re.search(r"\{[\s\S]*\}", resp.content)
                if match:
                    data = json.loads(match.group())
                    upsert_material_labels(
                        conn,
                        material_id=row["id"],
                        topic_primary=data.get("topic_primary"),
                        topic_secondary=data.get("topic_secondary"),
                        audience=data.get("audience"),
                        style=data.get("style"),
                        quality_score=data.get("quality_score"),
                        reuse_mode=data.get("reuse_mode"),
                    )
                    labelled += 1
                    _progress(f"[kb.autolabel] labelled material_id={row['id']} topic={data.get('topic_primary')}")
            except Exception as exc:
                _progress(f"[kb.autolabel] SKIP material_id={row['id']} error={exc}")
        conn.commit()

    _print({"ok": True, "labelled": labelled, "total_processed": len(rows)})


# ── Write (generation) commands ────────────────────────────────────────────────

def _run_write(args: argparse.Namespace, promo_input: Any) -> None:
    from .generation.pipeline import GenerationPipeline
    from .llm.client import get_default_client

    db_path = initialize(Path(args.db_path))

    platforms = []
    if args.platform == "both":
        platforms = ["wechat", "xiaohongshu"]
    else:
        platforms = [args.platform]

    def progress(msg: str) -> None:
        _progress(msg)

    pipeline = GenerationPipeline(
        db_path=db_path,
        knowledge_limit=getattr(args, "knowledge_limit", 5),
        progress_callback=progress,
        store_id=getattr(args, "store_id", 1),
    )

    result = pipeline.run(promo_input, platforms=platforms)

    output: Dict[str, Any] = {
        "ok": True,
        "promo_task_id": result.promo_task_id,
        "content_project_id": result.content_project_id,
        "steps_completed": result.steps_completed,
        "promo_angle": result.promo_angle,
        "titles": result.titles,
    }

    if result.wechat_version_id:
        output["wechat"] = {
            "version_id": result.wechat_version_id,
            "draft_preview": result.wechat_draft[:300] + "..." if len(result.wechat_draft) > 300 else result.wechat_draft,
            "pre_review": result.pre_review_wechat,
        }

    if result.xiaohongshu_version_id:
        output["xiaohongshu"] = {
            "version_id": result.xiaohongshu_version_id,
            "draft_preview": result.xiaohongshu_draft[:300] + "..." if len(result.xiaohongshu_draft) > 300 else result.xiaohongshu_draft,
            "pre_review": result.pre_review_xhs,
        }

    if result.cover_image_path:
        output["cover_image"] = result.cover_image_path

    if getattr(args, "output_dir", None):
        _save_drafts(Path(args.output_dir), result)
        output["saved_to"] = args.output_dir

    if result.errors:
        output["errors"] = result.errors

    image_analysis = getattr(args, "_image_analysis", None)
    if image_analysis:
        output["image_analysis"] = image_analysis

    _print(output)


def _save_drafts(output_dir: Path, result: Any) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    if result.wechat_draft:
        (output_dir / f"wechat_v{result.wechat_version_id}.md").write_text(
            result.wechat_draft, encoding="utf-8"
        )
    if result.xiaohongshu_draft:
        (output_dir / f"xiaohongshu_v{result.xiaohongshu_version_id}.md").write_text(
            result.xiaohongshu_draft, encoding="utf-8"
        )
    meta = {
        "promo_task_id": result.promo_task_id,
        "content_project_id": result.content_project_id,
        "promo_angle": result.promo_angle,
        "seasonal_fit": result.seasonal_fit,
        "titles": result.titles,
        "pre_review_wechat": result.pre_review_wechat,
        "pre_review_xhs": result.pre_review_xhs,
    }
    (output_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def cmd_write_preview_image(args: argparse.Namespace) -> None:
    from .vision import generate_image_copy_preview

    image_paths = _collect_image_args(args)
    if not image_paths:
        raise SystemExit("error: at least one --image is required")

    platforms = [args.platform] if args.platform != "both" else ["wechat", "xiaohongshu"]
    result = generate_image_copy_preview(
        image_paths,
        promo_type=args.preview_type,
        platforms=platforms,
        image_context=args.image_context or "",
        subject_hint=args.subject_hint or "",
        brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
        owner_notes=args.owner_notes or "",
    )
    _print(
        {
            "ok": True,
            "preview_type": args.preview_type,
            "platforms": platforms,
            **result,
        }
    )


def cmd_write_dish(args: argparse.Namespace) -> None:
    from .generation.inputs import DishPromoInput

    image_analysis = _analyze_write_images(args, promo_type="dish")

    if args.input_file:
        promo_input = DishPromoInput.from_json(Path(args.input_file).read_text(encoding="utf-8"))
    else:
        dish_name = args.dish_name or (
            _default_topic_from_images("dish", image_analysis.get("subject_guess", ""))
            if image_analysis else ""
        )
        if not dish_name:
            raise SystemExit(
                "error: --dish-name is required when --input-file is not provided\n"
                "  tip: pass a JSON file with --input-file, see examples/ for templates\n"
                "  or pass --image so the system can infer a temporary主题名 from现场图片"
            )
        promo_input = DishPromoInput(
            dish_name=dish_name,
            dish_subtitle=args.dish_subtitle or "",
            ingredients=args.ingredients or "",
            taste_profile=args.taste_profile or "",
            seasonal_context=args.seasonal_context or "",
            tcm_keywords=args.tcm_keywords or "",
            owner_notes=args.owner_notes or "",
            brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
            platform=args.platform,
        )
    _apply_image_analysis_to_input(
        promo_input,
        promo_type="dish",
        analysis=image_analysis,
        image_context=args.image_context or "",
    )
    _run_write(args, promo_input)


def cmd_write_store(args: argparse.Namespace) -> None:
    from .generation.inputs import StorePromoInput

    image_analysis = _analyze_write_images(args, promo_type="store")

    if args.input_file:
        promo_input = StorePromoInput.from_json(Path(args.input_file).read_text(encoding="utf-8"))
    else:
        store_name = args.store_name or (
            _default_topic_from_images("store", image_analysis.get("subject_guess", ""))
            if image_analysis else ""
        )
        if not store_name:
            raise SystemExit(
                "error: --store-name is required when --input-file is not provided\n"
                "  tip: pass a JSON file with --input-file, see examples/ for templates\n"
                "  or pass --image so the system can build a现场门店内容草稿"
            )
        promo_input = StorePromoInput(
            store_name=store_name,
            store_tagline=args.store_tagline or "",
            brand_story=args.brand_story or "",
            atmosphere_keywords=args.atmosphere_keywords or "",
            seasonal_theme=args.seasonal_theme or "",
            owner_notes=args.owner_notes or "",
            brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
            platform=args.platform,
        )
    _apply_image_analysis_to_input(
        promo_input,
        promo_type="store",
        analysis=image_analysis,
        image_context=args.image_context or "",
    )
    _run_write(args, promo_input)


def cmd_write_campaign(args: argparse.Namespace) -> None:
    from .generation.inputs import CampaignPromoInput

    image_analysis = _analyze_write_images(args, promo_type="campaign")

    if args.input_file:
        promo_input = CampaignPromoInput.from_json(
            Path(args.input_file).read_text(encoding="utf-8")
        )
    else:
        campaign_name = args.campaign_name or (
            _default_topic_from_images("campaign", image_analysis.get("subject_guess", ""))
            if image_analysis else ""
        )
        if not campaign_name:
            raise SystemExit(
                "error: --campaign-name is required when --input-file is not provided\n"
                "  tip: pass a JSON file with --input-file, see examples/ for templates\n"
                "  or pass --image so the system can从现场图里先提炼活动主题"
            )
        promo_input = CampaignPromoInput(
            campaign_name=campaign_name,
            campaign_type=args.campaign_type or "",
            target_audience=args.target_audience or "",
            offer_details=args.offer_details or "",
            emotional_hook=args.emotional_hook or "",
            seasonal_context=args.seasonal_context or "",
            owner_notes=args.owner_notes or "",
            brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
            platform=args.platform,
        )
    _apply_image_analysis_to_input(
        promo_input,
        promo_type="campaign",
        analysis=image_analysis,
        image_context=args.image_context or "",
    )
    _run_write(args, promo_input)


# ── Review commands ────────────────────────────────────────────────────────────

def cmd_review_list(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .review.queue import list_pending_reviews

    items = list_pending_reviews(
        db_path=db_path,
        status=args.status,
        limit=args.limit,
        platform=args.platform or None,
    )
    _print({"ok": True, "count": len(items), "status_filter": args.status, "items": items})


def cmd_review_show(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .review.queue import get_review_detail

    detail = get_review_detail(args.id, db_path=db_path)
    if detail is None:
        raise SystemExit(f"version id {args.id} not found")
    _print({"ok": True, **detail})


def cmd_review_approve(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .review.queue import approve_review

    approve_review(
        args.id,
        db_path=db_path,
        reviewer=args.reviewer or None,
        notes=args.notes or None,
    )
    _print({"ok": True, "action": "approved", "version_id": args.id})


def cmd_review_reject(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .review.queue import reject_review

    if not args.notes:
        raise SystemExit("--notes is required when rejecting")
    reject_review(
        args.id,
        db_path=db_path,
        reviewer=args.reviewer or None,
        notes=args.notes,
        issue_tags=args.issue_tags or None,
    )
    _print({"ok": True, "action": "rejected", "version_id": args.id})


def cmd_review_publish(args: argparse.Namespace) -> None:
    db_path = initialize(Path(args.db_path))
    from .review.queue import mark_published

    publish_job_id = mark_published(
        args.id,
        db_path=db_path,
        platform=args.platform or None,
    )
    _print({
        "ok": True,
        "action": "publish_job_created",
        "version_id": args.id,
        "publish_job_id": publish_job_id,
    })


# ── Format commands (xiaohu-wechat-format integration) ───────────────────────

XIAOHU_FORMAT_SCRIPT = Path.home() / ".openclaw" / "services" / "xiaohu-wechat-format" / "scripts" / "format.py"


def cmd_format_article(args: argparse.Namespace) -> None:
    """Format a markdown article (or DB version) with xiaohu-wechat-format."""
    import subprocess

    if not XIAOHU_FORMAT_SCRIPT.exists():
        raise SystemExit(
            f"xiaohu-wechat-format not found at {XIAOHU_FORMAT_SCRIPT}\n"
            "请先在 OpenClaw 中安装该技能"
        )

    if args.version_id:
        # Pull article body from DB, save to temp file
        db_path = initialize(Path(args.db_path))
        body = _get_version_body(db_path, args.version_id)
        title_row = None
        with connect(db_path) as conn:
            title_row = conn.execute(
                "SELECT title FROM content_versions WHERE id = ?", (args.version_id,)
            ).fetchone()
        title = title_row["title"] if title_row else f"article_{args.version_id}"
        tmp_md = Path("/tmp") / f"veggieclaw_v{args.version_id}.md"
        tmp_md.write_text(body, encoding="utf-8")
        input_path = str(tmp_md)
        print(f"[format] 从 DB 读取 version_id={args.version_id} → {tmp_md}", flush=True)
    elif args.input:
        input_path = args.input
    else:
        raise SystemExit("--version-id 或 --input 必须提供其一")

    cmd = ["python3", str(XIAOHU_FORMAT_SCRIPT), "--input", input_path]
    if args.theme:
        cmd += ["--theme", args.theme]
    else:
        cmd += ["--gallery"]
    if args.output_dir:
        cmd += ["--output", args.output_dir]
    if args.no_open:
        cmd += ["--no-open"]
    if args.recommend:
        for t in args.recommend.split(","):
            cmd += ["--recommend", t.strip()]

    print(f"[format] 调用: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=False)


# ── Publish commands (xhs-mcp integration) ────────────────────────────────────

def _find_xhs_duplicate_candidates(
    db_path: Path,
    *,
    post_title: str,
    post_content: str,
    limit: int = 20,
) -> list[Dict[str, Any]]:
    from .publish import build_xhs_content

    target_title = _normalize_publish_text(post_title)
    target_content = _normalize_publish_text(post_content)

    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                pj.id,
                pj.content_version_id,
                pj.platform,
                pj.status,
                pj.published_at,
                pj.result_json,
                cv.title AS version_title,
                cv.body AS version_body
            FROM publish_jobs pj
            JOIN content_versions cv ON cv.id = pj.content_version_id
            WHERE pj.platform = 'xiaohongshu'
              AND pj.status = 'published'
            ORDER BY COALESCE(pj.published_at, pj.created_at) DESC, pj.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    matches = []
    for row in rows:
        result_json = json.loads(row["result_json"]) if row["result_json"] else {}
        submitted_title = result_json.get("submitted_title")
        submitted_content = result_json.get("submitted_content")
        if submitted_title or submitted_content:
            compare_title = str(submitted_title or "")
            compare_content = str(submitted_content or "")
            source = "submitted_snapshot"
        else:
            rebuilt = build_xhs_content(
                full_body=row["version_body"] or "",
                title=row["version_title"] or "",
            )
            compare_title = rebuilt.title
            compare_content = rebuilt.content
            source = "reconstructed_from_version"

        normalized_title = _normalize_publish_text(compare_title)
        normalized_content = _normalize_publish_text(compare_content)
        same_title = normalized_title == target_title
        same_content = normalized_content == target_content
        if not same_title and not same_content:
            continue

        matches.append(
            {
                "job_id": row["id"],
                "content_version_id": row["content_version_id"],
                "published_at": row["published_at"],
                "note_id": result_json.get("note_id"),
                "url": result_json.get("url"),
                "match_type": "title+content" if same_title and same_content else (
                    "content_only" if same_content else "title_only"
                ),
                "compare_source": source,
                "title": compare_title,
            }
        )
    return matches

def cmd_publish_xhs(args: argparse.Namespace) -> None:
    """Build a Xiaohongshu post and publish via xhs-mcp."""
    from .publish import build_xhs_content, publish_xhs

    db_path = initialize(Path(args.db_path))
    from .db import update_publish_job

    version_id = args.version_id

    # Load content
    if version_id:
        body = _get_version_body(db_path, version_id)
        with connect(db_path) as conn:
            row = conn.execute(
                "SELECT title FROM content_versions WHERE id = ?", (version_id,)
            ).fetchone()
        orig_title = row['title'] if row else ''
        # Find associated cover image for this version
        image_paths = []
        if not args.cover_image:
            with connect(db_path) as conn:
                img_row = conn.execute(
                    "SELECT image_path FROM content_images "
                    "WHERE content_version_id = ? AND image_type = 'cover' "
                    "ORDER BY id DESC LIMIT 1",
                    (version_id,),
                ).fetchone()
                if img_row:
                    image_paths = [img_row['image_path']]
        else:
            image_paths = [args.cover_image]
    elif args.input:
        body = Path(args.input).read_text(encoding='utf-8')
        orig_title = Path(args.input).stem
        image_paths = [args.cover_image] if args.cover_image else []
        version_id = None
    else:
        raise SystemExit("--version-id 或 --input 必须提供其一")

    # Build XHS post
    extra_tags = args.tags.split(',') if args.tags else []
    extra_tags = [t.strip() for t in extra_tags if t.strip()]

    post = build_xhs_content(
        full_body=body,
        extra_tags=extra_tags,
        title=orig_title,
    )
    if image_paths:
        post.image_paths = image_paths

    duplicate_candidates = _find_xhs_duplicate_candidates(
        db_path,
        post_title=post.title,
        post_content=post.content,
    )
    blocking_duplicates = [
        item for item in duplicate_candidates if item["match_type"] in {"title+content", "content_only"}
    ]

    # Show preview
    print(f"=== 小红书预览 ===")
    print(f"标题（{len(post.title)}字）: {post.title}")
    print(f"正文（{len(post.content)}字，上限1000）:")
    print(post.content)
    print(f"话题标签: {' '.join('#'+t for t in post.tags)}")
    print(f"图片: {post.image_paths or '无'}")
    if duplicate_candidates:
        print("重复检测:")
        for item in duplicate_candidates:
            print(
                f"- 命中 {item['match_type']} | job={item['job_id']} | "
                f"version={item['content_version_id']} | {item['published_at'] or 'unknown'} | "
                f"{item['compare_source']} | {item['title']}"
            )
    print(f"================")

    if args.dry_run:
        _print({
            "ok": True,
            "action": "dry_run",
            "title": post.title,
            "content_len": len(post.content),
            "tags": post.tags,
            "images": post.image_paths,
            "duplicate_candidates": duplicate_candidates,
        })
        return

    if blocking_duplicates and not args.allow_duplicate:
        raise SystemExit(
            "检测到与近期已发布内容重复的小红书文案，已阻止发布。\n"
            "先运行 `publish audit --job-id <id>` 核对历史发布，"
            "若确认要重复发布，再显式加 `--allow-duplicate`。"
        )

    # Publish (xhs-mcp handles auth; raise if it fails)
    result = publish_xhs(post)
    if not result.get('success'):
        raise SystemExit(f"发布失败: {result.get('error', result)}")

    # Write publish record back to DB
    if version_id:
        import datetime
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with connect(db_path) as conn:
            update_publish_job(
                conn,
                content_version_id=version_id,
                platform="xiaohongshu",
                status="published",
                result_json={
                    "note_id": result.get("noteId"),
                    "url": result.get("url"),
                    "title": result.get("title"),
                    "image_count": result.get("imageCount"),
                    "tags": result.get("tags"),
                    "submitted_title": post.title,
                    "submitted_content": post.content,
                    "submitted_tags": post.tags,
                    "submitted_images": post.image_paths,
                },
                published_at=now,
            )
            # Update content_version status
            conn.execute(
                "UPDATE content_versions SET status = 'published' WHERE id = ?",
                (version_id,),
            )
            conn.commit()

    _print({"ok": True, "action": "published", "xhs_result": result})


# ── XHS Stats commands ─────────────────────────────────────────────────────────

def cmd_xhs_stats(args: argparse.Namespace) -> None:
    """Fetch Xiaohongshu stats for published notes and store in DB."""
    import datetime

    from .publish import fetch_xhs_user_notes, match_notes_to_publish_jobs

    db_path = initialize(Path(args.db_path))
    from .db import connect, get_publish_jobs_with_xhs, upsert_performance_metrics

    def _to_int(value: object) -> Optional[int]:
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    # 1. Fetch notes from Xiaohongshu
    notes_result = fetch_xhs_user_notes(limit=args.limit)
    if not notes_result.get('success'):
        raise SystemExit(f"获取小红书笔记失败: {notes_result.get('error')}")

    xhs_notes = notes_result.get('data', [])
    if not xhs_notes:
        _print({"ok": True, "message": "小红书暂无已发布笔记"})
        return

    # 2. Find matching publish_jobs in DB
    with connect(db_path) as conn:
        publish_jobs = get_publish_jobs_with_xhs(conn, limit=args.limit)
    jobs_by_id = {job["id"]: job for job in publish_jobs}

    # 3. Match by note_id
    matched = match_notes_to_publish_jobs(xhs_notes, publish_jobs)

    # 4. Write stats to DB
    rows_updated = 0
    captured_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    warnings = []
    engagement_groups: dict[tuple[object, object, object, object], list[str]] = {}
    for job_id, note in matched:
        engagement_key = (
            note.get('likeCount'),
            note.get('commentCount'),
            note.get('shareCount'),
            note.get('collectCount'),
        )
        note_id = str(note.get('id') or "")
        engagement_groups.setdefault(engagement_key, []).append(note_id)

        with connect(db_path) as conn:
            upsert_performance_metrics(
                conn,
                publish_job_id=job_id,
                likes=_to_int(note.get('likeCount')),
                comments=_to_int(note.get('commentCount')),
                shares=_to_int(note.get('shareCount')),
                favorites=_to_int(note.get('collectCount')),
                views=None,  # Xiaohongshu API doesn't expose views for own notes
                raw_json=note,
                captured_at=captured_at,
                store_id=jobs_by_id.get(job_id, {}).get("store_id"),
            )
            conn.commit()
        rows_updated += 1

    for counts, note_ids in engagement_groups.items():
        if len(note_ids) > 1 and any(value not in (None, 0) for value in counts):
            warnings.append(
                f"多条笔记返回了完全相同的互动数据 {counts}，建议人工复核 xhs-mcp 返回值: {', '.join(note_ids)}"
            )

    _print({
        "ok": True,
        "notes_found": len(xhs_notes),
        "matched_to_db": len(matched),
        "stats_updated": rows_updated,
        "notes": [
            {
                "id": n.get('id'),
                "title": n.get('title'),
                "likes": n.get('likeCount'),
                "comments": n.get('commentCount'),
                "collects": n.get('collectCount'),
                "published_at": n.get('publishTime'),
            }
            for n in xhs_notes
        ],
        "warnings": warnings,
    })


def _truncate_text(value: str, limit: int = 240) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def cmd_publish_audit(args: argparse.Namespace) -> None:
    """Inspect publish jobs and compare submitted payload vs current reconstruction."""
    from .publish import build_xhs_content

    db_path = initialize(Path(args.db_path))

    with connect(db_path) as conn:
        if args.job_id:
            row = conn.execute(
                """
                SELECT
                    pj.id,
                    pj.content_version_id,
                    pj.platform,
                    pj.status,
                    pj.publish_mode,
                    pj.published_at,
                    pj.created_at,
                    pj.result_json,
                    pj.store_id,
                    cv.title AS version_title,
                    cv.body AS version_body,
                    cv.status AS version_status
                FROM publish_jobs pj
                JOIN content_versions cv ON cv.id = pj.content_version_id
                WHERE pj.id = ?
                """,
                (args.job_id,),
            ).fetchone()
            if not row:
                raise SystemExit(f"publish job {args.job_id} not found")

            image_rows = conn.execute(
                """
                SELECT image_path
                FROM content_images
                WHERE content_version_id = ? AND image_type = 'cover'
                ORDER BY id DESC
                """,
                (row["content_version_id"],),
            ).fetchall()
            image_paths = [item["image_path"] for item in image_rows]

            metric_row = conn.execute(
                """
                SELECT likes, comments, shares, favorites, views, captured_at
                FROM performance_metrics
                WHERE publish_job_id = ?
                ORDER BY captured_at DESC, id DESC
                LIMIT 1
                """,
                (args.job_id,),
            ).fetchone()

        else:
            rows = conn.execute(
                """
                SELECT
                    pj.id,
                    pj.content_version_id,
                    pj.platform,
                    pj.status,
                    pj.published_at,
                    pj.result_json,
                    cv.title AS version_title
                FROM publish_jobs pj
                JOIN content_versions cv ON cv.id = pj.content_version_id
                ORDER BY COALESCE(pj.published_at, pj.created_at) DESC, pj.id DESC
                LIMIT ?
                """,
                (args.limit,),
            ).fetchall()

            items = []
            for row in rows:
                result_json = json.loads(row["result_json"]) if row["result_json"] else {}
                items.append(
                    {
                        "job_id": row["id"],
                        "content_version_id": row["content_version_id"],
                        "platform": row["platform"],
                        "status": row["status"],
                        "published_at": row["published_at"],
                        "version_title": row["version_title"],
                        "note_id": result_json.get("note_id"),
                        "url": result_json.get("url"),
                        "has_submitted_snapshot": bool(result_json.get("submitted_content")),
                    }
                )

            _print({"ok": True, "mode": "list", "count": len(items), "items": items})
            return

    result_json = json.loads(row["result_json"]) if row["result_json"] else {}
    current_post = build_xhs_content(
        full_body=row["version_body"] or "",
        title=row["version_title"] or "",
    )
    if image_paths:
        current_post.image_paths = image_paths

    submitted_title = result_json.get("submitted_title")
    submitted_content = result_json.get("submitted_content")
    submitted_tags = result_json.get("submitted_tags") or []
    submitted_images = result_json.get("submitted_images") or []
    has_snapshot = bool(submitted_title or submitted_content or submitted_images)

    warnings = []
    if not has_snapshot:
        warnings.append("这条历史发布记录没有保存 submitted_* 快照，无法 100% 还原当时实际发出的正文。")

    _print(
        {
            "ok": True,
            "mode": "detail",
            "job": {
                "id": row["id"],
                "content_version_id": row["content_version_id"],
                "platform": row["platform"],
                "status": row["status"],
                "publish_mode": row["publish_mode"],
                "published_at": row["published_at"],
                "created_at": row["created_at"],
                "store_id": row["store_id"],
                "note_id": result_json.get("note_id"),
                "url": result_json.get("url"),
            },
            "source_version": {
                "title": row["version_title"],
                "status": row["version_status"],
                "body_preview": _truncate_text(row["version_body"] or "", limit=420),
                "cover_images": image_paths,
            },
            "submitted_snapshot": {
                "available": has_snapshot,
                "title": submitted_title,
                "content_preview": _truncate_text(submitted_content or "", limit=420),
                "tags": submitted_tags,
                "images": submitted_images,
            },
            "current_reconstruction": {
                "title": current_post.title,
                "content_preview": _truncate_text(current_post.content, limit=420),
                "tags": current_post.tags,
                "images": current_post.image_paths,
            },
            "comparison": {
                "title_same": submitted_title == current_post.title if has_snapshot else None,
                "content_same": submitted_content == current_post.content if has_snapshot else None,
                "images_same": submitted_images == current_post.image_paths if has_snapshot else None,
                "platform_returned_title": result_json.get("title"),
                "platform_returned_tags": result_json.get("tags"),
            },
            "latest_metrics": dict(metric_row) if metric_row else None,
            "warnings": warnings,
        }
    )


# ── Image generation commands ─────────────────────────────────────────────────

def _get_version_body(db_path: Path, version_id: int) -> str:
    """Read content_version body from DB."""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT body FROM content_versions WHERE id = ?", (version_id,)
        ).fetchone()
    if not row or not row["body"]:
        raise SystemExit(f"content version {version_id} not found or has no body")
    return row["body"]


def cmd_image_cover(args: argparse.Namespace) -> None:
    from .image.cover import generate_cover

    db_path = initialize(Path(args.db_path))

    if args.version_id:
        content = _get_version_body(db_path, args.version_id)
    elif args.input:
        content = Path(args.input).read_text(encoding="utf-8")
    else:
        raise SystemExit("either --version-id or --input is required")

    result = generate_cover(
        content,
        output_path=args.output or "",
        aspect=args.aspect,
        palette=args.palette or "",
        rendering=args.rendering or "",
    )

    if result["ok"] and result.get("image_path") and args.version_id:
        with connect(db_path) as conn:
            create_content_image(
                conn,
                content_version_id=args.version_id,
                image_type="cover",
                image_path=result["image_path"],
                style=args.palette or "",
                metadata={"aspect": args.aspect, "rendering": args.rendering or ""},
            )
            conn.commit()

    _print(result)


def cmd_image_xhs(args: argparse.Namespace) -> None:
    from .image.xhs import generate_xhs_images

    db_path = initialize(Path(args.db_path))

    if args.version_id:
        content = _get_version_body(db_path, args.version_id)
    elif args.input:
        content = Path(args.input).read_text(encoding="utf-8")
    else:
        raise SystemExit("either --version-id or --input is required")

    result = generate_xhs_images(
        content,
        output_dir=args.output_dir or "",
        style=args.style or "",
        layout=args.layout or "",
        image_count=args.count,
    )

    if result["ok"] and result.get("image_files") and args.version_id:
        with connect(db_path) as conn:
            for img_path in result["image_files"]:
                create_content_image(
                    conn,
                    content_version_id=args.version_id,
                    image_type="xhs_series",
                    image_path=img_path,
                    style=args.style or "",
                    metadata={"layout": args.layout or ""},
                )
            conn.commit()

    _print(result)


def cmd_image_illustrate(args: argparse.Namespace) -> None:
    from .image.illustrator import generate_article_illustrations

    db_path = initialize(Path(args.db_path))

    if args.version_id:
        # Save version body to a temp file for the illustrator
        import tempfile

        body = _get_version_body(db_path, args.version_id)
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", delete=False, encoding="utf-8"
        ) as f:
            f.write(body)
            article_path = f.name
    elif args.input:
        article_path = args.input
    else:
        raise SystemExit("either --version-id or --input is required")

    result = generate_article_illustrations(
        article_path,
        output_dir=args.output_dir or "",
        style=args.style or "",
        density=args.density,
    )

    if result["ok"] and result.get("image_files") and args.version_id:
        with connect(db_path) as conn:
            for img_path in result["image_files"]:
                create_content_image(
                    conn,
                    content_version_id=args.version_id,
                    image_type="illustration",
                    image_path=img_path,
                    style=args.style or "",
                    metadata={"density": args.density},
                )
            conn.commit()

    # Clean up temp file if we created one
    if args.version_id:
        Path(article_path).unlink(missing_ok=True)

    _print(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="VeggieClaw CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    db_parser = subparsers.add_parser("db", help="database operations")
    db_subparsers = db_parser.add_subparsers(dest="db_command", required=True)
    db_init = db_subparsers.add_parser("init", help="initialize SQLite schema")
    db_init.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    db_init.set_defaults(func=cmd_db_init)

    wechat_parser = subparsers.add_parser("wechat", help="wechat collection commands")
    wechat_subparsers = wechat_parser.add_subparsers(dest="wechat_command", required=True)

    service_parser = wechat_subparsers.add_parser("service", help="manage local wechat service")
    service_subparsers = service_parser.add_subparsers(dest="service_command", required=True)
    service_start = service_subparsers.add_parser("start", help="start local service")
    service_start.add_argument("--host", default="127.0.0.1")
    service_start.add_argument("--port", type=int, default=3000)
    service_start.add_argument("--wait-seconds", type=int, default=30)
    service_start.set_defaults(func=cmd_wechat_service_start)

    auth_parser = wechat_subparsers.add_parser("auth", help="auth-key utilities")
    auth_subparsers = auth_parser.add_subparsers(dest="auth_command", required=True)
    auth_status = auth_subparsers.add_parser("status", help="check auth-key status")
    auth_status.add_argument("--base-url", default=DEFAULT_WECHAT_SERVICE_URL)
    auth_status.add_argument("--auth-key", required=True)
    auth_status.set_defaults(func=cmd_wechat_auth_status)

    search_parser = wechat_subparsers.add_parser("search", help="search account by keyword")
    search_parser.add_argument("--base-url", default=DEFAULT_WECHAT_SERVICE_URL)
    search_parser.add_argument("--auth-key", required=True)
    search_parser.add_argument("--keyword", required=True)
    search_parser.add_argument("--begin", type=int, default=0)
    search_parser.add_argument("--size", type=int, default=5)
    search_parser.set_defaults(func=cmd_wechat_search)

    sync_parser = wechat_subparsers.add_parser("sync-index", help="sync article index into SQLite")
    sync_parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    sync_parser.add_argument("--base-url", default=DEFAULT_WECHAT_SERVICE_URL)
    sync_parser.add_argument("--auth-key", required=True)
    sync_parser.add_argument("--keyword", help="account search keyword")
    sync_parser.add_argument("--fakeid", help="target fakeid")
    sync_parser.add_argument("--account-name", help="display name when fakeid is given")
    sync_parser.add_argument("--search-size", type=int, default=5)
    sync_parser.add_argument("--page-size", type=int, default=10)
    sync_parser.add_argument("--page-delay-seconds", type=float, default=1.0)
    sync_parser.add_argument("--retry-attempts", type=int, default=4)
    sync_parser.add_argument("--retry-backoff-seconds", type=float, default=3.0)
    sync_parser.add_argument("--store-id", type=int, default=1, help="store ID for multi-store isolation")
    sync_parser.set_defaults(func=cmd_wechat_sync_index)

    list_recent_parser = wechat_subparsers.add_parser(
        "list-recent", help="show recently synced wechat articles"
    )
    list_recent_parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    list_recent_parser.add_argument("--limit", type=int, default=10)
    list_recent_parser.set_defaults(func=cmd_wechat_list_recent)

    sources_parser = wechat_subparsers.add_parser(
        "sources", help="show synced wechat source statistics"
    )
    sources_parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    sources_parser.set_defaults(func=cmd_wechat_sources)

    tasks_parser = wechat_subparsers.add_parser(
        "tasks", help="show recent wechat sync task runs"
    )
    tasks_parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    tasks_parser.add_argument("--limit", type=int, default=10)
    tasks_parser.set_defaults(func=cmd_wechat_tasks)

    fetch_content_parser = wechat_subparsers.add_parser(
        "fetch-content", help="fetch and store article body text for synced materials"
    )
    fetch_content_parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    fetch_content_parser.add_argument(
        "--limit", type=int, default=20, help="max articles to fetch in this run"
    )
    fetch_content_parser.add_argument(
        "--source-id", type=int, default=0, help="only fetch from this source ID"
    )
    fetch_content_parser.add_argument(
        "--delay-seconds",
        type=float,
        default=2.0,
        help="seconds to wait between requests (default: 2.0)",
    )
    fetch_content_parser.set_defaults(func=cmd_wechat_fetch_content)

    viewer_parser = subparsers.add_parser("viewer", help="local SQLite viewer")
    viewer_subparsers = viewer_parser.add_subparsers(dest="viewer_command", required=True)
    viewer_serve = viewer_subparsers.add_parser("serve", help="serve a local read-only viewer")
    viewer_serve.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    viewer_serve.add_argument("--host", default="127.0.0.1")
    viewer_serve.add_argument("--port", type=int, default=8787)
    viewer_serve.set_defaults(func=cmd_viewer_serve)

    # ── kb (knowledge base) ──────────────────────────────────────────────
    kb_parser = subparsers.add_parser("kb", help="knowledge base operations")
    kb_subparsers = kb_parser.add_subparsers(dest="kb_command", required=True)

    kb_search = kb_subparsers.add_parser("search", help="full-text search materials")
    kb_search.add_argument("query", help="search query")
    kb_search.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    kb_search.add_argument("--limit", type=int, default=10)
    kb_search.add_argument("--platform", default="")
    kb_search.add_argument("--topic", default="")
    kb_search.add_argument("--audience", default="")
    kb_search.set_defaults(func=cmd_kb_search)

    kb_reindex = kb_subparsers.add_parser("reindex", help="rebuild FTS index")
    kb_reindex.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    kb_reindex.set_defaults(func=cmd_kb_reindex)

    kb_label = kb_subparsers.add_parser("label", help="manually label a material")
    kb_label.add_argument("material_id", type=int)
    kb_label.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    kb_label.add_argument("--topic-primary", default="")
    kb_label.add_argument("--topic-secondary", default="")
    kb_label.add_argument("--audience", default="")
    kb_label.add_argument("--style", default="")
    kb_label.add_argument("--quality-score", type=float, default=None)
    kb_label.add_argument("--reuse-mode", default="")
    kb_label.set_defaults(func=cmd_kb_label)

    kb_autolabel = kb_subparsers.add_parser(
        "autolabel", help="use LLM to auto-label unlabelled materials"
    )
    kb_autolabel.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    kb_autolabel.add_argument("--limit", type=int, default=20)
    kb_autolabel.set_defaults(func=cmd_kb_autolabel)

    # ── write (content generation) ───────────────────────────────────────
    write_parser = subparsers.add_parser("write", help="generate promo content")
    write_subparsers = write_parser.add_subparsers(dest="write_command", required=True)

    _add_write_common = lambda p: (  # noqa: E731
        p.add_argument("--db-path", default=str(DEFAULT_DB_PATH)),
        p.add_argument(
            "--platform",
            default="both",
            choices=["wechat", "xiaohongshu", "both"],
            help="target platform(s)",
        ),
        p.add_argument("--output-dir", default="", help="save drafts to this directory"),
        p.add_argument(
            "--knowledge-limit", type=int, default=5, help="max knowledge articles to retrieve"
        ),
        p.add_argument("--input-file", default="", help="path to JSON input file"),
        p.add_argument("--brand-voice", default="", help="override brand voice description"),
        p.add_argument("--owner-notes", default=""),
        p.add_argument(
            "--image",
            action="append",
            default=[],
            help="现场图片路径，可重复传入多个，也支持单次逗号分隔多个路径",
        ),
        p.add_argument(
            "--image-context",
            default="",
            help="给图片补充一点人工上下文，帮助模型避免误判（如 门店午市实拍 / 新品试菜现场）",
        ),
        p.add_argument("--store-id", type=int, default=1, help="store ID for multi-store isolation"),
    )

    write_dish = write_subparsers.add_parser("dish", help="generate dish promo content")
    _add_write_common(write_dish)
    write_dish.add_argument("--dish-name", default="", help="dish name (if not using --input-file)")
    write_dish.add_argument("--dish-subtitle", default="")
    write_dish.add_argument("--ingredients", default="")
    write_dish.add_argument("--taste-profile", default="")
    write_dish.add_argument("--seasonal-context", default="")
    write_dish.add_argument("--tcm-keywords", default="")
    write_dish.set_defaults(func=cmd_write_dish)

    write_store = write_subparsers.add_parser("store", help="generate store promo content")
    _add_write_common(write_store)
    write_store.add_argument("--store-name", default="", help="store name (if not using --input-file)")
    write_store.add_argument("--store-tagline", default="")
    write_store.add_argument("--brand-story", default="")
    write_store.add_argument("--atmosphere-keywords", default="")
    write_store.add_argument("--seasonal-theme", default="")
    write_store.set_defaults(func=cmd_write_store)

    write_campaign = write_subparsers.add_parser("campaign", help="generate campaign promo content")
    _add_write_common(write_campaign)
    write_campaign.add_argument("--campaign-name", default="", help="campaign name")
    write_campaign.add_argument("--campaign-type", default="")
    write_campaign.add_argument("--target-audience", default="")
    write_campaign.add_argument("--offer-details", default="")
    write_campaign.add_argument("--emotional-hook", default="")
    write_campaign.add_argument("--seasonal-context", default="")
    write_campaign.set_defaults(func=cmd_write_campaign)

    write_preview = write_subparsers.add_parser(
        "preview-image",
        help="只基于现场图片生成文案预览，不入库",
    )
    write_preview.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    write_preview.add_argument(
        "--platform",
        default="xiaohongshu",
        choices=["wechat", "xiaohongshu", "both"],
        help="预览目标平台",
    )
    write_preview.add_argument(
        "--preview-type",
        default="dish",
        choices=["dish", "store", "campaign"],
        help="现场图片对应的内容类型",
    )
    write_preview.add_argument(
        "--image",
        action="append",
        default=[],
        help="现场图片路径，可重复传入多个，也支持单次逗号分隔多个路径",
    )
    write_preview.add_argument(
        "--image-context",
        default="",
        help="给图片补充一点人工上下文，帮助模型避免误判（如 门店午市实拍 / 新品试菜现场）",
    )
    write_preview.add_argument("--subject-hint", default="", help="主题提示，如 菜名 / 门店名 / 活动主题")
    write_preview.add_argument("--brand-voice", default="", help="override brand voice description")
    write_preview.add_argument("--owner-notes", default="")
    write_preview.set_defaults(func=cmd_write_preview_image)

    # ── review ───────────────────────────────────────────────────────────
    review_parser = subparsers.add_parser("review", help="content review workflow")
    review_subparsers = review_parser.add_subparsers(dest="review_command", required=True)

    review_list = review_subparsers.add_parser("list", help="list content pending review")
    review_list.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    review_list.add_argument("--status", default="pending_review",
                             help="filter by review_status (pending_review|approved|rejected)")
    review_list.add_argument("--limit", type=int, default=20)
    review_list.add_argument("--platform", default="")
    review_list.set_defaults(func=cmd_review_list)

    review_show = review_subparsers.add_parser("show", help="show full draft and review status")
    review_show.add_argument("id", type=int, help="content_version id")
    review_show.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    review_show.set_defaults(func=cmd_review_show)

    review_approve = review_subparsers.add_parser("approve", help="approve a content version")
    review_approve.add_argument("id", type=int, help="content_version id")
    review_approve.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    review_approve.add_argument("--reviewer", default="")
    review_approve.add_argument("--notes", default="")
    review_approve.set_defaults(func=cmd_review_approve)

    review_reject = review_subparsers.add_parser("reject", help="reject a content version")
    review_reject.add_argument("id", type=int, help="content_version id")
    review_reject.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    review_reject.add_argument("--reviewer", default="")
    review_reject.add_argument("--notes", required=True, help="rejection reason (required)")
    review_reject.add_argument("--issue-tags", default="", help="comma-separated issue tags")
    review_reject.set_defaults(func=cmd_review_reject)

    review_publish = review_subparsers.add_parser(
        "publish", help="mark approved version as ready to publish"
    )
    review_publish.add_argument("id", type=int, help="content_version id")
    review_publish.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    review_publish.add_argument("--platform", default="")
    review_publish.set_defaults(func=cmd_review_publish)

    # ── format (xiaohu-wechat-format) ────────────────────────────────────
    format_parser = subparsers.add_parser("format", help="排版微信公众号文章（集成 xiaohu-wechat-format）")
    format_parser.add_argument("--version-id", type=int, default=0, help="从 DB 读取 content_version id")
    format_parser.add_argument("--input", default="", help="Markdown 文件路径")
    format_parser.add_argument("--theme", default="", help="直接指定主题（跳过画廊，如 terracotta / newspaper / mint-fresh）")
    format_parser.add_argument("--output-dir", default="", help="输出目录")
    format_parser.add_argument("--recommend", default="", help="推荐主题，逗号分隔（如 terracotta,mint-fresh,coffee-house）")
    format_parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器画廊")
    format_parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    format_parser.set_defaults(func=cmd_format_article)

    # ── publish (xhs-mcp integration) ──────────────────────────────────
    publish_parser = subparsers.add_parser("publish", help="发布内容到小红书（集成 xhs-mcp）")
    publish_subparsers = publish_parser.add_subparsers(dest="publish_command", required=True)

    publish_xhs_sub = publish_subparsers.add_parser("xhs", help="发布图文到小红书")
    publish_xhs_sub.add_argument("--version-id", type=int, default=0,
                                  help="从 DB 读取 content_version id")
    publish_xhs_sub.add_argument("--input", default="", help="Markdown 文件路径")
    publish_xhs_sub.add_argument("--tags", default="",
                                  help="额外话题标签，逗号分隔（如 素食料理,健康饮食）")
    publish_xhs_sub.add_argument("--cover-image", default="",
                                  help="封面图片路径（自动从 DB 关联的 cover 图）")
    publish_xhs_sub.add_argument("--allow-duplicate", action="store_true",
                                  help="允许与近期已发布的小红书内容重复，默认会阻止重复正文发布")
    publish_xhs_sub.add_argument("--dry-run", action="store_true",
                                  help="仅预览，不实际发布")
    publish_xhs_sub.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    publish_xhs_sub.set_defaults(func=cmd_publish_xhs)

    publish_stats_sub = publish_subparsers.add_parser(
        "stats", help="采集小红书笔记表现数据（点赞/评论/收藏/分享）并入库"
    )
    publish_stats_sub.add_argument("--limit", type=int, default=20,
                                    help="采集最近 N 条笔记（默认 20）")
    publish_stats_sub.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    publish_stats_sub.set_defaults(func=cmd_xhs_stats)

    publish_audit_sub = publish_subparsers.add_parser(
        "audit", help="查看发布记录与发布快照，审计是否发串/发重"
    )
    publish_audit_sub.add_argument("--job-id", type=int, default=0,
                                   help="查看单条 publish_job 详情")
    publish_audit_sub.add_argument("--limit", type=int, default=10,
                                   help="未指定 --job-id 时，列出最近 N 条发布记录")
    publish_audit_sub.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    publish_audit_sub.set_defaults(func=cmd_publish_audit)

    # ── image (image generation) ────────────────────────────────────────
    image_parser = subparsers.add_parser("image", help="generate images using baoyu-skills")
    image_subparsers = image_parser.add_subparsers(dest="image_command", required=True)

    image_cover = image_subparsers.add_parser("cover", help="generate cover image")
    image_cover.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    image_cover.add_argument("--version-id", type=int, default=0, help="content_version id")
    image_cover.add_argument("--input", default="", help="path to markdown file")
    image_cover.add_argument("--output", default="", help="output image path")
    image_cover.add_argument("--aspect", default="16:9", help="aspect ratio (16:9, 1:1, 3:4)")
    image_cover.add_argument("--palette", default="", help="color palette (auto/warm/earth/elegant)")
    image_cover.add_argument("--rendering", default="", help="rendering style")
    image_cover.set_defaults(func=cmd_image_cover)

    image_xhs = image_subparsers.add_parser("xhs", help="generate Xiaohongshu infographic series")
    image_xhs.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    image_xhs.add_argument("--version-id", type=int, default=0, help="content_version id")
    image_xhs.add_argument("--input", default="", help="path to markdown file")
    image_xhs.add_argument("--output-dir", default="", help="output directory")
    image_xhs.add_argument("--style", default="", help="visual style (warm/fresh/minimal)")
    image_xhs.add_argument("--layout", default="", help="layout type (balanced/sparse/list)")
    image_xhs.add_argument("--count", type=int, default=0, help="number of images (0=auto)")
    image_xhs.set_defaults(func=cmd_image_xhs)

    image_illustrate = image_subparsers.add_parser(
        "illustrate", help="generate article illustrations"
    )
    image_illustrate.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    image_illustrate.add_argument("--version-id", type=int, default=0, help="content_version id")
    image_illustrate.add_argument("--input", default="", help="path to markdown file")
    image_illustrate.add_argument("--output-dir", default="", help="output directory")
    image_illustrate.add_argument("--style", default="", help="visual style (warm/minimal/watercolor)")
    image_illustrate.add_argument("--density", default="balanced", help="illustration density (sparse/balanced/dense)")
    image_illustrate.set_defaults(func=cmd_image_illustrate)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except WechatApiError as exc:
        raise SystemExit(str(exc))


if __name__ == "__main__":
    main()
