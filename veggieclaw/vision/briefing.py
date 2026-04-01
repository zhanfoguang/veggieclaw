from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..llm.client import LLMClient, get_default_client


VISION_SYSTEM = (
    "你是素食餐饮内容策划助手。你会先看现场图片，再把可用于写文案的素材提炼成结构化摘要。"
    "只能基于图片里看得到或高概率能判断的信息来写，不要把看不清的内容说成事实。"
    "输出必须是 JSON，不要加解释。"
)


def analyze_promo_images(
    image_paths: List[str],
    *,
    promo_type: str,
    extra_context: str = "",
    llm: Optional[LLMClient] = None,
) -> Dict[str, Any]:
    if not image_paths:
        return {}

    resolved = [str(Path(path).expanduser().resolve()) for path in image_paths]
    prompt = _build_prompt(promo_type=promo_type, extra_context=extra_context, image_paths=resolved)
    client = llm or get_default_client()
    response = client.vision(
        prompt=prompt,
        image_paths=resolved,
        system=VISION_SYSTEM,
        max_tokens=1400,
        temperature=0.2,
    )
    parsed = _extract_json_object(response.content)
    parsed["image_paths"] = resolved
    parsed["promo_type"] = promo_type
    return _normalize_analysis(parsed)


def format_promo_image_brief(analysis: Dict[str, Any]) -> str:
    if not analysis:
        return ""

    lines = [
        "现场图片分析：",
        f"图片数量：{len(analysis.get('image_paths') or [])}",
        f"主体判断：{analysis.get('subject_guess')}" if analysis.get("subject_guess") else "",
        f"画面概述：{analysis.get('image_summary')}" if analysis.get("image_summary") else "",
        _format_list_line("可见细节", analysis.get("visible_points") or []),
        f"场景氛围：{analysis.get('scene_atmosphere')}" if analysis.get("scene_atmosphere") else "",
        _format_list_line("可写角度", analysis.get("writing_angles") or []),
        _format_list_line("谨慎点", analysis.get("caution_notes") or []),
    ]
    return "\n".join(line for line in lines if line)


def _format_list_line(label: str, values: List[str]) -> str:
    cleaned = [str(item).strip() for item in values if str(item).strip()]
    if not cleaned:
        return ""
    return f"{label}：" + "；".join(cleaned)


def _build_prompt(*, promo_type: str, extra_context: str, image_paths: List[str]) -> str:
    type_map = {
        "dish": "菜品宣发",
        "store": "门店宣发",
        "campaign": "活动宣发",
    }
    readable_type = type_map.get(promo_type, promo_type)
    return f"""请分析这组现场图片，任务类型是「{readable_type}」。

补充上下文：{extra_context or "无"}
图片路径：{", ".join(image_paths)}

请严格输出 JSON，字段如下：
{{
  "subject_guess": "如果能判断主体名称就写简短名称；看不出来就留空",
  "image_summary": "1-2 句概括画面主体和最重要的信息",
  "visible_points": ["3-6 条图片里明确能看到的细节"],
  "scene_atmosphere": "画面的氛围、环境或情绪感受",
  "writing_angles": ["3 条适合写文案的切入角度"],
  "caution_notes": ["2-4 条不能乱写或不够确定的点，没有就空数组"]
}}

要求：
1. 优先提炼可直接进入宣发文案的视觉信息。
2. 不要杜撰口味、价格、成分、活动规则等图片看不出的事实。
3. 如果是门店图，注意空间氛围、动线、光线、人与环境关系。
4. 如果是菜品图，注意摆盘、颜色、食材可见度、现场感。
5. 如果是活动图，注意人群、动作、情绪、活动信号。
"""


def _extract_json_object(text: str) -> Dict[str, Any]:
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        raise ValueError(f"vision response did not contain JSON: {text}")
    return json.loads(match.group())


def _normalize_analysis(data: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "subject_guess": str(data.get("subject_guess") or "").strip(),
        "image_summary": str(data.get("image_summary") or "").strip(),
        "visible_points": _normalize_list(data.get("visible_points")),
        "scene_atmosphere": str(data.get("scene_atmosphere") or "").strip(),
        "writing_angles": _normalize_list(data.get("writing_angles")),
        "caution_notes": _normalize_list(data.get("caution_notes")),
        "image_paths": [str(item) for item in data.get("image_paths") or []],
        "promo_type": str(data.get("promo_type") or "").strip(),
    }


def _normalize_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []
