from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict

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


def cmd_write_dish(args: argparse.Namespace) -> None:
    from .generation.inputs import DishPromoInput

    if args.input_file:
        promo_input = DishPromoInput.from_json(Path(args.input_file).read_text(encoding="utf-8"))
    else:
        if not args.dish_name:
            raise SystemExit(
                "error: --dish-name is required when --input-file is not provided\n"
                "  tip: pass a JSON file with --input-file, see examples/ for templates"
            )
        promo_input = DishPromoInput(
            dish_name=args.dish_name,
            dish_subtitle=args.dish_subtitle or "",
            ingredients=args.ingredients or "",
            taste_profile=args.taste_profile or "",
            seasonal_context=args.seasonal_context or "",
            tcm_keywords=args.tcm_keywords or "",
            owner_notes=args.owner_notes or "",
            brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
            platform=args.platform,
        )
    _run_write(args, promo_input)


def cmd_write_store(args: argparse.Namespace) -> None:
    from .generation.inputs import StorePromoInput

    if args.input_file:
        promo_input = StorePromoInput.from_json(Path(args.input_file).read_text(encoding="utf-8"))
    else:
        if not args.store_name:
            raise SystemExit(
                "error: --store-name is required when --input-file is not provided\n"
                "  tip: pass a JSON file with --input-file, see examples/ for templates"
            )
        promo_input = StorePromoInput(
            store_name=args.store_name,
            store_tagline=args.store_tagline or "",
            brand_story=args.brand_story or "",
            atmosphere_keywords=args.atmosphere_keywords or "",
            seasonal_theme=args.seasonal_theme or "",
            owner_notes=args.owner_notes or "",
            brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
            platform=args.platform,
        )
    _run_write(args, promo_input)


def cmd_write_campaign(args: argparse.Namespace) -> None:
    from .generation.inputs import CampaignPromoInput

    if args.input_file:
        promo_input = CampaignPromoInput.from_json(
            Path(args.input_file).read_text(encoding="utf-8")
        )
    else:
        if not args.campaign_name:
            raise SystemExit(
                "error: --campaign-name is required when --input-file is not provided\n"
                "  tip: pass a JSON file with --input-file, see examples/ for templates"
            )
        promo_input = CampaignPromoInput(
            campaign_name=args.campaign_name,
            campaign_type=args.campaign_type or "",
            target_audience=args.target_audience or "",
            offer_details=args.offer_details or "",
            emotional_hook=args.emotional_hook or "",
            seasonal_context=args.seasonal_context or "",
            owner_notes=args.owner_notes or "",
            brand_voice=args.brand_voice or "温和自然，有生活感，不说教，不过度夸张",
            platform=args.platform,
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

def cmd_publish_xhs(args: argparse.Namespace) -> None:
    """Build a Xiaohongshu post and publish via xhs-mcp."""
    from .publish import build_xhs_content, check_xhs_login, publish_xhs

    # Check login status first (skip for dry-run)
    if not args.dry_run:
        login_status = check_xhs_login()
        if not login_status.get('logged_in'):
            raise SystemExit(
                "未登录小红书，请先运行:\n"
                "  xhs-mcp login\n"
                "（会打开浏览器扫码登录，登录成功后再重试）"
            )

    db_path = initialize(Path(args.db_path))

    # Load content
    if args.version_id:
        body = _get_version_body(db_path, args.version_id)
        with connect(db_path) as conn:
            row = conn.execute(
                "SELECT title FROM content_versions WHERE id = ?", (args.version_id,)
            ).fetchone()
        orig_title = row['title'] if row else ''
    elif args.input:
        body = Path(args.input).read_text(encoding='utf-8')
        orig_title = Path(args.input).stem
    else:
        raise SystemExit("--version-id 或 --input 必须提供其一")

    # Build XHS post
    extra_tags = args.tags.split(',') if args.tags else []
    extra_tags = [t.strip() for t in extra_tags if t.strip()]

    post = build_xhs_content(
        full_body=body,
        extra_tags=extra_tags,
    )

    # Show preview
    print(f"=== 小红书预览 ===")
    print(f"标题（{len(post.title)}字）: {post.title}")
    print(f"正文（{len(post.content)}字，上限1000）:")
    print(post.content)
    print(f"话题标签: {' '.join('#'+t for t in post.tags)}")
    print(f"图片: {post.image_paths or '无'}")
    print(f"================")

    if args.dry_run:
        _print({
            "ok": True,
            "action": "dry_run",
            "title": post.title,
            "content_len": len(post.content),
            "tags": post.tags,
            "images": post.image_paths,
        })
        return

    # Publish
    result = publish_xhs(post)
    _print({"ok": True, "action": "published", "xhs_result": result})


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
    publish_xhs_sub.add_argument("--dry-run", action="store_true",
                                  help="仅预览，不实际发布")
    publish_xhs_sub.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    publish_xhs_sub.set_defaults(func=cmd_publish_xhs)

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
