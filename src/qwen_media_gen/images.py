"""Image generation and editing (carried over from the qwen-image-gen server).

Behaviour is unchanged: same models, same endpoints, same validation. Only the
HTTP helpers moved to http.py so video code can share them, and the output
directory now comes from config.out_dir("images").
"""

from __future__ import annotations

import base64
import time
from datetime import datetime
from pathlib import Path

from . import config
from .http import ApiError, call

MODELS = {
    "qwen-image-3.0-pro": {
        "family": "qwen", "sizes": "W*H, 512*512..2048*2048",
        "min_px": 512, "max_px": 2048, "shorthand": [],
        "max_n": 6, "default_size": "1024*1024", "default_mode": "sync",
        "edit": True, "negative_prompt": True,
    },
    "wan2.7-image": {
        "family": "wan", "sizes": "1K|2K or W*H (768*768..2048*2048)",
        "min_px": 768, "max_px": 2048, "shorthand": ["1K", "2K"],
        "max_n": 4, "default_size": "2K", "default_mode": "async",
        "edit": True, "negative_prompt": True,
    },
    "wan2.7-image-pro": {
        "family": "wan", "sizes": "1K|2K|4K or W*H (768*768..4096*4096)",
        "min_px": 768, "max_px": 4096, "shorthand": ["1K", "2K", "4K"],
        "max_n": 4, "default_size": "2K", "default_mode": "async",
        "edit": True, "negative_prompt": True,
    },
}

IMAGE_MODELS = MODELS


def validate(model, size, n):
    m = MODELS[model]
    if not isinstance(n, int) or not 1 <= n <= m["max_n"]:
        raise ValueError(f"{model}: n must be an integer 1..{m['max_n']} (got {n!r})")
    if size in m["shorthand"]:
        return size
    parts = str(size).split("*")
    if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
        raise ValueError(
            f"{model}: size must be W*H (e.g. 1328*1328)"
            + (f" or {'|'.join(m['shorthand'])}" if m["shorthand"] else "")
            + f" (got {size!r})"
        )
    w, h = (int(p) for p in parts)
    if not (m["min_px"] <= w <= m["max_px"] and m["min_px"] <= h <= m["max_px"]):
        raise ValueError(
            f"{model}: width and height must be within {m['min_px']}..{m['max_px']} (got {w}*{h})"
        )
    return f"{w}*{h}"


def build_params(model, a):
    m = MODELS[model]
    params = {"n": a.get("n", 1), "watermark": bool(a.get("watermark", False))}
    size = a.get("size") or m["default_size"]
    params["size"] = validate(model, size, params["n"])
    if a.get("seed") is not None:
        params["seed"] = int(a["seed"])
    if m["family"] == "qwen":
        params["prompt_extend"] = bool(a.get("prompt_extend", True))
        params["enable_thinking"] = bool(a.get("thinking", True))
    else:
        params["thinking_mode"] = bool(a.get("thinking", True))
    if a.get("negative_prompt") and m["negative_prompt"]:
        params["negative_prompt"] = a["negative_prompt"]
    return params


def extract_images(output):
    urls = []
    for choice in output.get("choices", []) or []:
        content = (choice.get("message") or {}).get("content", [])
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("image"):
                    urls.append(part["image"])
    for res in output.get("results", []) or []:
        if isinstance(res, dict) and res.get("url"):
            urls.append(res["url"])
    return urls


def save_images(urls, base_name, root=None):
    out_dir = config.out_dir("images", root)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for i, url in enumerate(urls):
        suffix = Path(url.split("?")[0]).suffix or ".png"
        name = f"{base_name}_{i+1}{suffix}" if len(urls) > 1 else f"{base_name}{suffix}"
        dest = out_dir / name
        with urllib_open(url) as r, open(dest, "wb") as f:
            f.write(r.read())
        files.append(dest)
    return files


def urllib_open(url):
    import urllib.request
    return urllib.request.urlopen(url, timeout=120)


