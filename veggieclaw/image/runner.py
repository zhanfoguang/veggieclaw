"""Generic subprocess runner for baoyu-image-gen script."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import BAOYU_SKILLS_DIR, detect_api_keys, detect_runner, get_image_gen_script


def run_image_gen(
    args: List[str],
    *,
    output_dir: Path,
    timeout: int = 120,
    extra_env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Run baoyu-image-gen/scripts/main.ts and return result metadata.

    Args:
        args: CLI arguments for main.ts (e.g. --prompt, --image, --ar).
        output_dir: Directory where generated images should be written.
        timeout: Subprocess timeout in seconds.
        extra_env: Additional environment variables to set.

    Returns:
        Dict with keys: ok, output_dir, stdout, stderr, returncode,
        and image_files (list of generated image paths found in output_dir).
    """
    script_path = get_image_gen_script()
    runner = detect_runner()
    output_dir.mkdir(parents=True, exist_ok=True)

    # Build command per baoyu-skills docs:
    # bun → "bun scripts/main.ts ..."
    # npx → "npx -y bun scripts/main.ts ..."
    if runner == "bun":
        cmd = ["bun", str(script_path)] + args
    else:
        cmd = ["npx", "-y", "bun", str(script_path)] + args

    # Build environment
    env = os.environ.copy()
    api_keys = detect_api_keys()
    env.update(api_keys)
    if extra_env:
        env.update(extra_env)

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(BAOYU_SKILLS_DIR),
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"Timed out after {timeout}s",
            "output_dir": str(output_dir),
            "image_files": [],
        }
    except FileNotFoundError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "output_dir": str(output_dir),
            "image_files": [],
        }

    # Collect generated image files
    image_extensions = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
    image_files = sorted(
        str(f) for f in output_dir.iterdir()
        if f.is_file() and f.suffix.lower() in image_extensions
    )

    result: Dict[str, Any] = {
        "ok": proc.returncode == 0,
        "output_dir": str(output_dir),
        "image_files": image_files,
        "returncode": proc.returncode,
    }

    if proc.stdout.strip():
        result["stdout"] = proc.stdout.strip()
    if proc.stderr.strip():
        result["stderr"] = proc.stderr.strip()

    # Try to parse JSON output from stdout (when --json is used)
    if proc.stdout.strip():
        try:
            parsed = json.loads(proc.stdout.strip())
            if isinstance(parsed, dict):
                result["parsed_output"] = parsed
                if "images" in parsed:
                    result["image_files"] = parsed["images"]
                elif "image" in parsed:
                    result["image_files"] = [parsed["image"]]
        except json.JSONDecodeError:
            pass

    return result
