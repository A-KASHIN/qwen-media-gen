#!/usr/bin/env python3
"""Entry point for the qwen-media-gen MCP server (and a small CLI).

MCP (what DSH launches):
    python media_gen.py --mcp

CLI examples:
    python media_gen.py --list-tools
    python media_gen.py --prompt "a white cat on a balcony" --model happyhorse-1.1-t2v \
        --resolution 480P --duration 3
    python media_gen.py --model happywan --task-type edit --video clip.mp4 \
        --prompt "Remove the camera shake and warm up the grade"
    python media_gen.py --check
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from qwen_media_gen import config, videos  # noqa: E402
from qwen_media_gen.images import MODELS as IMAGE_MODELS  # noqa: E402
from qwen_media_gen.mcp_server import TOOLS, dispatch, main as mcp_main  # noqa: E402


def check() -> int:
    report: dict = {"base_url": config.base_url(), "dirs": {}, "ffmpeg": {}, "key": {}}
    for kind in ("images", "videos", "montage"):
        path = config.out_dir(kind)
        report["dirs"][kind] = str(path)
    from shutil import which
    for tool in ("ffmpeg", "ffprobe"):
        report["ffmpeg"][tool] = which(tool) or "NOT FOUND"
    try:
        key = config.api_key()
        report["key"] = {"found": True, "prefix": key[:6], "length": len(key)}
    except Exception as exc:
        report["key"] = {"found": False, "error": str(exc)}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["key"]["found"] else 1


def main_cli() -> int:
    ap = argparse.ArgumentParser(description="Qwen Token Plan media generation")
    ap.add_argument("--mcp", action="store_true", help="run as an stdio MCP server")
    ap.add_argument("--check", action="store_true", help="verify key, dirs and ffmpeg")
    ap.add_argument("--list-tools", action="store_true")
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--prompt")
    ap.add_argument("--model", default="happyhorse-1.1-t2v")
    ap.add_argument("--image", action="append", default=[], help="first_frame image path/URL")
    ap.add_argument("--video", action="append", default=[], help="reference_video path/URL")
    ap.add_argument("--audio", action="append", default=[], help="reference_audio path/URL")
    ap.add_argument("--task-type", choices=["auto", "reference", "edit", "extend"])
    ap.add_argument("--resolution", default="480P")
    ap.add_argument("--ratio", default="adaptive")
    ap.add_argument("--duration", type=int, default=5)
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--watermark", action="store_true")
    ap.add_argument("--out-name")
    ap.add_argument("--out-root", help="project root for outputs (default: shell cwd)")
    ap.add_argument("--wait", type=float, default=900.0, help="poll budget in seconds")
    ap.add_argument("--no-wait", action="store_true", help="only submit, print task_id")
    ap.add_argument("--status", help="query an existing task_id")
    args = ap.parse_args()

    if args.mcp:
        return mcp_main()
    if args.check:
        return check()
    if args.list_tools:
        for tool in TOOLS:
            print(f"{tool['name']}: {tool['description'].split('.')[0]}.")
        return 0
    if args.list_models:
        print(json.dumps({"images": sorted(IMAGE_MODELS),
                          "videos": sorted(videos.VIDEO_MODELS)}, indent=2))
        return 0
    if args.status:
        print(json.dumps(dispatch("video_task_status", {"task_id": args.status}),
                         indent=2, ensure_ascii=False))
        return 0
    if not args.prompt and not (args.image or args.video or args.audio):
        ap.error("--prompt or at least one --image/--video/--audio is required")

    media = ([{"type": "first_frame", "url": p} for p in args.image]
             + [{"type": "reference_video", "url": p} for p in args.video]
             + [{"type": "reference_audio", "url": p} for p in args.audio])
    call_args = {"model": args.model, "prompt": args.prompt, "media": media,
                 "resolution": args.resolution, "ratio": args.ratio,
                 "duration": args.duration, "watermark": args.watermark,
                 "out_name": args.out_name, "audio": not args.no_audio,
                 "task_type": args.task_type}
    call_args = {k: v for k, v in call_args.items() if v is not None}
    call_args["out_root"] = args.out_root or os.getcwd()
    tool = "submit_video" if args.no_wait else "generate_video"
    if tool == "generate_video":
        call_args["wait_s"] = args.wait
    print(json.dumps(dispatch(tool, call_args), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main_cli())
