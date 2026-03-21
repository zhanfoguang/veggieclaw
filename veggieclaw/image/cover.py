"""Cover image generation via baoyu-image-gen.

Builds a cover-image prompt from article content, then calls
baoyu-image-gen/scripts/main.ts to generate the image.
"""
from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

from .config import ensure_image_output_dir
from .runner import run_image_gen

# Prompt template for cover image generation
COVER_PROMPT_TEMPLATE = """\
Generate an elegant article cover image.

Content summary:
{summary}

Style requirements:
- Aspect ratio: {aspect}
- Color palette: {palette_desc}
- Rendering style: {rendering_desc}
- Language for any text: {lang}
- Composition: clean, modern, with 40-60% whitespace
- NO realistic human faces; use simplified silhouettes if needed
- Visual should evoke the topic without being literal
- Suitable as a WeChat article or Xiaohongshu cover image
"""


def _build_prompt(
    content: str,
    *,
    aspect: str,
    palette: str,
    rendering: str,
    lang: str,
) -> str:
    """Build a cover image generation prompt from article content."""
    # Truncate content for prompt
    summary = content[:500].strip()

    palette_desc = palette if palette else "auto (warm and natural tones suitable for food/lifestyle content)"
    rendering_desc = rendering if rendering else "flat-vector or painterly, clean and modern"

    return COVER_PROMPT_TEMPLATE.format(
        summary=summary,
        aspect=aspect,
        palette_desc=palette_desc,
        rendering_desc=rendering_desc,
        lang=lang,
    )


def generate_cover(
    content: str,
    *,
    output_path: str = "",
    aspect: str = "16:9",
    palette: str = "",
    rendering: str = "",
    lang: str = "zh",
    provider: str = "",
    model: str = "",
    timeout: int = 120,
) -> Dict[str, Any]:
    """Generate a cover image for an article.

    Args:
        content: Article content or summary text.
        output_path: Explicit output file path. If empty, auto-generated.
        aspect: Aspect ratio (e.g. "16:9", "1:1", "3:4").
        palette: Color palette (warm / earth / elegant / cool / etc.).
        rendering: Rendering style (flat-vector / painterly / hand-drawn / etc.).
        lang: Language code for any text in the image.
        provider: Image generation provider (google / openai / dashscope / etc.).
        model: Specific model ID.
        timeout: Generation timeout in seconds.

    Returns:
        Dict with ok, image_path, and metadata.
    """
    # Determine output
    if output_path:
        image_file = output_path
        out_dir = Path(output_path).parent
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = ensure_image_output_dir("covers")
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        image_file = str(out_dir / f"cover-{timestamp}.png")

    # Build the prompt
    prompt_text = _build_prompt(
        content,
        aspect=aspect,
        palette=palette,
        rendering=rendering,
        lang=lang,
    )

    # Write prompt to a temp file for --promptfiles
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".md", delete=False, encoding="utf-8"
    ) as f:
        f.write(prompt_text)
        prompt_file = f.name

    # Build main.ts arguments
    args = [
        "--promptfiles", prompt_file,
        "--image", image_file,
        "--ar", aspect,
        "--json",
    ]
    if provider:
        args.extend(["--provider", provider])
    if model:
        args.extend(["--model", model])

    result = run_image_gen(
        args,
        output_dir=out_dir,
        timeout=timeout,
    )

    # Clean up temp file
    Path(prompt_file).unlink(missing_ok=True)

    # Check if the specific output file was created
    image_path = image_file if Path(image_file).is_file() else ""
    if not image_path:
        # Fall back to any generated images
        image_files = result.get("image_files", [])
        image_path = image_files[0] if image_files else ""

    return {
        "ok": result["ok"] and bool(image_path),
        "image_path": image_path,
        "image_files": result.get("image_files", []),
        "prompt": prompt_text,
        "aspect": aspect,
        "palette": palette,
        "rendering": rendering,
        "output_dir": str(out_dir),
        "error": result.get("error", "") or result.get("stderr", ""),
    }
