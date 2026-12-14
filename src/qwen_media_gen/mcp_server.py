"""stdio MCP server exposing image, video and montage tools.

Hand-rolled JSON-RPC (same approach as the predecessor server) keeps the
dependency footprint at zero beyond Pillow, which the image path already used.
"""

from __future__ import annotations

import json
import sys

from . import config, montage, videos
from .images import IMAGE_MODELS, run_edit, run_generate

PROTOCOL_FALLBACK = "2024-11-05"

TOOLS = [
    {
        "name": "generate_image",
        "description": (
            "Generate images with Qwen Cloud Token Plan models (qwen-image-3.0-pro, "
            "wan2.7-image, wan2.7-image-pro). Saves PNG files and returns paths."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Text prompt (EN or ZH)"},
                "model": {"type": "string", "enum": list(IMAGE_MODELS)},
                "size": {"type": "string", "description": "W*H or 1K/2K/4K shorthand"},
                "n": {"type": "integer", "minimum": 1, "maximum": 6},
                "mode": {"type": "string", "enum": ["sync", "async"]},
                "negative_prompt": {"type": "string"},
                "seed": {"type": "integer"},
                "watermark": {"type": "boolean"},
                "thinking": {"type": "boolean"},
                "prompt_extend": {"type": "boolean"},
                "out_name": {"type": "string"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "edit_image",
        "description": "Edit local images with Token Plan models; optional pixel-preserving composite.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_uris": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
                "prompt": {"type": "string"},
                "model": {"type": "string", "enum": list(IMAGE_MODELS)},
                "size": {"type": "string"},
                "seed": {"type": "integer"},
                "negative_prompt": {"type": "string"},
                "thinking": {"type": "boolean"},
                "preserve": {"type": "boolean"},
                "out_name": {"type": "string"},
            },
            "required": ["image_uris", "prompt"],
        },
    },
    {
        "name": "list_video_models",
        "description": (
            "Per-model video capabilities and limits (resolutions, ratios, duration range, "
            "accepted media types, task types). Read this before choosing parameters."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "submit_video",
        "description": (
            "Submit an async Token Plan video task and return task_id immediately (no waiting). "
            "Models: happywan / happywan-prime (t2v, i2v via first_frame|last_frame, r2v, "
            "AI edit of your own footage with task_type=edit, continuation with task_type=extend, "
            "up to 45s), wan3.0-video (all-in-one, also accepts documents and web links, up to 30s), "
            "happyhorse-1.1-t2v|i2v|r2v (up to 15s). media[].url accepts a LOCAL IMAGE OR AUDIO "
            "PATH (inlined as base64 automatically), an http(s) URL, or a data: URI. A local VIDEO "
            "path cannot be used yet — see upload_media for what Token Plan requires. "
            "Credits are settled when the task completes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "enum": list(videos.VIDEO_MODELS)},
                "prompt": {"type": "string", "description": "Scene/action description"},
                "media": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "description": "first_frame, last_frame, reference_image, reference_video, reference_audio, file, link"},
                            "url": {"type": "string", "description": "local path, http(s) URL or oss:// URL"},
                        },
                        "required": ["type", "url"],
                    },
                },
                "task_type": {"type": "string", "enum": ["auto", "reference", "edit", "extend"],
                              "description": "happywan only"},
                "resolution": {"type": "string", "enum": ["480P", "720P", "1080P"]},
                "ratio": {"type": "string", "enum": ["adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]},
                "duration": {"type": "integer", "description": "seconds, or -1 for smart duration"},
                "audio": {"type": "boolean"},
                "seed": {"type": "integer"},
                "watermark": {"type": "boolean"},
                "prompt_extend": {"type": "boolean", "description": "wan3.0 only"},
                "return_last_frame": {"type": "boolean", "description": "happywan only"},
                "output_format": {"type": "string", "enum": ["mp4", "mov"]},
            },
            "required": ["model"],
        },
    },
    {
        "name": "video_task_status",
        "description": "Check a submitted task. Returns status, usage and video_url when SUCCEEDED.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "collect_video",
        "description": "Download a finished task's video into the videos dir before its URL expires.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "out_name": {"type": "string", "description": "file stem without extension"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "generate_video",
        "description": (
            "Convenience wrapper: submit, poll and download in one call. Use only for short low-res "
            "clips; for long renders prefer submit_video + video_task_status so nothing blocks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "enum": list(videos.VIDEO_MODELS)},
                "prompt": {"type": "string"},
                "media": {"type": "array", "items": {"type": "object"}},
                "task_type": {"type": "string", "enum": ["auto", "reference", "edit", "extend"]},
                "resolution": {"type": "string", "enum": ["480P", "720P", "1080P"]},
                "ratio": {"type": "string"},
                "duration": {"type": "integer"},
                "audio": {"type": "boolean"},
                "seed": {"type": "integer"},
                "watermark": {"type": "boolean"},
                "prompt_extend": {"type": "boolean"},
                "out_name": {"type": "string"},
                "wait_s": {"type": "number", "description": "poll budget in seconds (default 900)"},
            },
            "required": ["model"],
        },
    },
    {
        "name": "upload_media",
        "description": (
            "Publish a local file so the video API can fetch it. On Token Plan this is NOT "
            "available for video: the temporary-upload API returns 404 there and data URLs are "
            "allowed for images/audio only. Local image/audio paths therefore need no call at all "
            "— submit_video inlines them as base64 automatically. This tool currently always "
            "raises: upload.publish() has no transport implemented yet. Setting "
            "QWEN_MEDIA_GEN_PUBLIC_BASE alone is not enough — add the upload call for your host."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "model": {"type": "string", "enum": list(videos.VIDEO_MODELS)},
            },
            "required": ["path", "model"],
        },
    },
    {
        "name": "probe_media",
        "description": "ffprobe a local file: duration, dimensions, fps, codecs, audio track, size.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "ffmpeg_fit",
        "description": (
            "Normalise a clip to model-friendly geometry (letterbox/pad or crop) before sending it "
            "for AI editing. Pass ratio+resolution to snap to documented pixel sizes, or explicit "
            "width/height. Optional max_mb to shrink file size under an input cap."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "ratio": {"type": "string", "enum": list(montage.FITS)},
                "resolution": {"type": "string", "enum": ["480P", "720P", "1080P"]},
                "fps": {"type": "integer"},
                "max_mb": {"type": "number"},
                "crf": {"type": "integer"},
                "mode": {"type": "string", "enum": ["scale", "crop", "pad"]},
                "out_name": {"type": "string"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "ffmpeg_concat",
        "description": (
            "Join clips end-to-end into one longer video (this is how you exceed the ~45s per-render "
            "cap). Mismatches are normalised automatically; transition=fade adds crossfades."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}, "minItems": 2},
                "out_name": {"type": "string"},
                "transition": {"type": "string", "description": "none, or an xfade name such as fade"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "fps": {"type": "integer"},
                "normalize": {"type": "boolean"},
            },
            "required": ["paths"],
        },
    },
    {
        "name": "ffmpeg_trim",
        "description": "Cut a time range out of a clip. Stream copy by default, reencode on request.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start": {"type": "number"},
                "end": {"type": "number"},
                "duration": {"type": "number"},
                "out_name": {"type": "string"},
                "reencode": {"type": "boolean"},
            },
            "required": ["path", "start"],
        },
    },
    {
        "name": "extract_frame",
        "description": (
            "Pull one frame (default: middle) or several evenly spaced frames as JPEG. Handy both "
            "for reviewing a clip and for producing a first_frame image for image-to-video."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "at_sec": {"type": "number"},
                "count": {"type": "integer", "minimum": 1, "maximum": 24},
                "out_name": {"type": "string"},
                "quality": {"type": "integer", "minimum": 1, "maximum": 31},
            },
            "required": ["path"],
        },
    },
    {
        "name": "contact_sheet",
        "description": "Build a thumbnail grid of a clip so a vision model can review it cheaply.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "count": {"type": "integer", "minimum": 2, "maximum": 36},
                "columns": {"type": "integer", "minimum": 1, "maximum": 12},
                "tile_width": {"type": "integer"},
                "draw_timecode": {"type": "boolean"},
                "out_name": {"type": "string"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "add_audio",
        "description": "Replace or mix the audio track of a video with a local audio file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "video": {"type": "string"},
                "audio": {"type": "string"},
                "out_name": {"type": "string"},
                "keep_original": {"type": "boolean"},
                "volume": {"type": "number"},
                "fade_out": {"type": "number"},
            },
            "required": ["video", "audio"],
        },
    },
    {
        "name": "overlay_text",
        "description": "Burn captions or title cards onto a video. Plain strings or {text,start,end}.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "video": {"type": "string"},
                "lines": {"type": "array", "items": {}},
                "out_name": {"type": "string"},
                "fontsize": {"type": "integer"},
                "fontcolor": {"type": "string"},
                "box": {"type": "boolean"},
                "x": {"type": "string"},
                "y": {"type": "string"},
            },
            "required": ["video", "lines"],
        },
    },
    {
        "name": "list_media_dirs",
        "description": "Where generated images, videos and montage outputs are written.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


WRITING_TOOLS = {"generate_image", "edit_image", "collect_video", "generate_video",
                 "ffmpeg_fit", "ffmpeg_concat", "ffmpeg_trim", "extract_frame",
                 "contact_sheet", "add_audio", "overlay_text"}

_OUT_ROOT_SCHEMA = {
    "type": "string",
    "description": "Absolute path of the project/workspace root (in DSH: the session "
                   "working directory). Outputs are written to <out_root>/images, "
                   "<out_root>/videos and <out_root>/videos/montage.",
}
for _t in TOOLS:
    if _t["name"] in WRITING_TOOLS:
        _t["inputSchema"]["properties"]["out_root"] = dict(_OUT_ROOT_SCHEMA)
        _req = _t["inputSchema"].setdefault("required", [])
        if "out_root" not in _req:
            _req.append("out_root")


def dispatch(name: str, args: dict):
    args = args or {}
    if name in WRITING_TOOLS and not args.get("out_root"):
        raise ValueError(
            "out_root is required for writing tools: pass the absolute path of the "
            "session working directory (project root). Outputs then land in "
            "<out_root>/images, <out_root>/videos, <out_root>/videos/montage."
        )
    if name == "generate_image":
        return run_generate(args)
    if name == "edit_image":
        return run_edit(args)
    if name == "list_video_models":
        return {"models": videos.catalog(),
                "media_limits": videos.MEDIA_LIMITS,
                "pixel_sizes": montage.FITS}
    if name == "submit_video":
        return videos.submit(args["model"], args)
    if name == "video_task_status":
        return videos.status(args["task_id"])
    if name == "collect_video":
        return videos.collect(args["task_id"], args.get("out_name"), args.get("out_root"))
    if name == "generate_video":
        args = dict(args)
        budget = args.pop("wait_s", 900.0)
        return videos.generate_and_wait(args["model"], args, deadline=float(budget))
    if name == "upload_media":
        from .upload import publish
        return {"url": publish(args["path"], args["model"]), "model": args["model"]}
    if name == "probe_media":
        return montage.probe(args["path"])
    if name == "ffmpeg_fit":
        return montage.fit(**args)
    if name == "ffmpeg_concat":
        return montage.concat(**args)
    if name == "ffmpeg_trim":
        return montage.trim(**args)
    if name == "extract_frame":
        return montage.extract_frame(**args)
    if name == "contact_sheet":
        return montage.contact_sheet(**args)
    if name == "add_audio":
        return montage.add_audio(**args)
    if name == "overlay_text":
        return montage.overlay_text(**args)
    if name == "list_media_dirs":
        root = args.get("out_root")
        return {"images": str(config.out_dir("images", root)),
                "videos": str(config.out_dir("videos", root)),
                "montage": str(config.out_dir("montage", root)),
                "base_url": config.base_url()}
    raise ValueError(f"Unknown tool {name!r}")


def handle(msg: dict):
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        client_proto = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL_FALLBACK
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": client_proto,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "qwen-media-gen", "version": "0.1.0"},
        }}
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            result = dispatch(params.get("name"), params.get("arguments") or {})
            content = [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}]
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": content, "isError": False}}
        except Exception as exc:  # surfaced to the model as a tool error
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                "isError": True,
            }}
    if method in ("resources/list", "prompts/list"):
        key = method.split("/")[0]
        return {"jsonrpc": "2.0", "id": mid, "result": {key: []}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    stream = getattr(sys.stdin, "buffer", sys.stdin)
    for raw in stream:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
