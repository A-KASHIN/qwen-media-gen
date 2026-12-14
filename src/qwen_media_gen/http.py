"""Shared HTTP layer for the Token Plan native API plus task polling."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config


class ApiError(RuntimeError):
    """API failure with the request id kept for support tickets."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "", request_id: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body
        self.request_id = request_id


def call(method: str, path: str, body=None, *, headers=None, timeout: int = 120,
         query: dict | None = None) -> dict:
    """One JSON request against the Token Plan host. Returns the parsed body."""
    url = config.base_url() + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    request_headers = {
        "Authorization": f"Bearer {config.api_key()}",
        "Content-Type": "application/json",
    }
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(url, data=payload, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:1500]
        code = ""
        request_id = ""
        try:
            parsed = json.loads(detail)
            code = parsed.get("code", "")
            request_id = parsed.get("request_id", "")
            detail = parsed.get("message") or detail
        except ValueError:
            pass
        prefix = f"HTTP {exc.code}"
        if code:
            prefix += f" [{code}]"
        if request_id:
            prefix += f" (request_id={request_id})"
        raise ApiError(f"{prefix}: {detail}", status=exc.code, body=detail, request_id=request_id) from None
    except urllib.error.URLError as exc:
        raise ApiError(f"Network error talking to Token Plan: {exc.reason}") from None
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        raise ApiError(f"Non-JSON response ({raw[:200]!r})") from None


def download(url: str, dest, *, timeout: int = 300) -> int:
    """Stream a remote file to dest, return bytes written."""
    dest = str(dest)
    req = urllib.request.Request(url, headers={"User-Agent": "qwen-media-gen"})
    total = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            total += len(chunk)
    return total


TERMINAL_OK = "SUCCEEDED"
TERMINAL_BAD = ("FAILED", "CANCELED", "UNKNOWN")


def poll_task(task_id: str, *, interval: float = 10.0, deadline: float = 900.0,
              on_tick=None) -> dict:
    """Poll GET /api/v1/tasks/{id} until terminal. Raises on failure or timeout."""
    started = time.time()
    last: dict = {}
    while True:
        last = call("GET", config.TASKS_PATH + urllib.parse.quote(task_id), timeout=60)
        output = last.get("output") or {}
        status = output.get("task_status")
        if status == TERMINAL_OK:
            return last
        if status in TERMINAL_BAD:
            code = output.get("code") or last.get("code") or ""
            msg = output.get("message") or last.get("message") or ""
            raise ApiError(
                f"Task {task_id} ended as {status}"
                + (f" [{code}]" if code else "")
                + (f": {msg}" if msg else ""),
                body=json.dumps(last)[:1500],
                request_id=last.get("request_id", ""),
            )
        if time.time() - started > deadline:
            raise ApiError(
                f"Task {task_id} still {status} after {int(deadline)}s. "
                f"It stays valid for 24h — re-check with video_task_status instead of resubmitting."
            )
        if on_tick:
            on_tick(status, round(time.time() - started))
        time.sleep(interval)
