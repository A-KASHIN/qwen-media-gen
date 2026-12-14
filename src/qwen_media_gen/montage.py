"""Local ffmpeg/ffprobe helpers: inspection, fitting, concatenation, frames.

These never touch the API, so they cost no Credits — safe to call often.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from . import config

FITS = {
    # HappyWan/wan3.0 pixel dimensions per ratio x resolution tier.
    "16:9": {"480P": (854, 480), "720P": (1280, 720), "1080P": (1920, 1080)},
    "4:3": {"480P": (752, 560), "720P": (1112, 834), "1080P": (1664, 1248)},
    "1:1": {"480P": (640, 640), "720P": (960, 960), "1080P": (1440, 1440)},
    "3:4": {"480P": (560, 752), "720P": (834, 1112), "1080P": (1248, 1664)},
    "9:16": {"480P": (480, 854), "720P": (720, 1280), "1080P": (1080, 1920)},
    "21:9": {"480P": (992, 432), "720P": (1470, 630), "1080P": (2206, 946)},
}

ENCODE_ARGS = ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(
            f"{name} not found on PATH. Install ffmpeg (e.g. winget install yt-dlp.FFmpeg)."
        )
    return path


def _run(cmd: list[str], *, timeout: int = 1800) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-12:]
        raise RuntimeError(
            f"{cmd[0]} failed (exit {proc.returncode}): " + " | ".join(tail)
        )
    return proc


def probe(path) -> dict:
    """Duration, streams, fps, audio presence."""
    src = Path(str(path)).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Not found: {src}")
    _tool("ffprobe")
    cmd = [_tool("ffprobe"), "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", str(src)]
    data = json.loads(_run(cmd, timeout=120).stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fps = None
    if video and video.get("avg_frame_rate"):
        num, _, den = video["avg_frame_rate"].partition("/")
        try:
            n, d = float(num), float(den or 1)
            fps = round(n / d, 3) if d else None
        except ValueError:
            fps = None
    return {
        "file": str(src),
        "bytes": int(fmt.get("size") or src.stat().st_size),
        "duration_s": round(float(fmt.get("duration") or 0), 3),
        "width": int(video["width"]) if video else None,
        "height": int(video["height"]) if video else None,
        "fps": fps,
        "video_codec": (video or {}).get("codec_name"),
        "audio_codec": (audio or {}).get("codec_name"),
        "has_audio": audio is not None,
        "rotation": next((int(side.get("rotation", 0))
                          for s in streams if video and s is video
                          for side in (s.get("side_data_list") or [])
                          if side.get("rotation") is not None), 0),
    }


def fit(path, *, width: int | None = None, height: int | None = None,
        ratio: str | None = None, resolution: str | None = None,
        fps: int | None = None, max_mb: float | None = None,
        crf: int | None = None, out_name: str | None = None,
        mode: str = "scale", out_root: str | None = None) -> dict:
    """Normalise a clip to model-friendly geometry.

    mode: scale (stretch-safe letterbox) | crop (fill by cropping) | pad.
    """
    info = probe(path)
    if ratio and resolution:
        w, h = FITS[ratio][resolution]
        width, height = w, h
    if not width or not height:
        raise ValueError("Provide width+height, or ratio+resolution (see FITS).")

    src = Path(info["file"])
    dest = _dest_for(out_name, f"{src.stem}_fit", src.suffix or ".mp4", root=out_root)

    filter_v = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
    if mode == "crop":
        filter_v = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height}")

    cmd = [_tool("ffmpeg"), "-y", "-i", str(src), "-vf", filter_v]
    if fps:
        cmd += ["-r", str(fps)]
    cmd += ENCODE_ARGS
    if crf is not None:
        cmd = cmd[:len(cmd) - 2] + ["-crf", str(crf)] + cmd[len(cmd) - 2:]
    if max_mb:
        # two-pass-ish shortcut: cap bitrate to land near the requested size
        kb = int(max_mb * 8 * 1000 / max(info["duration_s"] or 1, 0.5))
        cmd += ["-maxrate", f"{kb}k", "-bufsize", f"{2 * kb}k"]
    cmd.append(str(dest))
    _run(cmd)
    out = probe(dest)
    out["requested"] = {"width": width, "height": height, "mode": mode,
                        "source": str(src), "source_dims": f'{info["width"]}x{info["height"]}'}
    return out


def concat(paths, *, out_name: str | None = None, transition: str | None = None,
           width: int | None = None, height: int | None = None,
           fps: int = 30, normalize: bool = True,
           out_root: str | None = None) -> dict:
    """Join clips end-to-end via one filter graph.

    Doing it with the concat filter (not the demuxer) means differing codecs,
    geometries and missing audio tracks are handled in a single pass: every clip
    is scaled/padded to a common canvas, given an SAR and fps, and gets silent
    stereo audio when it has none.
    """
    sources = [str(p) for p in paths]
    if len(sources) < 2:
        raise ValueError("concat needs at least two clips; use trim/copy for one.")
    infos = [probe(s) for s in sources]
    if not (width and height):
        distinct = {(i["width"], i["height"]) for i in infos}
        if len(distinct) > 1 and not normalize:
            raise ValueError(
                "Clips differ in geometry " + str(sorted(distinct))
                + "; pass width/height or leave normalize=true."
            )
        # keep the largest source frame so nothing is upscaled from a smaller one
        width = max(i["width"] for i in infos)
        height = max(i["height"] for i in infos)

    chain = []
    v_labels, a_labels = [], []
    for idx, info in enumerate(infos):
        v_out, a_out = f"[cv{idx}]", f"[ca{idx}]"
        base = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,fps={fps},format=yuv420p")
        if info["has_audio"]:
            chain.append(f"[{idx}:v]{base}{v_out};[{idx}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo{a_out};")
        else:
            # aevalsrc carries an explicit d= so the synthesised track has finite
            # duration; a bare anullsrc is infinite and breaks the concat link
            chain.append(f"[{idx}:v]{base}{v_out};aevalsrc=0:d={info['duration_s']}:s=44100:c=stereo,asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:channel_layouts=stereo{a_out};")
        v_labels.append(v_out)
        a_labels.append(a_out)

    # with v=1:a=1 the pads alternate per segment: [v0][a0][v1][a1]...
    interleaved = "".join(v + a for v, a in zip(v_labels, a_labels))
    graph = "".join(chain) + interleaved +         f"concat=n={len(infos)}:v=1:a=1[vout][aout]"

    dest = _dest_for(out_name,
                     "concat_" + datetime.now().strftime("%H%M%S"), ".mp4",
                     root=out_root)

    if transition:
        return _xfade_concat(infos, dest, transition, width=width, height=height, fps=fps,
                             out_root=out_root)

    cmd = [_tool("ffmpeg"), "-y"]
    for src in sources:
        cmd += ["-i", src]
    cmd += ["-filter_complex", graph, "-map", "[vout]", "-map", "[aout]"] + ENCODE_ARGS + [str(dest)]
    _run(cmd)
    out = probe(dest)
    out["inputs"] = sources
    out["canvas"] = f"{width}x{height}@{fps}"
    out["total_duration_s"] = out["duration_s"]
    return out


def _xfade_concat(infos: list[dict], dest: Path, transition: str, *,
                  width: int, height: int, fps: int, duration: float = 0.5,
                  out_root: str | None = None) -> dict:
    """Crossfade join: normalise each clip first, then chain xfade/acrossfade."""
    prepared = []
    for info in infos:
        tmp = config.out_dir("montage", out_root) / f"_prep_{Path(info['file']).stem}_{width}x{height}@{fps}.mp4"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        chain = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                 f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p")
        if info["has_audio"]:
            cmd = [_tool("ffmpeg"), "-y", "-i", info["file"], "-vf", chain,
                   "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-ar", "44100", "-ac", "2", str(tmp)]
        else:
            # lavfi source must come after the input it pairs with, and -vf binds
            # to the file input only, so the graph is expressed with -filter_complex
            cmd = [_tool("ffmpeg"), "-y", "-i", info["file"],
                   "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                   "-filter_complex", f"[0:v]{chain}[v];[1:a]atrim=start=0:end={info['duration_s']},asetpts=PTS-STARTPTS[a]",
                   "-map", "[v]", "-map", "[a]", "-shortest",
                   "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", str(tmp)]
        _run(cmd)
        prepared.append(probe(tmp))

    offsets, acc = [], 0.0
    for info in prepared[:-1]:
        acc += info["duration_s"] - duration
        offsets.append(round(acc, 3))
    inputs = []
    for item in prepared:
        inputs += ["-i", item["file"]]
    chain, prev_v, prev_a = "", "[0:v]", "[0:a]"
    for idx in range(1, len(prepared)):
        nv, na = f"[vx{idx}]", f"[ax{idx}]"
        chain += (f"{prev_v}[{idx}:v]xfade=transition={transition}:duration={duration}:offset={offsets[idx - 1]}{nv};"
                  f"{prev_a}[{idx}:a]acrossfade=d={duration}{na};")
        prev_v, prev_a = nv, na
    chain = chain.rstrip(";")
    _run([_tool("ffmpeg"), "-y"] + inputs + ["-filter_complex", chain,
          "-map", prev_v, "-map", prev_a] + ENCODE_ARGS + [str(dest)])
    out = probe(dest)
    out["inputs"] = [i["file"] for i in infos]
    out["transition"] = transition
    out["crossfade_s"] = duration
    return out


def trim(path, *, start: float, end: float | None = None, duration: float | None = None,
         out_name: str | None = None, reencode: bool = False,
         out_root: str | None = None) -> dict:
    info = probe(path)
    total = info["duration_s"]
    if start >= total:
        raise ValueError(f"start {start}s is past the end of the clip ({total}s).")
    stop = end if end is not None else (start + duration if duration else total)
    stop = min(stop, total)
    if stop <= start:
        raise ValueError(f"Nothing to cut: start {start} >= stop {stop}.")
    src = Path(info["file"])
    dest = _dest_for(out_name, f"{src.stem}_{start:g}-{stop:g}s", src.suffix or ".mp4", root=out_root)
    cmd = [_tool("ffmpeg"), "-y", "-ss", str(start), "-to", str(stop), "-i", str(src)]
    cmd += ENCODE_ARGS if reencode else ["-c", "copy"]
    cmd.append(str(dest))
    _run(cmd)
    out = probe(dest)
    out["cut"] = {"start": start, "stop": stop, "reencoded": reencode}
    return out


def extract_frame(path, *, at_sec: float | None = None, count: int | None = None,
                   out_name: str | None = None, quality: int = 2,
                   out_root: str | None = None) -> dict:
    """Grab one frame (default: middle) or N evenly spaced frames as JPEGs."""
    info = probe(path)
    src = Path(info["file"])
    single = _dest_for(out_name, src.stem, ".jpg", root=out_root)
    stem, folder = single.stem, single.parent

    if count:
        if count < 1 or count > 24:
            raise ValueError("count must be 1..24")
        step = info["duration_s"] / (count + 1)
        stamps = [round(step * (i + 1), 3) for i in range(count)]
    else:
        stamps = [round(at_sec if at_sec is not None else info["duration_s"] / 2, 3)]

    files = []
    for i, ts in enumerate(stamps):
        dest = single if len(stamps) == 1 else folder / f"{stem}_{i + 1:02d}.jpg"
        _run([_tool("ffmpeg"), "-y", "-ss", str(ts), "-i", str(src),
              "-frames:v", "1", "-update", "1", "-q:v", str(quality), str(dest)])
        files.append({"file": str(dest), "at_sec": ts, "bytes": dest.stat().st_size})
    return {"source": str(src), "frames": files,
            "single": files[0]["file"] if len(files) == 1 else None}


def _dest_for(out_name, default_stem, suffix='.mp4', root=None):
    """Resolve an output path: a path with directories wins, a bare name uses the dir."""
    if out_name:
        q = Path(str(out_name)).expanduser()
        if q.is_absolute() or str(q.parent) != '.':
            q.parent.mkdir(parents=True, exist_ok=True)
            return q if q.suffix else q.with_suffix(suffix)
        base = config.out_dir("montage", root)
        base.mkdir(parents=True, exist_ok=True)
        return base / (q.name if q.suffix else q.name + suffix)
    base = config.out_dir("montage", root)
    base.mkdir(parents=True, exist_ok=True)
    return base / (default_stem + suffix)


def contact_sheet(path, *, count: int = 9, columns: int = 3, tile_width: int = 320,
                  draw_timecode: bool = True, out_name: str | None = None,
                  out_root: str | None = None) -> dict:
    """Grid of thumbnails — lets a vision model review a clip cheaply."""
    info = probe(path)
    if not 2 <= count <= 36:
        raise ValueError("count must be 2..36")
    columns = max(1, min(columns, count))
    rows = -(-count // columns)
    src = Path(info["file"])
    dur = max(info["duration_s"], 0.1)
    step = dur / (count + 1)
    sel = "+".join(f"eq(n,{int(step * (i + 1) * (info['fps'] or 30))})" for i in range(count))
    dest = _dest_for(out_name, f"{src.stem}_sheet", ".jpg", root=out_root)
    vf = (f"select='{sel}',scale={tile_width}:-1,tile={columns}x{rows}")
    if draw_timecode:
        vf = f"drawtext=text='%{{pts\:hms}}':fontsize=18:fontcolor=white:box=1:boxcolor=black@0.5,{vf}"
    _run([_tool("ffmpeg"), "-y", "-i", str(src), "-vf", vf, "-frames:v", "1", "-update", "1", str(dest)])
    return {"file": str(dest), "tiles": count, "grid": f"{columns}x{rows}",
            "source": str(src), "bytes": dest.stat().st_size}


def add_audio(video, audio, *, out_name: str | None = None, keep_original: bool = False,
              volume: float = 1.0, fade_out: float = 0.0,
              out_root: str | None = None) -> dict:
    v = probe(video)
    a = probe(audio)
    dest = _dest_for(out_name, f"{Path(v['file']).stem}_audio", ".mp4", root=out_root)
    cmd = [_tool("ffmpeg"), "-y", "-i", v["file"], "-i", a["file"]]
    amap = (f"[1:a]volume={volume}" + (f",afade=t=out:st={max(v['duration_s'] - fade_out, 0):.2f}:d={fade_out}" if fade_out else "") + "[aout]")
    maps = ["-map", "0:v:0"]
    if keep_original and v["has_audio"]:
        maps += ["-filter_complex", f"[0:a][aout]amix=inputs=2:duration=first[a]", "-map", "[a]"]
    else:
        maps += ["-filter_complex", amap, "-map", "[aout]"]
    cmd += maps + ["-c:v", "copy", "-c:a", "aac", "-shortest", str(dest)]
    _run(cmd)
    out = probe(dest)
    out["mixed"] = {"video": v["file"], "audio": a["file"], "keep_original": keep_original}
    return out


def overlay_text(video, lines, *, out_name: str | None = None, fontsize: int = 42,
                 fontcolor: str = "white", box: bool = True, x: str = "(w-text_w)/2",
                 y: str = "h-text_h-60", out_root: str | None = None) -> dict:
    """Burn subtitles/title cards. lines: list of strings or {text, start, end}."""
    info = probe(video)
    src = info["file"]
    dest = _dest_for(out_name, f"{Path(src).stem}_text", ".mp4", root=out_root)
    parts = []
    for i, line in enumerate(lines):
        if isinstance(line, dict):
            text, start, end = line["text"], line.get("start", 0), line.get("end", info["duration_s"])
            enable = f":enable='between(t,{start},{end})'"
        else:
            text, enable = line, ""
        BS = chr(92)  # backslash: drawtext needs it to escape : and '
        safe = str(text).replace(BS, BS + BS).replace(":", BS + ":").replace("'", BS + "'")
        style = f":fontsize={fontsize}:fontcolor={fontcolor}"
        if box:
            style += ":box=1:boxcolor=black@0.55:boxborderw=12"
        parts.append(f"drawtext=text='{safe}':x={x}:y={y}{style}{enable}")
    _run([_tool("ffmpeg"), "-y", "-i", src, "-vf", ",".join(parts)] + ENCODE_ARGS + [str(dest)])
    out = probe(dest)
    out["overlays"] = len(lines)
    return out
