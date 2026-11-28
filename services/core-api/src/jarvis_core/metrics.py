"""Dependency-free Prometheus metrics and W3C trace-context propagation.

No exporter library is required: `Registry.render()` produces the Prometheus text format and the
`/metrics` endpoint (authenticated like every other route) serves it. Labels are kept to bounded
sets (route *templates*, status classes, enumerations) so a hostile client cannot blow up
cardinality. Trace context follows the W3C `traceparent` header: an incoming valid header is
continued, otherwise a new trace starts; the id is exposed through `current_trace_id()` for logs
and returned in `traceparent` and `x-request-id` response headers. There is no span exporter.
"""
import contextvars
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)

Labels = tuple[tuple[str, str], ...]


def current_trace_id() -> str | None:
    return _trace_id.get()


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _fmt(name: str, labels: Labels, value: float) -> str:
    if labels:
        inner = ",".join(f'{key}="{_escape(val)}"' for key, val in labels)
        return f"{name}{{{inner}}} {value:g}"
    return f"{name} {value:g}"


class Registry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[Labels, float]] = {}
        self._histograms: dict[str, dict[Labels, list[float]]] = {}
        self._help: dict[str, str] = {}

    def describe(self, name: str, help_text: str) -> None:
        self._help[name] = help_text

    def inc(self, name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            series = self._counters.setdefault(name, {})
            series[key] = series.get(key, 0.0) + value

    def observe(self, name: str, seconds: float, labels: dict[str, str] | None = None) -> None:
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            series = self._histograms.setdefault(name, {})
            cells = series.setdefault(key, [0.0] * (len(BUCKETS) + 2))  # buckets, sum, count
            for index, bound in enumerate(BUCKETS):
                if seconds <= bound:
                    cells[index] += 1
            cells[-2] += seconds
            cells[-1] += 1

    def counter_value(self, name: str, labels: dict[str, str] | None = None) -> float:
        key = tuple(sorted((labels or {}).items()))
        return self._counters.get(name, {}).get(key, 0.0)

    def render(self, gauges: dict[str, list[tuple[dict[str, str], float]]] | None = None) -> str:
        lines: list[str] = []

        def header(name: str, kind: str) -> None:
            if name in self._help:
                lines.append(f"# HELP {name} {self._help[name]}")
            lines.append(f"# TYPE {name} {kind}")

        with self._lock:
            for name in sorted(self._counters):
                header(name, "counter")
                for labels, value in sorted(self._counters[name].items()):
                    lines.append(_fmt(name, labels, value))
            for name in sorted(self._histograms):
                header(name, "histogram")
                for labels, cells in sorted(self._histograms[name].items()):
                    for index, bound in enumerate(BUCKETS):
                        lines.append(_fmt(f"{name}_bucket", (*labels, ("le", f"{bound:g}")),
                                          cells[index]))
                    lines.append(_fmt(f"{name}_bucket", (*labels, ("le", "+Inf")), cells[-1]))
                    lines.append(_fmt(f"{name}_sum", labels, cells[-2]))
                    lines.append(_fmt(f"{name}_count", labels, cells[-1]))
        for name, series in sorted((gauges or {}).items()):
            header(name, "gauge")
            for gauge_labels, value in series:
                lines.append(_fmt(name, tuple(sorted(gauge_labels.items())), value))
        return "\n".join(lines) + "\n"


REGISTRY = Registry()
REGISTRY.describe(
    "jarvis_http_requests_total", "HTTP requests by method, route template and status class.")
REGISTRY.describe(
    "jarvis_http_request_duration_seconds", "HTTP request latency by route template.")
REGISTRY.describe("jarvis_http_inflight_requests", "Requests currently being served.")


class TraceMetricsMiddleware:
    """Pure-ASGI: records request metrics and continues or starts a W3C trace."""

    def __init__(self, app: ASGIApp, registry: Registry = REGISTRY,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.app = app
        self.registry = registry
        self.clock = clock
        self._inflight = 0
        self._lock = threading.Lock()

    @property
    def inflight(self) -> int:
        return self._inflight

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        trace_id, flags = secrets.token_hex(16), "01"
        for key, value in scope.get("headers", []):
            if key == b"traceparent":
                match = TRACEPARENT.match(value.decode("latin-1"))
                if match and match.group(1) != "0" * 32 and match.group(2) != "0" * 16:
                    trace_id, flags = match.group(1), match.group(3)
                break
        span_id = secrets.token_hex(8)
        token = _trace_id.set(trace_id)
        status = 500
        start = self.clock()
        with self._lock:
            self._inflight += 1

        async def traced_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"traceparent", f"00-{trace_id}-{span_id}-{flags}".encode()))
                headers.append((b"x-request-id", trace_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, traced_send)
        finally:
            with self._lock:
                self._inflight -= 1
            route = scope.get("route")
            template = getattr(route, "path", None) or (
                "static" if scope.get("path", "").count("/") <= 1 else "unmatched")
            labels = {"method": scope["method"], "route": template}
            self.registry.inc("jarvis_http_requests_total",
                              {**labels, "status": f"{status // 100}xx"})
            self.registry.observe("jarvis_http_request_duration_seconds",
                                  self.clock() - start, {"route": template})
            _trace_id.reset(token)


class TraceLogFilter(logging.Filter):
    """Adds `trace_id` to every log record so logs correlate with response headers."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = current_trace_id() or "-"
        return True


def install_log_correlation() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, TraceLogFilter) for f in root.filters):
        root.addFilter(TraceLogFilter())


def gauge(value: float, **labels: Any) -> tuple[dict[str, str], float]:
    return ({key: str(val) for key, val in labels.items()}, value)
