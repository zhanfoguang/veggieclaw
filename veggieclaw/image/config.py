"""Configuration for baoyu-skills image generation."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Dict


# baoyu-skills local installation path
BAOYU_SKILLS_DIR = Path(
    os.environ.get("BAOYU_SKILLS_DIR", "")
    or str(Path.home() / ".openclaw" / "services" / "baoyu-skills")
)

# Default image output root
IMAGE_OUTPUT_DIR = Path(
    os.environ.get("IMAGE_OUTPUT_DIR", "")
    or str(Path(__file__).resolve().parent.parent.parent / "data" / "images")
)

# The actual executable skill with scripts/main.ts
IMAGE_GEN_SKILL = "baoyu-image-gen"

# Supported image API key environment variable names
IMAGE_API_KEY_VARS = [
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "DASHSCOPE_API_KEY",
    "REPLICATE_API_TOKEN",
    "JIMENG_ACCESS_KEY_ID",
    "JIMENG_SECRET_ACCESS_KEY",
    "ARK_API_KEY",
]


def detect_api_keys() -> Dict[str, str]:
    """Return a dict of available image generation API keys."""
    found: Dict[str, str] = {}
    for var in IMAGE_API_KEY_VARS:
        val = os.environ.get(var, "")
        if val:
            found[var] = val
    return found


def detect_runner() -> str:
    """Detect whether bun or npx is available. Returns the command name."""
    if shutil.which("bun"):
        return "bun"
    if shutil.which("npx"):
        return "npx"
    raise RuntimeError(
        "Neither 'bun' nor 'npx' found on PATH. "
        "Install Node.js (for npx) or bun to use image generation."
    )


def check_baoyu_skills_installed() -> bool:
    """Check if baoyu-skills is installed at BAOYU_SKILLS_DIR."""
    return (BAOYU_SKILLS_DIR / "package.json").is_file()


def get_image_gen_script() -> Path:
    """Get the path to baoyu-image-gen/scripts/main.ts."""
    script = BAOYU_SKILLS_DIR / "skills" / IMAGE_GEN_SKILL / "scripts" / "main.ts"
    if script.is_file():
        return script
    raise FileNotFoundError(
        f"baoyu-image-gen script not found at {script}. "
        f"Run: git clone https://github.com/JimLiu/baoyu-skills.git {BAOYU_SKILLS_DIR} && cd {BAOYU_SKILLS_DIR} && npm install"
    )


def ensure_image_output_dir(subdir: str = "") -> Path:
    """Create and return the image output directory."""
    out = IMAGE_OUTPUT_DIR / subdir if subdir else IMAGE_OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    return out
