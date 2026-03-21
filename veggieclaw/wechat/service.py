from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Optional

from ..config import (
    DEFAULT_WECHAT_SERVICE_HOST,
    DEFAULT_WECHAT_SERVICE_PORT,
    WECHAT_SERVICE_LOG,
    WECHAT_SERVICE_REPO,
    ensure_runtime_dirs,
)


def is_service_ready(base_url: str, timeout: int = 5) -> bool:
    try:
        with urllib.request.urlopen(base_url, timeout=timeout) as resp:
            return resp.status < 500
    except urllib.error.URLError:
        return False


def wait_until_ready(base_url: str, wait_seconds: int = 30) -> bool:
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if is_service_ready(base_url):
            return True
        time.sleep(1)
    return False


def start_service(
    host: str = DEFAULT_WECHAT_SERVICE_HOST,
    port: int = DEFAULT_WECHAT_SERVICE_PORT,
    repo_dir: Path = WECHAT_SERVICE_REPO,
    log_path: Path = WECHAT_SERVICE_LOG,
    wait_seconds: int = 30,
) -> Dict[str, object]:
    ensure_runtime_dirs()
    if not repo_dir.exists():
        raise FileNotFoundError(f"wechat service repo not found: {repo_dir}")

    env = os.environ.copy()
    env["HOST"] = host
    env["PORT"] = str(port)
    env["NODE_EXTRA_CA_CERTS"] = env.get("NODE_EXTRA_CA_CERTS", "/etc/ssl/cert.pem")
    env["NODE_USE_SYSTEM_CA"] = env.get("NODE_USE_SYSTEM_CA", "1")

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log_file:
        process = subprocess.Popen(
            ["npm", "run", "dev"],
            cwd=repo_dir,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    base_url = f"http://{host}:{port}"
    ready = wait_until_ready(base_url, wait_seconds=wait_seconds)
    return {
        "ok": ready,
        "pid": process.pid,
        "base_url": base_url,
        "log_file": str(log_path),
    }


def read_recent_log(log_path: Path = WECHAT_SERVICE_LOG, lines: int = 40) -> str:
    if not log_path.exists():
        return ""
    content = log_path.read_text(errors="replace").splitlines()
    return "\n".join(content[-lines:])
