"""`python -m qwen_media_gen` runs the stdio MCP server."""

from .mcp_server import main

if __name__ == "__main__":
    raise SystemExit(main())