def run_generate(a):
    model = a.get("model") or "qwen-image-3.0-pro"
    if model not in MODELS:
        raise ValueError(f"Unknown model {model!r}; choose from {list(MODELS)}")
    prompt = a.get("prompt")
    if not prompt:
        raise ValueError("prompt is required")
    mode = a.get("mode") or MODELS[model]["default_mode"]
    params = build_params(model, a)
    body = {
        "model": model,
        "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
        "parameters": params,
    }
    started = time.time()
    if mode == "sync":
        res = call("POST", config.IMAGE_SYNC_PATH, body, timeout=300)
        urls = extract_images(res.get("output", {}))
        usage = res.get("usage", {})
    else:
        task = call("POST", config.IMAGE_ASYNC_PATH, body,
                    headers={"X-DashScope-Async": "enable"}, timeout=60)
        task_id = (task.get("output") or {}).get("task_id")
        if not task_id:
            raise ApiError(f"No task_id in async response: {str(task)[:400]}")
        from .http import poll_task
        res = poll_task(task_id, interval=6.0, deadline=600.0)
        urls = extract_images(res.get("output", {}))
        usage = res.get("usage", {})
    if not urls:
        raise ApiError(f"No images in response: {str(res)[:800]}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base_name = a.get("out_name") or f"{model}_{stamp}"
    files = save_images(urls, base_name, a.get("out_root"))
    return {
        "model": model, "mode": mode,
        "files": [str(f) for f in files],
        "bytes": [f.stat().st_size for f in files],
        "usage": usage,
        "elapsed_s": round(time.time() - started, 1),
    }


def image_data_uri(path):
    p = Path(path).resolve()
    if not p.exists():
        raise ValueError(f"Source image not found: {p}")
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".bmp": "image/bmp"}.get(p.suffix.lower())
    if not mime:
        raise ValueError(f"Unsupported image type: {p.suffix}")
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def run_edit(a):
    model = a.get("model") or "qwen-image-3.0-pro"
    if model not in MODELS:
        raise ValueError(f"Unknown model {model!r}; choose from {list(MODELS)}")
    if not MODELS[model]["edit"]:
        raise ValueError(f"{model} does not support image input")
    sources = a.get("image_uris") or []
    if isinstance(sources, str):
        sources = [sources]
    if not 1 <= len(sources) <= 4:
        raise ValueError("image_uris must contain 1..4 local image paths")
    prompt = a.get("prompt")
    if not prompt:
        raise ValueError("prompt is required (edit instruction)")
    content = [{"image": image_data_uri(p)} for p in sources]
    content.append({"text": prompt})
    params = {"n": 1, "watermark": False}
    size = a.get("size")
    if not size:
        # keep the master resolution instead of falling back to the API default
        from PIL import Image
        with Image.open(sources[0]) as im:
            w, h = im.size
        size = f"{w}*{h}"
    params["size"] = validate(model, size, 1)
    if a.get("seed") is not None:
        params["seed"] = int(a["seed"])
    if MODELS[model]["family"] == "qwen":
        # verbatim instruction: rewriting hurts pixel-preservation
        params["prompt_extend"] = False
        params["enable_thinking"] = bool(a.get("thinking", True))
    else:
        params["thinking_mode"] = bool(a.get("thinking", True))
    if a.get("negative_prompt") and MODELS[model]["negative_prompt"]:
        params["negative_prompt"] = a["negative_prompt"]
    body = {
        "model": model,
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": params,
    }
    started = time.time()
    res = call("POST", config.IMAGE_SYNC_PATH, body, timeout=300)
    urls = extract_images(res.get("output", {}))
    if not urls:
        raise ApiError(f"No images in response: {str(res)[:800]}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base_name = a.get("out_name") or f"{model}_edit_{stamp}"
    files = save_images(urls, base_name, a.get("out_root"))
    result = {
        "model": model, "mode": "sync",
        "sources": [str(Path(p).resolve()) for p in sources],
        "files": [str(f) for f in files],
        "bytes": [f.stat().st_size for f in files],
        "usage": res.get("usage", {}),
        "elapsed_s": round(time.time() - started, 1),
    }
    if a.get("preserve"):
        from .preserve import composite
        finals, stats = [], []
        for f in files:
            fin = f.with_name(f.stem + "-final" + f.suffix)
            stats.append(composite(sources[0], str(f), str(fin)))
            finals.append(fin)
        result["raw_files"] = result["files"]
        result["files"] = [str(f) for f in finals]
        result["preservation"] = stats
    return result
