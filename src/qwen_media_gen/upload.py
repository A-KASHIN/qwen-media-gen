"""Media URL preparation for the video endpoint.

IMPORTANT — verified against the live Token Plan host on 2026-12-13:
the DashScope temporary-upload API is NOT served there. `GET
/api/v1/uploads?action=getPolicy&model=...` returns HTTP 404 for every model id
tried (happywan, happyhorse-1.1-i2v, qwen-image-3.0-pro, wan2.7-image,
qwen-vl-max), with and without X-DashScope-Async / X-DashScope-OssResourceResolve.
So an oss:// URL cannot be obtained on this subscription, and a plain http(s)
URL only works if the model side can fetch it — in practice it could not for the
public sample assets either ("Unable to inspect media[0]").

What does work: inline base64 data URLs, which the docs allow for images and
audio. This module therefore converts local paths into data URLs where legal and
fails with an actionable message where they are not.

If you later attach your own public file host, implement `publish()` below and
set QWEN_MEDIA_GEN_PUBLIC_BASE; nothing else needs to change.
"""

from __future__ import annotations

import base64
from pathlib import Path

IMAGE_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
             ".bmp": "image/bmp", ".webp": "image/webp"}
AUDIO_EXT = {".wav": "audio/wav", ".mp3": "audio/mpeg"}

# Per-model input caps worth honouring before we spend Credits.
MAX_INLINE_BYTES = {"image": 30 * 1024 * 1024, "audio": 15 * 1024 * 1024}


class UnsupportedMedia(RuntimeError):
    pass


def classify(mtype: str) -> str:
    if mtype in ("first_frame", "last_frame", "reference_image"):
        return "image"
    if mtype == "reference_audio":
        return "audio"
    if mtype in ("reference_video", "file", "link"):
        return "video"
    return "other"


def to_data_uri(local_path: str, kind: str) -> str:
    p = Path(str(local_path)).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"File not found: {p}")
    table = IMAGE_EXT if kind == "image" else AUDIO_EXT
    mime = table.get(p.suffix.lower())
    if not mime:
        allowed = ", ".join(sorted(table))
        raise UnsupportedMedia(f"{p.suffix} is not accepted as {kind}; use one of {allowed}.")
    size = p.stat().st_size
    cap = MAX_INLINE_BYTES[kind]
    if size > cap:
        raise UnsupportedMedia(
            f"{p.name} is {size / 1e6:.1f} MB; the {kind} inline limit is "
            f"{cap // 1048576} MB. Downscale first (ffmpeg_fit / extract_frame)."
        )
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def publish(local_path: str, model: str) -> str:
    """Hook for a self-hosted public file server. Not configured by default."""
    import os
    base = os.environ.get("QWEN_MEDIA_GEN_PUBLIC_BASE")
    if not base:
        raise UnsupportedMedia(
            "URL for `reference_video` — never base64 — and the DashScope temporary-upload API is not served "
            "by Token Plan: GET /api/v1/uploads?action=getPolicy&model=... returns 404 for every model id "
            "tried (happywan, happyhorse-1.1-i2v, qwen-image-3.0-pro, wan2.7-image, qwen-vl-max), with and "
            "without the X-DashScope-Async / X-DashScope-OssResourceResolve headers. Public sample URLs also "
            "failed server-side with InvalidParameter: Unable to inspect media[0]. To use your OWN footage "
            "with task_type=edit/extend you need a publicly reachable file URL: set QWEN_MEDIA_GEN_PUBLIC_BASE "
            "and implement upload.publish(), or pass an existing https:// URL in media[].url. "
            "For stills this is unnecessary: first_frame / last_frame / reference_image / "
            "reference_audio all work from a local path."
        )
    # Placeholder for a real implementation (scp/rclone/HTTP PUT then return URL).
    raise UnsupportedMedia(
        f"QWEN_MEDIA_GEN_PUBLIC_BASE={base} is set but publish() has no transport "
        "implemented yet. Add the upload call for your host here."
    )


def resolve_media(item, model: str, cache: dict, mtype: str | None = None) -> str:
    """Normalise one media entry into something the API can read.

    Remote strings pass through untouched. Local image/audio paths become inline
    base64 data URLs (verified working on Token Plan). Local video paths raise
    UnsupportedMedia with guidance, because this subscription offers neither a
    temporary-upload API nor base64 video.
    """
    value = str(item).strip()
    if value.startswith(("http://", "https://", "oss://", "data:")):
        return value

    src = str(Path(value).expanduser().resolve())
    kind = classify(mtype or "image")
    if kind in ("image", "audio"):
        cache_key = (src, kind)
        if cache_key not in cache:
            cache[cache_key] = to_data_uri(src, kind)
        return cache[cache_key]
    # video / file / link: needs a fetchable public URL
    return publish(src, model)
