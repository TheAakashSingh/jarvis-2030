"""Read-only list of open Chrome tabs through a loopback DevTools endpoint.

Chrome exposes tabs only when started with `--remote-debugging-port`. JARVIS never starts or
restarts the browser. Only the title and the origin plus path of each page are returned: query
strings and fragments are dropped because they often hold tokens. Page content is never read.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from jarvis_core.capabilities import PermissionTier, ToolRegistry, ToolSpec

MAX_TITLE_CHARS = 200
MAX_TABS = 200
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class ChromeTabsError(RuntimeError):
    pass


def validate_devtools_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS:
        raise ValueError("JARVIS_CHROME_DEVTOOLS_URL must be an http loopback URL")
    return url.rstrip("/")


def _safe_url(raw: str) -> str:
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https", "file"}:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def list_chrome_tabs(
    devtools_url: str, transport: httpx.BaseTransport | None = None
) -> list[dict[str, str]]:
    try:
        with httpx.Client(timeout=3.0, transport=transport) as client:
            response = client.get(f"{devtools_url}/json/list")
            response.raise_for_status()
            items: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ChromeTabsError(
            "Chrome is not reachable on the DevTools port. Start Chrome with "
            "--remote-debugging-port=9222 to use this tool."
        ) from exc
    if not isinstance(items, list):
        raise ChromeTabsError("Unexpected response from the DevTools endpoint")
    tabs: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "page":
            continue
        tabs.append({
            "title": str(item.get("title", ""))[:MAX_TITLE_CHARS],
            "url": _safe_url(str(item.get("url", ""))),
        })
        if len(tabs) >= MAX_TABS:
            break
    return tabs


def install_chrome_tabs(registry: ToolRegistry, devtools_url: str,
                        transport: httpx.BaseTransport | None = None) -> None:
    url = validate_devtools_url(devtools_url)

    def handler(arguments: dict[str, Any]) -> list[dict[str, str]]:
        if arguments:
            raise ValueError("browser.tabs accepts no arguments")
        return list_chrome_tabs(url, transport)

    registry.register(ToolSpec(
        name="browser.tabs",
        description="List open Chrome tab titles and URLs (no query strings, no page content).",
        tier=PermissionTier.OBSERVE,
        read_only=True,
        handler=handler,
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ))
