"""Video generation and AI editing on top of the Token Plan video endpoint.

All four models share one interface: POST .../video-generation/video-synthesis
with X-DashScope-OssResourceResolve, then GET /api/v1/tasks/{id}. They differ
in which parameters they accept, encoded in VIDEO_MODELS below.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from . import config
from .http import ApiError, call, download, poll_task
from .upload import resolve_media

VIDEO_MODELS = {
    "happywan": {
        "family": "happywan",
        "tasks": ("auto", "reference", "edit", "extend"),
        "resolutions": ("480P", "720P", "1080P"),
        "ratios": ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"),
        "duration": (-1, 2, 45),
        "audio": True,
        "return_last_frame": True,
        "output_format": ("mp4", "mov"),
        "watermark_default": False,
        "media_types": ("first_frame", "last_frame", "reference_image", "reference_video", "reference_audio"),
        "max_reference_videos": 10,
        "max_reference_images": 50,
        "max_reference_audios": 10,
        "reference_video_total_s": 45,
        "prompt_max": 25000,
    },
    "happywan-prime": {"_alias_of": "happywan"},
    "happywan-prime-us": {"_alias_of": "happywan"},
    "wan3.0-video": {
        "family": "wan3",
        "resolutions": ("480P", "720P", "1080P"),
        "ratios": ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"),
        "duration": (5, 2, 30),
        "audio": True,
        "seed": True,
        "prompt_extend": True,
        "watermark_default": False,
        "media_types": ("first_frame", "last_frame", "reference_image", "reference_video",
                        "reference_audio", "file", "link"),
        "prompt_max": 20000,
    },
    "wan3.0-video-prime": {"_alias_of": "wan3.0-video"},
    "happyhorse-1.1-t2v": {
        "family": "happyhorse",
        "resolutions": ("480P", "720P", "1080P"),
        "ratios": ("16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "5:4", "9:21", "21:9"),
        "duration": (5, 3, 15),
        "watermark_default": True,
        "media_types": (),
    },
    "happyhorse-1.1-i2v": {
        "family": "happyhorse",
        "resolutions": ("480P", "720P", "1080P"),
        "ratios": ("16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "5:4", "9:21", "21:9"),
        "duration": (5, 3, 15),
        "watermark_default": True,
        "media_types": ("first_frame",),
    },
    "happyhorse-1.1-r2v": {
        "family": "happyhorse",
        "resolutions": ("480P", "720P", "1080P"),
        "ratios": ("16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "5:4", "9:21", "21:9"),
        "duration": (5, 3, 15),
        "watermark_default": True,
        "media_types": ("reference_image",),
    },
}

# Per-type input limits worth enforcing locally before spending Credits.
MEDIA_LIMITS = {
    "image": {"ext": (".jpg", ".jpeg", ".png", ".bmp", ".webp"), "mb": 30, "side": (240, 8000)},
    "video": {"ext": (".mp4", ".mov"), "mb": 200, "side": (240, 4096), "fps": (24, 60), "seconds": (2, 45)},
    "audio": {"ext": (".wav", ".mp3"), "mb": 15, "seconds": (1, 15)},
    "file": {"ext": (".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".pdf", ".txt",
                     ".key", ".pages", ".numbers", ".md"), "mb": 100},
}

_TYPE_OF = {
    "first_frame": "image", "last_frame": "image", "reference_image": "image",
    "reference_video": "video", "reference_audio": "audio", "file": "file",
}


def spec(model: str) -> dict:
    if model not in VIDEO_MODELS:
        raise ValueError(f"Unknown video model {model!r}; choose from {sorted(VIDEO_MODELS)}")
    entry = VIDEO_MODELS[model]
    if "_alias_of" in entry:
        merged = dict(VIDEO_MODELS[entry["_alias_of"]])
        merged["alias_of"] = entry["_alias_of"]
        return merged
    return entry


def catalog() -> dict:
    """Every callable model id with its real limits (aliases resolved)."""
    return {name: spec(name) for name in VIDEO_MODELS}


def _validate_media(model: str, s: dict, media: list, task_type: str | None) -> list:
    allowed = set(s.get("media_types") or ())
    out = []
    counts = {"reference_video": 0, "reference_image": 0, "reference_audio": 0}
    for item in media:
        if isinstance(item, str):
            raise ValueError(
                f"media entries must be objects {{type, url}}; got a bare string {item!r}"
            )
        mtype = item.get("type")
        url = item.get("url")
        if not mtype or not url:
            raise ValueError(f"media entry needs both type and url: {item!r}")
        if mtype not in allowed:
            raise ValueError(
                f"{model} does not accept media type {mtype!r}; allowed: {sorted(allowed)}"
            )
        if mtype in counts:
            counts[mtype] += 1
        out.append({"type": mtype, "url": resolve_media(url, model, _MEDIA_CACHE, mtype)})

    frame = [i.get("type") for i in media if i.get("type") in ("first_frame", "last_frame")]
    ref = [i["type"] for i in media if str(i.get("type", "")).startswith("reference_")]
    if frame and ref:
        raise ValueError(
            "first_frame/last_frame cannot be combined with reference_* in one request "
            "(docs: Media combinations)."
        )

    max_videos = s.get("max_reference_videos")
    if max_videos and counts["reference_video"] > max_videos:
        raise ValueError(f"{model} accepts at most {max_videos} reference_video items.")
    max_images = s.get("max_reference_images")
    if max_images and counts["reference_image"] > max_images:
        raise ValueError(f"{model} accepts at most {max_images} reference_image items.")
    max_audios = s.get("max_reference_audios")
    if max_audios and counts["reference_audio"] > max_audios:
        raise ValueError(f"{model} accepts at most {max_audios} reference_audio items.")

    if task_type == "edit" and not counts["reference_video"]:
        raise ValueError("reference_task_type=edit requires at least one reference_video.")
    if task_type == "extend" and counts["reference_video"] == 0:
        raise ValueError("reference_task_type=extend requires reference_video media.")
    if task_type == "extend":
        others = [k for k, v in counts.items() if v and k != "reference_video"]
        if others:
            raise ValueError(f"extend accepts only reference_video media, got extra: {others}")
    return out


_MEDIA_CACHE: dict = {}


def build_request(model: str, args: dict) -> dict:
    s = spec(model)
    prompt = args.get("prompt")
    media = args.get("media") or []
    if isinstance(media, dict):
        media = [media]
    if not prompt and not media:
        raise ValueError("Provide prompt, media, or both.")

    input_obj: dict = {}
    if prompt:
        limit = s.get("prompt_max", 20000)
        if len(prompt) > limit:
            raise ValueError(f"{model}: prompt is {len(prompt)} chars, limit {limit}.")
        input_obj["prompt"] = prompt
    if media:
        input_obj["media"] = _validate_media(model, s, media, args.get("task_type"))

    task_type = args.get("task_type")
    if task_type in ("edit", "extend") and not any(
            i["type"] == "reference_video" for i in input_obj.get("media", [])):
        raise ValueError(
            f"reference_task_type={task_type} requires at least one reference_video; "
            "pass media=[{{'type':'reference_video','url':...}}]."
        )

    params: dict = {}
    resolution = args.get("resolution")
    if resolution:
        if resolution not in s["resolutions"]:
            raise ValueError(f"{model}: resolution must be one of {list(s['resolutions'])}")
        params["resolution"] = resolution
    ratio = args.get("ratio")
    if ratio:
        if ratio not in s["ratios"]:
            raise ValueError(f"{model}: ratio must be one of {list(s['ratios'])}")
        params["ratio"] = ratio

    default_dur, lo, hi = s["duration"]
    duration = args.get("duration", default_dur)
    if duration is not None:
        if duration != -1 and not (lo <= duration <= hi):
            raise ValueError(f"{model}: duration must be -1 (smart) or {lo}..{hi} seconds")
        params["duration"] = duration

    if args.get("task_type"):
        if s["family"] != "happywan":
            raise ValueError(f"{model} has no reference_task_type; it is a happywan-only parameter")
        params["reference_task_type"] = args["task_type"]
        if args["task_type"] in ("edit", "extend") and ratio not in (None, "adaptive"):
            raise ValueError(
                f"{model}: task_type={args['task_type']} requires ratio=adaptive "
                "(docs: editing and extension must use adaptive)."
            )
    if s["family"] == "happywan" and "reference_task_type" not in params:
        params["reference_task_type"] = "auto"
    if s["family"] == "happywan" and args.get("task_type") == "edit":
        # docs: editing must use duration=-1; force it rather than failing the call
        params["duration"] = -1

    if s.get("audio") and args.get("audio") is not None:
        params["audio"] = bool(args["audio"])
    if s.get("seed") and args.get("seed") is not None:
        seed = int(args["seed"])
        if seed != -1 and not (0 <= seed <= 2147483647):
            raise ValueError("seed must be -1 or 0..2147483647")
        params["seed"] = seed
    if s.get("prompt_extend") and args.get("prompt_extend") is not None:
        params["prompt_extend"] = bool(args["prompt_extend"])
    if s["family"] == "wan3" and any(i["type"] in ("file", "link") for i in input_obj.get("media", [])):
        # docs: with document/webpage input prompt_extend must stay enabled
        params["prompt_extend"] = True
    if s.get("return_last_frame") and args.get("return_last_frame"):
        params["return_last_frame"] = True
    if args.get("output_format"):
        if args["output_format"] not in s.get("output_format", ()):
            raise ValueError(f"{model}: output_format must be one of {list(s.get('output_format', ()))}")
        params["output_format"] = args["output_format"]
    params["watermark"] = bool(args.get("watermark", s["watermark_default"]))

    return {"model": model, "input": input_obj, "parameters": params}


def submit(model: str, args: dict) -> dict:
    body = build_request(model, args)
    res = call("POST", config.VIDEO_SYNTHESIS_PATH, body,
               headers={"X-DashScope-Async": "enable"}, timeout=120)
    output = res.get("output") or {}
    task_id = output.get("task_id")
    if not task_id:
        raise ApiError(f"No task_id in response: {json.dumps(res)[:600]}")
    return {
        "task_id": task_id,
        "task_status": output.get("task_status", "PENDING"),
        "model": model,
        "request_id": res.get("request_id", ""),
        "request": body,
        "note": "Credits settle when the task completes. Poll video_task_status; do not resubmit.",
    }


def status(task_id: str) -> dict:
    res = call("GET", config.TASKS_PATH + task_id, timeout=60)
    output = res.get("output") or {}
    out = {
        "task_id": task_id,
        "task_status": output.get("task_status"),
        "usage": res.get("usage", {}),
        "request_id": res.get("request_id", ""),
    }
    if output.get("video_url"):
        out["video_url"] = output["video_url"]
        out["url_warning"] = "Expires soon — download with collect_video."
    for key in ("orig_output", "results", "last_frame_url"):
        if output.get(key):
            out[key] = output[key]
    if out["task_status"] == "FAILED":
        out["error_code"] = output.get("code")
        out["error_message"] = output.get("message")
    return out


def save_video(url: str, dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    nbytes = download(url, dest)
    return {"file": str(dest), "bytes": nbytes}


def collect(task_id: str, out_name: str | None = None, out_root=None) -> dict:
    st = status(task_id)
    if st.get("task_status") != "SUCCEEDED":
        raise ValueError(
            f"Task {task_id} is {st.get('task_status')}; nothing to download yet."
        )
    if not st.get("video_url"):
        raise ApiError(f"Task succeeded but returned no video_url: {json.dumps(st)[:600]}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = out_name or f"video_{task_id[:8]}_{stamp}"
    dest = config.out_dir("videos", out_root) / f"{name}.mp4"
    result = save_video(st["video_url"], dest)
    result.update({"task_id": task_id, "usage": st.get("usage", {})})
    return result


def generate_and_wait(model: str, args: dict, *, interval: float = 10.0,
                      deadline: float = 900.0) -> dict:
    submitted = submit(model, args)
    started = time.time()
    final = poll_task(submitted["task_id"], interval=interval, deadline=deadline)
    output = final.get("output") or {}
    url = output.get("video_url")
    if not url:
        raise ApiError(f"Succeeded without video_url: {json.dumps(final)[:600]}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = args.get("out_name") or f"{model}_{stamp}"
    saved = save_video(url, config.out_dir("videos", args.get("out_root")) / f"{name}.mp4")
    saved.update({
        "task_id": submitted["task_id"],
        "model": model,
        "usage": final.get("usage", {}),
        "elapsed_s": round(time.time() - started, 1),
        "request": submitted["request"],
    })
    return saved
