# Changelog

All notable changes to this project are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## v0.1.0 (2026-12-14)

First public release of the `qwen-media-gen` MCP server.

- **17 MCP tools** exposed over stdio JSON-RPC (image, video and local-ffmpeg
  montage families), with schemas validated by the offline test suite.
- **Image generation / editing** on the Token Plan models
  `qwen-image-3.0-pro`, `wan2.7-image` and `wan2.7-image-pro` (sync and async
  modes, `W*H` or `1K/2K/4K` sizes, optional pixel-preserving composite).
- **Video generation / AI editing** on `happywan` (`happywan`,
  `happywan-prime`, `happywan-prime-us`), `wan3.0-video`
  (`wan3.0-video`, `wan3.0-video-prime`) and the
  `happyhorse-1.1-t2v` / `happyhorse-1.1-i2v` / `happyhorse-1.1-r2v` family.
- **Async task workflow**: `submit_video` returns a `task_id` immediately,
  `video_task_status` polls the same task, and `collect_video` downloads the
  result before its URL expires (`generate_video` wraps submit + poll +
  download in one blocking call for short clips).
- **Local images / audio inlined as base64** data URLs automatically on submit
  (allowed by the API for images and audio), so stills and audio references
  need no hosting.
- **ffmpeg montage suite** (no Credits): `probe_media`, `ffmpeg_fit`,
  `ffmpeg_concat`, `ffmpeg_trim`, `extract_frame`, `contact_sheet`,
  `add_audio`, `overlay_text`, `list_media_dirs`.
- **Project-local `out_root` contract**: every writing tool requires an
  absolute `out_root`; outputs land under `<out_root>/images`,
  `<out_root>/videos` and `<out_root>/videos/montage`.
- **32 offline tests** (no network, no Credits), including an ffmpeg-gated
  end-to-end layout test that skips automatically when ffmpeg is missing.
