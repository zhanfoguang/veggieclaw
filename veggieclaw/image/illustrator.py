"""Article illustration generation via baoyu-image-gen.

Analyzes article structure, identifies illustration points,
and generates images for each section.
"""
from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .config import ensure_image_output_dir
from .runner import run_image_gen

DENSITY_MAP = {
    "sparse": 2,
    "balanced": 3,
    "dense": 5,
}

ILLUSTRATION_PROMPT_TEMPLATE = """\
Generate an article illustration image.

Section context:
{section_text}

Style requirements:
- Style: {style_desc}
- Purpose: inline article illustration, not a cover
- Aspect ratio: 16:9 (widescreen, suitable for article body)
- Clean, minimal, complementing the text content
- NO text overlay on the image
- Suitable for a vegetarian food / healthy lifestyle article
"""


def _extract_sections(article_text: str) -> List[Tuple[str, str]]:
    """Extract sections from markdown article. Returns list of (heading, body)."""
    sections: List[Tuple[str, str]] = []
    current_heading = "Introduction"
    current_body: List[str] = []

    for line in article_text.splitlines():
        if re.match(r"^#{1,3}\s+", line):
            if current_body:
                sections.append((current_heading, "\n".join(current_body).strip()))
            current_heading = re.sub(r"^#{1,3}\s+", "", line).strip()
            current_body = []
        else:
            current_body.append(line)

    if current_body:
        sections.append((current_heading, "\n".join(current_body).strip()))

    return sections


def _select_illustration_points(
    sections: List[Tuple[str, str]], count: int
) -> List[Tuple[str, str]]:
    """Select which sections get illustrations based on density."""
    if len(sections) <= count:
        return sections
    # Evenly space illustrations across sections
    step = max(1, len(sections) / count)
    selected = []
    for i in range(count):
        idx = min(int(i * step), len(sections) - 1)
        selected.append(sections[idx])
    return selected


def generate_article_illustrations(
    article_path: str,
    *,
    output_dir: str = "",
    style: str = "",
    density: str = "balanced",
    provider: str = "",
    model: str = "",
    timeout: int = 300,
) -> Dict[str, Any]:
    """Generate illustrations for an article markdown file.

    Args:
        article_path: Path to the article markdown file.
        output_dir: Directory for output images. Auto-generated if empty.
        style: Visual style (warm / minimal / watercolor / etc.).
        density: Illustration density (sparse / balanced / dense).
        provider: Image generation provider.
        model: Specific model ID.
        timeout: Generation timeout in seconds.

    Returns:
        Dict with ok, image_files list, and metadata.
    """
    article = Path(article_path)
    if not article.is_file():
        return {
            "ok": False,
            "error": f"Article file not found: {article_path}",
            "image_files": [],
        }

    article_text = article.read_text(encoding="utf-8")
    sections = _extract_sections(article_text)
    if not sections:
        return {
            "ok": False,
            "error": "No content sections found in article",
            "image_files": [],
        }

    count = DENSITY_MAP.get(density, 3)
    illustration_points = _select_illustration_points(sections, count)
    style_desc = style if style else "warm, natural, complementing vegetarian food content"

    if output_dir:
        out_dir = Path(output_dir)
    else:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = ensure_image_output_dir(f"illustrations/{timestamp}")

    # Build batch file
    tasks = []
    for i, (heading, body) in enumerate(illustration_points):
        section_text = f"## {heading}\n{body[:300]}"
        prompt_text = ILLUSTRATION_PROMPT_TEMPLATE.format(
            section_text=section_text,
            style_desc=style_desc,
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        prompt_file = out_dir / f"prompt-illust-{i+1:02d}.md"
        prompt_file.write_text(prompt_text, encoding="utf-8")

        task: Dict[str, Any] = {
            "id": f"illust-{i+1:02d}",
            "promptFiles": [str(prompt_file)],
            "image": str(out_dir / f"illust-{i+1:02d}.png"),
            "ar": "16:9",
        }
        if provider:
            task["provider"] = provider
        if model:
            task["model"] = model
        tasks.append(task)

    batch_data = {"jobs": min(len(tasks), 4), "tasks": tasks}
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
        "density": density,
        "output_dir": str(out_dir),
        "error": result.get("error", "") or result.get("stderr", ""),
    }
