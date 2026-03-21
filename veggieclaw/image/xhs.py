"""Xiaohongshu infographic series generation via baoyu-image-gen.

Builds per-slide prompts from Xiaohongshu copy, then calls
baoyu-image-gen/scripts/main.ts in batch mode.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from .config import ensure_image_output_dir
from .runner import run_image_gen

# Default slide count when not specified
DEFAULT_IMAGE_COUNT = 5

XHS_PROMPT_TEMPLATE = """\
Generate a Xiaohongshu (Little Red Book) infographic card image.

Card {index} of {total} — {section_hint}

Content:
{section_content}

Style requirements:
- Format: vertical 3:4 card suitable for Xiaohongshu
- Style: {style_desc}
- Layout: {layout_desc}
- Text language: Chinese
- Include readable Chinese text content on the card
- Clean, aesthetically pleasing, Instagram/Xiaohongshu-quality design
- Suitable for a vegetarian food / healthy lifestyle brand
"""


def _split_content_to_sections(content: str, count: int) -> List[str]:
    """Split content into sections for multi-card generation."""
    lines = [l.strip() for l in content.strip().splitlines() if l.strip()]
    if len(lines) <= count:
        # Pad with empty sections
        return lines + [""] * (count - len(lines))
    # Group lines evenly
    chunk_size = max(1, len(lines) // count)
    sections = []
    for i in range(count):
        start = i * chunk_size
        end = start + chunk_size if i < count - 1 else len(lines)
        sections.append("\n".join(lines[start:end]))
    return sections


def generate_xhs_images(
    content: str,
    *,
    output_dir: str = "",
    style: str = "",
    layout: str = "",
    image_count: int = 0,
    provider: str = "",
    model: str = "",
    timeout: int = 300,
) -> Dict[str, Any]:
    """Generate a series of Xiaohongshu infographic images.

    Args:
        content: Xiaohongshu copy/content text.
        output_dir: Directory for output images. Auto-generated if empty.
        style: Visual style (warm / fresh / minimal / elegant / etc.).
        layout: Layout type (balanced / sparse / list / grid / etc.).
        image_count: Number of images. 0 = automatic (default 5).
        provider: Image generation provider.
        model: Specific model ID.
        timeout: Generation timeout in seconds.

    Returns:
        Dict with ok, image_files list, and metadata.
    """
    if output_dir:
        out_dir = Path(output_dir)
    else:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = ensure_image_output_dir(f"xhs/{timestamp}")

    count = image_count if image_count > 0 else DEFAULT_IMAGE_COUNT
    sections = _split_content_to_sections(content, count)
    style_desc = style if style else "warm, natural tones suitable for vegetarian food content"
    layout_desc = layout if layout else "balanced, clean composition"

    # Build batch file for multi-image generation
    section_hints = ["封面/标题页", "正文页", "要点页", "详情页", "结尾/总结页"]
    tasks = []
    for i, section in enumerate(sections[:count]):
        hint = section_hints[i] if i < len(section_hints) else f"第{i+1}页"
        prompt_text = XHS_PROMPT_TEMPLATE.format(
            index=i + 1,
            total=count,
            section_hint=hint,
            section_content=section[:300] if section else "(visual continuation)",
            style_desc=style_desc,
            layout_desc=layout_desc,
        )
        # Write prompt to temp file
        prompt_file = out_dir / f"prompt-{i+1:02d}.md"
        out_dir.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text(prompt_text, encoding="utf-8")

        task: Dict[str, Any] = {
            "id": f"xhs-{i+1:02d}",
            "promptFiles": [str(prompt_file)],
            "image": str(out_dir / f"xhs-{i+1:02d}.png"),
            "ar": "3:4",
        }
        if provider:
            task["provider"] = provider
        if model:
            task["model"] = model
        tasks.append(task)

    # Write batch file
    batch_data = {"jobs": min(count, 4), "tasks": tasks}
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8", dir=str(out_dir)
    ) as f:
        json.dump(batch_data, f, ensure_ascii=False, indent=2)
        batch_file = f.name

    args = ["--batchfile", batch_file, "--json"]

    result = run_image_gen(
        args,
        output_dir=out_dir,
        timeout=timeout,
    )

    image_files = result.get("image_files", [])
    return {
        "ok": result["ok"],
        "image_files": image_files,
        "image_count": len(image_files),
        "style": style,
        "layout": layout,
        "output_dir": str(out_dir),
        "error": result.get("error", "") or result.get("stderr", ""),
    }
