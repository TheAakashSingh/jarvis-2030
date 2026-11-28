"""HTTP-level task runtime flow: plan, approve, execute, stream, recover."""
import json
import time

import pytest
from auth_helpers import ADMIN_HEADERS, ADMIN_PRINCIPAL, API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core import main
from jarvis_core.config import settings
from jarvis_core.main import app

api = TestClient(app, headers=API_HEADERS)
admin = TestClient(app, headers=ADMIN_HEADERS)

WRITE_PLAN = {
    "goal": "Save a note",
    "steps": [
        {
            "id": "save",
            "description": "Write the note",
            "tool_name": "memory.write",
            "arguments": {"content": "api-flow-note", "source": "task"},
            "rationale": "User asked to remember this",
            "expected_output": "stored record",
            "acceptance": [{"kind": "has_key", "key": "id"}],
            "max_attempts": 1,
        }
    ],
}


@pytest.fixture(autouse=True)
def _no_leftover_open_tasks():
    """Other test modules leave queued tasks behind; keep this module's worker runs isolated."""
    for status in ("accepted", "planning", "ready", "running", "verifying", "awaiting_approval"):
        listing = api.get("/v1/tasks", params={"status": status, "limit": 100})
        for item in listing.json().get("items", []):
            api.post(f"/v1/tasks/{item['id']}/cancel")
    yield


def run_worker_once(task_id=None):
    """Run the worker until it has processed ``task_id`` (or one task if none given)."""
    for _ in range(25):
        record = main.local_worker.runner.run_next()
        if record is None or task_id is None or str(record.id) == str(task_id):
            return record
    raise AssertionError("target task never reached by the worker")


def test_plan_preview_shows_tiers_and_makes_no_task():
    before = api.get("/v1/tasks").json()["count"]
    preview = api.post(
        "/v1/plans/preview", json={"goal": "remember that the demo is Friday"}
    ).json()
    assert preview["requires_approval"] is True and preview["problems"] == []
    assert preview["steps"][0]["permission_tier"] == "T1"
    unsupported = api.post("/v1/plans/preview", json={"goal": "book a flight"}).json()
    assert unsupported["steps"] == []
    assert "No registered capability" in unsupported["unsupported_reason"]
    assert api.get("/v1/tasks").json()["count"] == before


def test_full_http_flow_with_exact_approval_and_verified_result():
    created = api.post("/v1/tasks", json={"goal": "Save a note", "plan": WRITE_PLAN})
    assert created.status_code == 202
    task_id = created.json()["id"]

    assert run_worker_once(task_id).status == "awaiting_approval"
    pending = api.get(f"/v1/tasks/{task_id}/pending-approval").json()
    assert pending["step_id"] == "save"
    assert pending["action"]["tool_name"] == "memory.write"
    assert pending["action"]["arguments"]["content"] == "api-flow-note"

    # The general API token can inspect but not approve.
    path = f"/v1/tasks/{task_id}/steps/save"
    assert api.post(f"{path}/approve").status_code == 403
    assert admin.post(f"/v1/tasks/{task_id}/steps/other/approve").status_code == 409

    approved = admin.post(f"{path}/approve", json={"reason": "looks right"})
    assert approved.status_code == 200
    assert approved.json()["task"]["status"] == "ready"
    assert admin.post(f"{path}/approve").status_code == 409  # not waiting any more

    assert run_worker_once(task_id).status == "succeeded"
    detail = api.get(f"/v1/tasks/{task_id}/plan").json()
    assert detail["status"] == "succeeded"
    assert detail["steps"][0]["evidence"]["approval_id"] == approved.json()["approval_id"]
    assert detail["result"]["steps_succeeded"] == 1
    assert api.get("/v1/memory", params={"q": "api-flow-note"}).json()["count"] == 1

    events = api.get(f"/v1/tasks/{task_id}/events").json()["items"]
    types = [event["event_type"] for event in events]
    assert types[0] == "task.accepted" and types[-1] == "task.succeeded"
    later = api.get(f"/v1/tasks/{task_id}/events", params={"after": events[1]["sequence"]})
    assert later.json()["count"] == len(events) - 2

    issued = [
        e for e in main.audit_log.events(limit=1000, event_type="approval.issued")
        if e["details"].get("task_id") == task_id
    ]
    assert issued and issued[0]["actor"] == ADMIN_PRINCIPAL
    assert main.audit_log.verify()["valid"] is True


