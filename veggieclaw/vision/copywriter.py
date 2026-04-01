from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from ..llm.client import LLMClient, LLMMessage, get_default_client
from .briefing import analyze_promo_images, format_promo_image_brief


COPYWRITER_SYSTEM = (
    "你是素食餐饮内容策划助手。你会基于现场图片分析结果，先给判断，再写出可直接拿来改的文案预览。"
    "文案要直接、有画面感、有转化力，但不能杜撰图片里看不出来的事实。"
    "输出必须是 JSON。"
)


def generate_image_copy_preview(
    image_paths: List[str],
    *,
    promo_type: str,
    platforms: List[str],
    image_context: str = "",
    subject_hint: str = "",
    brand_voice: str = "温和自然，有生活感，不说教，不过度夸张",
    owner_notes: str = "",
    llm: Optional[LLMClient] = None,
) -> Dict[str, Any]:
    analysis = analyze_promo_images(
        image_paths,
        promo_type=promo_type,
        extra_context=image_context,
        llm=llm,
    )
    brief = format_promo_image_brief(analysis)
    prompt = _build_preview_prompt(
        promo_type=promo_type,
        platforms=platforms,
        image_context=image_context,
        subject_hint=subject_hint,
        brand_voice=brand_voice,
        owner_notes=owner_notes,
        image_brief=brief,
    )
    client = llm or get_default_client()
    response = client.chat(
        [LLMMessage(role="user", content=prompt)],
        system=COPYWRITER_SYSTEM,
        max_tokens=2200,
        temperature=0.7,
    )
    preview = _extract_json_object(response.content)
    return {
        "image_analysis": analysis,
        "preview": {
            "core_judgment": str(preview.get("core_judgment") or "").strip(),
            "recommended_angle": str(preview.get("recommended_angle") or "").strip(),
            "titles": _normalize_list(preview.get("titles")),
            "wechat_preview": str(preview.get("wechat_preview") or "").strip(),
            "xiaohongshu_preview": str(preview.get("xiaohongshu_preview") or "").strip(),
            "risk_notes": _normalize_list(preview.get("risk_notes")),
            "next_actions": _normalize_list(preview.get("next_actions")),
        },
    }


def _build_preview_prompt(
    *,
    promo_type: str,
    platforms: List[str],
    image_context: str,
    subject_hint: str,
    brand_voice: str,
    owner_notes: str,
    image_brief: str,
) -> str:
    readable_type = {
        "dish": "菜品宣发",
        "store": "门店宣发",
        "campaign": "活动宣发",
    }.get(promo_type, promo_type)
    requested = ", ".join(platforms)
    return f"""请基于下面的现场图片分析，直接生成一版可用于内容策划的文案预览。

任务类型：{readable_type}
目标平台：{requested}
主题提示：{subject_hint or "无，需你根据图片判断"}
图片补充上下文：{image_context or "无"}
品牌语气：{brand_voice}
补充备注：{owner_notes or "无"}

{image_brief}

请严格输出 JSON：
{{
  "core_judgment": "一句话判断，这组图最值得写什么",
  "recommended_angle": "明确推荐的宣发角度",
  "titles": ["3 个标题候选"],
  "wechat_preview": "如果目标平台包含 wechat，输出 250-450 字预览；否则留空字符串",
  "xiaohongshu_preview": "如果目标平台包含 xiaohongshu，输出 180-320 字预览；否则留空字符串",
  "risk_notes": ["2-4 条不能乱写的风险提示"],
  "next_actions": ["2-4 条下一步建议，比如还需要补什么现场信息"]
}}

要求：
1. 先给判断，不要一上来堆描述。
2. 文案要有画面感，但不能瞎补口味、价格、活动规则、销量等事实。
3. 如果图片信息不足，就明确指出缺口，不要硬写满。
4. 标题要有吸引力，但不要浮夸油腻。
"""


def _extract_json_object(text: str) -> Dict[str, Any]:
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        raise ValueError(f"copy preview response did not contain JSON: {text}")
    return json.loads(match.group())


def _normalize_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []
