"""Endpoints, API key lookup and output directories.

Token Plan has its own host and `sk-sp-` keys; pay-as-you-go keys do not work
against it. Every knob can be overridden through environment variables so the
server can be repointed without touching code.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_BASE = "https://token-plan.maas.qwencloudapi.com"

VIDEO_SYNTHESIS_PATH = "/api/v1/services/aigc/video-generation/video-synthesis"
IMAGE_SYNC_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
IMAGE_ASYNC_PATH = "/api/v1/services/aigc/image-generation/generation"
TASKS_PATH = "/api/v1/tasks/"
UPLOADS_PATH = "/api/v1/uploads"

KEY_ENV_VARS = (
    "QWEN_MEDIA_GEN_API_KEY",
    "BAILIAN_TOKEN_PLAN_API_KEY",
    "TOKEN_PLAN_API_KEY",
)


def base_url() -> str:
    return os.environ.get("QWEN_MEDIA_GEN_BASE", DEFAULT_BASE).rstrip("/")


def project_root() -> Path:
    """Server home: QWEN_MEDIA_GEN_HOME or the installed package root."""
    override = os.environ.get("QWEN_MEDIA_GEN_HOME")
    if override:
        return Path(override).resolve()
    # src/qwen_media_gen/config.py -> package -> src -> project root
    return Path(__file__).resolve().parents[2]


def out_dir(kind: str = "videos", root=None) -> Path:
    """Project-local output directory. kind: images | videos | montage.

    montage lives under videos/ (agreed layout). Resolution order:
    per-kind env override > explicit project root > QWEN_MEDIA_GEN_HOME >
    installed package root.
    """
    override = os.environ.get("QWEN_MEDIA_GEN_" + kind.upper() + "_DIR")
    if override:
        return Path(override).resolve()
    base = Path(str(root)).expanduser().resolve() if root else project_root()
    sub = {"images": "images", "videos": "videos", "montage": "videos/montage"}[kind]
    return base / sub


def _key_from_json(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    env = data.get("env") or {}
    for var in KEY_ENV_VARS:
        value = env.get(var)
        if value:
            return str(value).strip()
    return None


def _key_from_dotenv(path: Path) -> str | None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip().strip("\"'\"")
        if name in KEY_ENV_VARS and value:
            return value
    return None


def api_key() -> str:
    """Resolve the Token Plan key: environment first, then known settings files."""
    for var in KEY_ENV_VARS:
        value = os.environ.get(var)
        if value:
            return value.strip()

    candidates = [Path.home() / ".qwen" / "settings.json"]
    dsh_home = os.environ.get("DSH_HOME")
    if dsh_home:
        candidates.append(Path(dsh_home) / ".env")

    for path in candidates:
        if not path.exists():
            continue
        found = _key_from_dotenv(path) if path.name == ".env" else _key_from_json(path)
        if found:
            return found

    raise RuntimeError(
        "Token Plan API key not found. Set one of "
        + ", ".join(KEY_ENV_VARS)
        + " or put it in the env block of ~/.qwen/settings.json."
    )
