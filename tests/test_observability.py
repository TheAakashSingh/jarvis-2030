"""Metrics, trace-context propagation and the alert rules that depend on them."""
import re
import uuid
from pathlib import Path

import pytest
import yaml
from auth_helpers import ADMIN_HEADERS, API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core import main
from jarvis_core.main import app
from jarvis_core.metrics import Registry

api = TestClient(app, headers=API_HEADERS)
admin = TestClient(app, headers=ADMIN_HEADERS)
anonymous = TestClient(app)


def scrape():
    response = api.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    return response.text


def sample(text, name, **labels):
    for line in text.splitlines():
        if line.startswith(name) and all(f'{k}="{v}"' in line for k, v in labels.items()):
            return float(line.rsplit(" ", 1)[1])
    return None


def test_metrics_require_authentication():
    assert anonymous.get("/metrics").status_code == 401


def test_http_metrics_use_route_templates_not_raw_paths():
    missing = uuid.uuid4()
    api.get(f"/v1/tasks/{missing}")
    anonymous.get("/v1/memory")
    text = scrape()
    assert str(missing) not in text
    assert sample(text, "jarvis_http_requests_total", route="/v1/tasks/{task_id}",
                  method="GET", status="4xx") >= 1
    assert sample(text, "jarvis_http_requests_total", route="/v1/memory", status="4xx") >= 1
    assert sample(text, "jarvis_http_request_duration_seconds_count",
                  route="/v1/tasks/{task_id}") >= 1
    assert "jarvis_http_request_duration_seconds_bucket" in text
    assert 'le="+Inf"' in text


def test_unknown_paths_do_not_create_unbounded_label_values():
    for _ in range(3):
        api.get(f"/v1/{uuid.uuid4().hex}/{uuid.uuid4().hex}")
    assert re.search(r'route="[^"]*[0-9a-f]{32}', scrape()) is None


def test_gauges_reflect_runtime_state():
    created = api.post("/v1/tasks", json={"goal": "summarise the build log"})
    assert created.status_code in (200, 201, 202)
    text = scrape()
    assert sample(text, "jarvis_up") == 1
    assert sum(float(line.rsplit(" ", 1)[1]) for line in text.splitlines()
               if line.startswith("jarvis_tasks{")) >= 1
    assert sample(text, "jarvis_task_queue_oldest_age_seconds") is not None
    assert sample(text, "jarvis_emergency_stop_active") == 0
    admin.post("/v1/emergency-stop", json={})
    try:
        assert sample(scrape(), "jarvis_emergency_stop_active") == 1
    finally:
        admin.delete("/v1/emergency-stop")
    assert sample(scrape(), "jarvis_emergency_stop_active") == 0


def test_audit_chain_gauge_reports_integrity(monkeypatch):
    monkeypatch.setattr(main, "AUDIT_VERIFY_TTL_SECONDS", 0.0)
    assert sample(scrape(), "jarvis_audit_chain_valid") == 1
    monkeypatch.setattr(main.audit_log, "verify",
                        lambda: {"valid": False, "events_checked": 3, "reason": "x"})
    assert sample(scrape(), "jarvis_audit_chain_valid") == 0


def test_trace_context_is_continued_and_new_spans_are_created():
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    reply = api.get("/health", headers={"traceparent": f"00-{trace}-00f067aa0ba902b7-01"})
    assert reply.headers["x-request-id"] == trace
    version, trace_id, span_id, flags = reply.headers["traceparent"].split("-")
    assert (version, trace_id, flags) == ("00", trace, "01")
    assert span_id != "00f067aa0ba902b7" and len(span_id) == 16


@pytest.mark.parametrize("bad", ["garbage", "00-" + "0" * 32 + "-00f067aa0ba902b7-01",
                                 "00-4bf92f3577b34da6a3ce929d0e0e4736-" + "0" * 16 + "-01",
                                 "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01"])
def test_invalid_traceparent_starts_a_fresh_trace(bad):
    reply = api.get("/health", headers={"traceparent": bad})
    trace = reply.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", trace) and trace != "0" * 32
    assert reply.headers["traceparent"].split("-")[1] == trace
    assert reply.headers["x-request-id"] != api.get("/health").headers["x-request-id"]


def test_registry_text_format_and_label_escaping():
    registry = Registry()
    registry.describe("x_total", "demo")
    registry.inc("x_total", {"route": 'a"b\nc'})
    registry.observe("lat_seconds", 0.03, {"route": "/r"})
    text = registry.render({"g": [({"k": "v"}, 2.0)]})
    assert '# HELP x_total demo' in text and "# TYPE x_total counter" in text
    assert 'x_total{route="a\\"b\\nc"} 1' in text
    assert 'lat_seconds_bucket{route="/r",le="0.025"} 0' in text
    assert 'lat_seconds_bucket{route="/r",le="0.05"} 1' in text
    assert 'lat_seconds_count{route="/r"} 1' in text
    assert 'g{k="v"} 2' in text


# ------------------------------------------------------------------ alert rules
ROOT = Path(__file__).resolve().parents[1]
METRIC = re.compile(r"\b(jarvis_[a-z0-9_]+|up)\b")
RULE_ONLY = re.compile(r"\bjarvis:[a-z0-9_:]+\b")


def load_rules():
    document = yaml.safe_load((ROOT / "ops/alerts.yml").read_text())
    return [rule for group in document["groups"] for rule in group["rules"]]


def exposed_metric_names():
    text = scrape()
    names = set(re.findall(r"^# TYPE (\S+) ", text, flags=re.M))
    # Series that only exist once something has happened, or that Prometheus derives.
    names |= {name + suffix for name in list(names) for suffix in ("_bucket", "_sum", "_count")}
    names |= {"jarvis_remote_workers", "jarvis_tasks", "up"}
    return names


def test_alert_rules_only_reference_metrics_the_core_exposes():
    api.get("/health")
    exposed = exposed_metric_names()
    recorded = {rule["record"] for rule in load_rules() if "record" in rule}
    for rule in load_rules():
        expression = RULE_ONLY.sub("", rule["expr"])
        for name in METRIC.findall(expression):
            assert name in exposed, f"{rule.get('alert') or rule.get('record')} uses unknown {name}"
        for used in RULE_ONLY.findall(rule["expr"]):
            assert used in recorded, f"unknown recording rule {used}"


def test_every_alert_has_severity_summary_and_an_existing_runbook():
    alerts = [rule for rule in load_rules() if "alert" in rule]
    assert len(alerts) >= 8
    for rule in alerts:
        assert rule["labels"]["severity"] in {"warning", "critical"}
        assert rule["annotations"]["summary"]
        assert (ROOT / rule["annotations"]["runbook"]).is_file(), rule["alert"]


def test_slo_document_names_real_series():
    text = (ROOT / "docs/SLO.md").read_text()
    exposed = exposed_metric_names() | {r["record"] for r in load_rules() if "record" in r}
    for name in set(re.findall(r"`((?:jarvis_|jarvis:)[a-z0-9_:]+)`", text)):
        assert name in exposed, name
