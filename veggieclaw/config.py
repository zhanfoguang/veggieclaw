from __future__ import annotations

from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SQLITE_DIR = DATA_DIR / "sqlite"
RUNTIME_DIR = DATA_DIR / "runtime"
DEFAULT_DB_PATH = SQLITE_DIR / "veggieclaw.db"
DEFAULT_WECHAT_SERVICE_URL = "http://127.0.0.1:3000"
DEFAULT_WECHAT_SERVICE_HOST = "127.0.0.1"
DEFAULT_WECHAT_SERVICE_PORT = 3000
WECHAT_SERVICE_REPO = Path.home() / ".openclaw" / "services" / "wechat-article-exporter"
WECHAT_SERVICE_LOG = RUNTIME_DIR / "wechat-article-exporter.log"
IMAGE_OUTPUT_DIR = DATA_DIR / "images"


def ensure_runtime_dirs() -> None:
    SQLITE_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
