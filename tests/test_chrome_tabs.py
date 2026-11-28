import httpx
import pytest

from jarvis_core.chrome_tabs import (
    ChromeTabsError,
    list_chrome_tabs,
    validate_devtools_url,
)

TABS = [
    {"type": "page", "title": "Inbox", "url": "https://mail.example.com/u/0/inbox?token=SECRET#x"},
    {"type": "service_worker", "title": "sw", "url": "https://example.com/sw.js"},
    {"type": "page", "title": "T" * 500, "url": "javascript:alert(1)"},
]


def transport(payload=None, status=200, error=None):
    def handler(request):
        if error:
            raise httpx.ConnectError(error)
        assert request.url.path == "/json/list"
        return httpx.Response(status, json=payload if payload is not None else TABS)
    return httpx.MockTransport(handler)


def test_lists_only_pages_without_query_or_fragment():
    tabs = list_chrome_tabs("http://127.0.0.1:9222", transport())
    assert tabs[0] == {"title": "Inbox", "url": "https://mail.example.com/u/0/inbox"}
    assert all("SECRET" not in str(tab) for tab in tabs)
    assert len(tabs) == 2  # the service worker is excluded
    assert tabs[1]["url"] == ""  # javascript: URLs are not returned
    assert len(tabs[1]["title"]) <= 200 or tabs[1]["title"] == ""


def test_unreachable_chrome_gives_a_clear_message():
    with pytest.raises(ChromeTabsError, match="remote-debugging-port"):
        list_chrome_tabs("http://127.0.0.1:9222", transport(error="refused"))


def test_bad_response_is_rejected():
    with pytest.raises(ChromeTabsError):
        list_chrome_tabs("http://127.0.0.1:9222", transport(payload={"not": "a list"}))


@pytest.mark.parametrize("url", ["http://example.com:9222", "https://127.0.0.1:9222",
                                 "ftp://127.0.0.1"])
def test_only_loopback_http_is_accepted(url):
    with pytest.raises(ValueError):
        validate_devtools_url(url)


def test_loopback_url_is_normalised():
    assert validate_devtools_url("http://localhost:9222/") == "http://localhost:9222"
