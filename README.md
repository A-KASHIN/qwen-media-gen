# qwen-media-gen

An [MCP](https://modelcontextprotocol.io/) (Model Context Protocol) **stdio
server** for the **Qwen Cloud Token Plan** API. It gives an MCP client — Claude
Code, DeepSeek Harness (DSH), or any stdio-speaking agent — a single, validated
tool surface for:

- **image generation & editing** (text→image, and instruction-driven edits of
  local images),
- **video generation & AI video editing / extension** (text→video, image→video,
  reference-based, document and web-link inputs),
- **local ffmpeg montage** (probe, fit, concat, trim, frame extraction, contact
  sheets, audio mixing, burned captions) that costs no Credits.

Runtime has **zero required Python dependencies** (standard library only).
Pillow is used only by the image path and is an optional extra.

---

## Requirements

- **Python ≥ 3.9**
- **`ffmpeg` and `ffprobe` on your `PATH`** — needed for the montage tools and
  for the image→video frame helpers (see [ffmpeg install](#ffmpeg-install)).
- **Your own Qwen Cloud Token Plan key.** Token Plan keys start with `sk-sp-`
  and are tied to a **personal Individual subscription**.
  ⚠️ **Do not share your key.** Sharing an Individual subscription key violates
  the provider's terms and risks an account ban. Everyone using this server
  should configure their **own** key.

### Alternative endpoint (UNTESTED)

The Token Plan host only accepts `sk-sp-` keys. If you instead have a
**pay-as-you-go** Singapore-region key, point the server at that host with:

```bash
export QWEN_MEDIA_GEN_BASE="https://ap-southeast-1.maas.qwencloudapi.com"
```

> **UNTESTED.** This path has not been exercised end to end; behaviour, model
> availability and billing semantics may differ. Use at your own risk.

---

## Install

**Option A — clone and run directly (recommended for MCP use):**

```bash
git clone https://github.com/A-KASHIN/qwen-media-gen.git
cd qwen-media-gen
python media_gen.py --check     # sanity: key, output dirs, ffmpeg
python media_gen.py --mcp       # stdio MCP server (what clients launch)
```

**Option B — pip install, then run as a console script:**

```bash
pip install "git+https://github.com/A-KASHIN/qwen-media-gen"
# image tools need Pillow:
pip install "qwen-media-gen[images] @ git+https://github.com/A-KASHIN/qwen-media-gen"
```

> Replace `OWNER` in the URLs above with the GitHub account that hosts the repository;
> the invite link you received already points at it.

```bash

qwen-media-gen                  # stdio MCP server
```

---

## API key setup

The key is resolved in this order (first match wins):

1. environment `QWEN_MEDIA_GEN_API_KEY`
2. environment `BAILIAN_TOKEN_PLAN_API_KEY`
3. environment `TOKEN_PLAN_API_KEY`
4. the `env` block of `~/.qwen/settings.json`
5. `$DSH_HOME/.env` (only when `DSH_HOME` is set)

Example via `~/.qwen/settings.json`:

```json
{
  "env": {
    "QWEN_MEDIA_GEN_API_KEY": "sk-sp-XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"
  }
}
```

The server sends the key as an `Authorization: Bearer <key>` header at request
time. **The key is never written to disk or to logs by this server**, and `--check`
reports only its prefix (`sk-sp-`) and length — never the full value.

---

## Connect from clients

Ready-made, placeholder-only configs live in [`examples/`](examples/):

- **DSH** — see [`examples/dsh-cordis.patch.yml`](examples/dsh-cordis.patch.yml)
  (a bundle insert row using `@deepseek-ai/dsh-mcp-client`).
- **Claude Code** — see [`examples/claude-code.mcp.json`](examples/claude-code.mcp.json).
- **Generic stdio** — any MCP client that spawns a subprocess and speaks
  line-delimited JSON-RPC (`initialize`, `tools/list`, `tools/call`) pointing at
  `python …/media_gen.py --mcp`.

Replace `<PATH_TO_REPO>` with the absolute path to your clone. See
[`examples/README.md`](examples/README.md) for details.

---

## Output layout contract

**Every writing tool requires `out_root`** — the absolute path of your
project/workspace root (in DSH: the session working directory). Outputs are
always placed under it:

```
<out_root>/images/          generate_image, edit_image
<out_root>/videos/          collect_video, generate_video
<out_root>/videos/montage/  ffmpeg_fit, ffmpeg_concat, ffmpeg_trim,
                            extract_frame, contact_sheet, add_audio, overlay_text
```

- A **missing `out_root` is a tool error** — there is no silent fallback into
  the server's own directory.
- The **CLI** defaults `out_root` to the shell's current directory; override it
  with `--out-root`.
- **Static env overrides:** `QWEN_MEDIA_GEN_HOME` sets the project root, and the
  per-kind `QWEN_MEDIA_GEN_IMAGES_DIR` / `_VIDEOS_DIR` / `_MONTAGE_DIR` set an
  exact directory. **A per-kind override wins over `out_root` and over
  `QWEN_MEDIA_GEN_HOME`.**

This keeps generated media inside the project that requested it, so it is easy
to `.gitignore` (the bundled `.gitignore` already ignores `images/`, `videos/`
and `montage/`).

---

## Tools (17)

| Tool | Purpose |
| --- | --- |
| `generate_image` | Generate stills on a Token Plan image model; returns saved PNG paths. |
| `edit_image` | Edit 1–4 local images with an instruction; optional pixel-preserving composite. |
| `list_video_models` | Print every video model's real limits (resolutions, ratios, durations, media types). |
| `submit_video` | Submit an async video task and return its `task_id` immediately (no waiting). |
| `video_task_status` | Poll a submitted task; returns usage and `video_url` when `SUCCEEDED`. |
| `collect_video` | Download a finished task's video into `<out_root>/videos` before its URL expires. |
| `generate_video` | Convenience wrapper: submit + poll + download in one blocking call (short clips only). |
| `upload_media` | Placeholder for publishing a local file to *your own* host; currently always raises until you implement `upload.publish()` (setting `QWEN_MEDIA_GEN_PUBLIC_BASE` alone is not enough). |
| `probe_media` | ffprobe a local file: duration, dimensions, fps, codecs, audio, size. |
| `ffmpeg_fit` | Normalise a clip's geometry / file size to model-friendly values. |
| `ffmpeg_concat` | Join clips end-to-end into one longer video (optional crossfade). |
| `ffmpeg_trim` | Cut a time range out of a clip (stream-copy by default). |
| `extract_frame` | Pull one or N evenly spaced frames as JPEGs (e.g. to feed image→video). |
| `contact_sheet` | Build a thumbnail grid of a clip for cheap vision-model review. |
| `add_audio` | Replace or mix a video's audio track with a local audio file. |
| `overlay_text` | Burn captions or title cards onto a video. |
| `list_media_dirs` | Report where `images` / `videos` / `montage` outputs resolve. |

---

## Video models & real limits

All video calls are **asynchronous** — the API rejects synchronous submission.
Submit once with `submit_video`, then poll the **same** `task_id` (valid 24 h);
resubmitting wastes Credits.

| Model id | Max duration | Ratios | Media inputs | Watermark | Output |
| --- | --- | --- | --- | --- | --- |
| `happywan` / `happywan-prime` / `happywan-prime-us` | `-1` (smart) or **2–45 s** | `adaptive`, `21:9`, `16:9`, `4:3`, `1:1`, `3:4`, `9:16` | `first_frame`, `last_frame`, `reference_image`, `reference_video`, `reference_audio`; task types `auto`/`reference`/**`edit`**/**`extend`** | default **off** | `mp4` / `mov`; supports `return_last_frame` |
| `wan3.0-video` / `wan3.0-video-prime` | default **5 s**; `-1` (smart) or **2–30 s** | same set incl. `adaptive` | frames + references + **`file`** (documents) + **`link`** (web pages) | default **off** | supports `prompt_extend`; forced **on** for `file`/`link` |
| `happyhorse-1.1-t2v` | **3–15 s** | `16:9`, `9:16`, `1:1`, `4:3`, `3:4`, `4:5`, `5:4`, `9:21`, `21:9` — **no `adaptive`** | none (text only) | default **on** | — |
| `happyhorse-1.1-i2v` | **3–15 s** | same (no `adaptive`) | **`first_frame` only** | default **on** | — |
| `happyhorse-1.1-r2v` | **3–15 s** | same (no `adaptive`) | **`reference_image` only** | default **on** | — |

Extra rules enforced by the server before spending Credits:

- `happywan` **`edit` / `extend` require `ratio=adaptive` or omit it**, and **`edit` forces
  `duration=-1`**.
- `first_frame`/`last_frame` **cannot** be combined with `reference_*` in one
  request.
- `task_type` is **happywan-only**; other families reject it.
- Per-model media-type allowances and counts are checked locally (`submit_video`
  fails fast with an actionable message).

Call `list_video_models` (or `python media_gen.py --list-models`) to read the
authoritative table at runtime.

---

## Media input rules

- **Local images and audio "just work":** pass a local path in `media[].url` and
  `submit_video` inlines it as a base64 **data URL** automatically (the API
  allows this for images and audio). Inline caps: **30 MB image / 15 MB audio**
  — downscale first with `ffmpeg_fit` / `extract_frame`.
- **Video / `file` / `link` need a fetchable public `http(s)` URL** (or an
  `oss://` URL you already have).
- **Token Plan has NO temporary-upload API.** Verified against the live host:
  `GET /api/v1/uploads?action=getPolicy&model=…` returns **404 for every model
  id** tried, with and without the `X-DashScope-Async` /
  `X-DashScope-OssResourceResolve` headers — so you cannot obtain an `oss://`
  URL on this subscription.
- Public sample URLs **also failed server-side** with
  `InvalidParameter: "Unable to inspect media[0]"`.
- **Consequence:** AI `task_type=edit` / `extend` of **your own footage**
  requires a publicly reachable URL for that footage — i.e. **your own file
  host**. Set `QWEN_MEDIA_GEN_PUBLIC_BASE` and implement `upload.publish()`
  (a small HTTP PUT / scp / rclone transport), or pass an existing
  `https://` URL directly. Stills and audio need none of this.

For long pieces assembled from generated clips, prefer `ffmpeg_concat` (free,
no Credits) and reserve AI modes for text→video and still→video.

---

## Billing caveats

- Credits for async tasks **settle after completion**, and a burst of parallel
  tasks **settles together** — so several in-flight renders can hit the monthly
  quota at once.
- Cost grows with **duration and resolution**.
- **Start small:** 480P and 3–5 s, then check actual spend on the Token Plan
  usage page before scaling up.

---

## ffmpeg install

- **Windows:** `winget install yt-dlp.FFmpeg`
- **macOS:** `brew install ffmpeg`
- **Debian/Ubuntu:** `apt install ffmpeg`

Verify with `ffmpeg -version` and `ffprobe -version`; `python media_gen.py
--check` also reports whether they are on the `PATH`.

---

## Troubleshooting

- **404 from `/api/v1/uploads`** — expected: Token Plan does not serve the
  DashScope temporary-upload API. Use inline base64 for images/audio, or host
  video yourself (`QWEN_MEDIA_GEN_PUBLIC_BASE` + `upload.publish()`).
- **`InvalidParameter: Unable to inspect media[0]`** — the API could not fetch
  the media URL you gave. For your own footage you must supply a public,
  reachable URL (see [Media input rules](#media-input-rules)); for stills/audio
  pass a local path so it is inlined.
- **Long async calls get cut off** — the MCP bridge may apply a default tool
  call timeout (e.g. DSH `toolCallTimeoutMs: 60000`), which can drop long
  `generate_video` / polling calls. Prefer `submit_video` + `video_task_status`,
  or raise the timeout in your client config (see
  [`examples/dsh-cordis.patch.yml`](examples/dsh-cordis.patch.yml)).
- **`Token Plan API key not found` under DSH** — DSH scrubs ambient `DSH_*`
  environment from stdio children, so a key exported only in the parent shell
  may not reach the server. Provide it via `~/.qwen/settings.json` or the
  client's explicit `env` block.
- **`ffmpeg not found`** — install it for your OS (above) and ensure it is on the
  `PATH` for the process the MCP client launches.

---

## Development

The offline test suite makes no network calls and spends no Credits. Run it from
the repo root:

```bash
python -X utf8 -m unittest discover -s tests
```

Expect **32 tests, OK.** One end-to-end montage test is **ffmpeg-gated**: it
skips automatically when `ffmpeg` is not installed, so a "skipped" line on a
machine without ffmpeg is normal.

Compile check (no import side effects):

```bash
python -X utf8 -m compileall -q src media_gen.py tests
```

---

## License

[MIT](LICENSE)