def test_reject_requeue_and_status_filter():
    created = api.post("/v1/tasks", json={"goal": "Save a note", "plan": WRITE_PLAN}).json()
    task_id = created["id"]
    run_worker_once(task_id)
    assert api.post(f"/v1/tasks/{task_id}/steps/save/reject").status_code == 403
    rejected = admin.post(f"/v1/tasks/{task_id}/steps/save/reject", json={"reason": "no"})
    assert rejected.json()["status"] == "cancelled"
    assert admin.post(f"/v1/tasks/{task_id}/requeue").status_code == 409  # cancelled is final

    unsupported = api.post("/v1/tasks", json={"goal": "book a flight to Goa"}).json()
    run_worker_once(unsupported["id"])
    attention = api.get("/v1/tasks", params={"status": "requires_attention"}).json()
    assert unsupported["id"] in {item["id"] for item in attention["items"]}
    requeued = admin.post(f"/v1/tasks/{unsupported['id']}/requeue")
    assert requeued.status_code == 200 and requeued.json()["status"] == "ready"
    assert api.post(f"/v1/tasks/{unsupported['id']}/requeue").status_code == 403
    assert api.get("/v1/tasks", params={"status": "bogus"}).status_code == 422
    api.post(f"/v1/tasks/{unsupported['id']}/cancel")


def test_invalid_explicit_plans_are_rejected_at_intake():
    bad_tool = json.loads(json.dumps(WRITE_PLAN))
    bad_tool["steps"][0]["tool_name"] = "shell.exec"
    response = api.post("/v1/tasks", json={"goal": "x", "plan": bad_tool})
    assert response.status_code == 422
    assert "unknown tool" in str(response.json()["detail"])

    no_checks = json.loads(json.dumps(WRITE_PLAN))
    no_checks["steps"][0]["acceptance"] = []
    assert api.post("/v1/tasks", json={"goal": "x", "plan": no_checks}).status_code == 422

    empty = {"goal": "x", "steps": []}
    assert api.post("/v1/tasks", json={"goal": "x", "plan": empty}).status_code == 422

    too_long = json.loads(json.dumps(WRITE_PLAN))
    too_long["steps"].append({**too_long["steps"][0], "id": "second"})
    over_budget = api.post("/v1/tasks", json={"goal": "x", "plan": too_long, "max_steps": 1})
    assert over_budget.status_code == 422


def test_task_stream_emits_events_then_ends():
    created = api.post("/v1/tasks", json={"goal": "check system health"}).json()
    run_worker_once(created["id"])
    with api.stream("GET", f"/v1/tasks/{created['id']}/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    assert "event: task" in body and "task.succeeded" in body
    assert body.rstrip().endswith("event: end\ndata: {}")
    assert api.get(f"/v1/tasks/{__import__('uuid').uuid4()}/stream").status_code == 404


def test_worker_heartbeat_is_refused_while_the_emergency_stop_is_active():
    created = api.post("/v1/tasks", json={"goal": "Remote worker task"}).json()
    claimed = admin.post("/v1/worker/claim", json={"worker_id": "remote-1"}).json()
    assert claimed["id"] == created["id"]
    admin.post("/v1/emergency-stop", json={"reason": "drill"})
    try:
        stopped = admin.post(
            f"/v1/worker/{created['id']}/heartbeat", json={"worker_id": "remote-1"}
        )
        assert stopped.status_code == 409 and "Emergency stop" in stopped.json()["detail"]
    finally:
        admin.delete("/v1/emergency-stop")
    ok = admin.post(f"/v1/worker/{created['id']}/heartbeat", json={"worker_id": "remote-1"})
    assert ok.status_code == 200
    api.post(f"/v1/tasks/{created['id']}/cancel")


def test_embedded_worker_processes_tasks_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "local_worker_enabled", True)
    with TestClient(app, headers=API_HEADERS) as client:
        assert main.local_worker.running
        created = client.post("/v1/tasks", json={"goal": "check system health"}).json()
        deadline = time.time() + 15
        status = ""
        while time.time() < deadline:
            status = client.get(f"/v1/tasks/{created['id']}").json()["status"]
            if status == "succeeded":
                break
            time.sleep(0.2)
        assert status == "succeeded"
    assert not main.local_worker.running
