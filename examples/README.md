# Client examples

Drop-in, **placeholder-only** configurations for connecting the
`qwen-media-gen` stdio MCP server from common clients. In every file below,
replace `<PATH_TO_REPO>` with the absolute path to your local clone of this
repository.

> Reminder for **all** clients: every writing tool
> (`generate_image`, `edit_image`, `collect_video`, `generate_video`, and the
> ffmpeg tools) **requires an `out_root`** argument — the absolute path of the
> project/workspace root. Outputs land in `<out_root>/images`,
> `<out_root>/videos`, and `<out_root>/videos/montage`. Omitting `out_root` is a
> tool error, not a silent fallback. Make sure the path you pass is inside a
> directory you are happy to write media into (and that your `.gitignore`
> excludes `images/`, `videos/`, `montage/`).

## Claude Code

File: [`claude-code.mcp.json`](claude-code.mcp.json)

Merge the `mcpServers` object into your Claude Code MCP config (project
`.mcp.json` or the user-equivalent). The server runs as
`python <PATH_TO_REPO>/media_gen.py --mcp`. Provide your Token Plan key via the
environment, or via the `env` block of `~/.qwen/settings.json`, so the server
can authorise API calls.

## DeepSeek Harness (DSH)

File: [`dsh-cordis.patch.yml`](dsh-cordis.patch.yml)

A single bundle insert row using the official
`@deepseek-ai/dsh-mcp-client` plugin, `transport: stdio`. Uncomment and adjust
`toolCallTimeoutMs` (the default bridge timeout can cut long video renders off
mid-call) and, if DSH does not forward your shell env to stdio children, set the
API key in the row's `env` block.

## Generic stdio MCP client

Any client that spawns a subprocess and speaks **line-delimited JSON-RPC 2.0**
over its stdin/stdout can use the server directly:

```
command: python
args:    ["<PATH_TO_REPO>/media_gen.py", "--mcp"]
```

Protocol flow (one JSON object per line):

1. `initialize` → server replies with `protocolVersion`, `capabilities.tools`,
   and `serverInfo` (`qwen-media-gen`, version `0.1.0`).
2. `notifications/initialized` (no response expected).
3. `tools/list` → returns the 17 tools with their input schemas.
4. `tools/call` with `{"name": "<tool>", "arguments": { ... }}` → the result is a
   single JSON text block (`isError` false) or an error text block (`isError`
   true). Remember to include `out_root` for every writing tool.

`resources/list` and `prompts/list` return empty lists (this server exposes
tools only).

## Verifying the install

Before wiring a client, sanity-check the server standalone:

```bash
python media_gen.py --check      # key found? dirs? ffmpeg on PATH?
python media_gen.py --list-tools # 17 tool names
python media_gen.py --list-models# image + video model ids
```
