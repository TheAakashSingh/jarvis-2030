import json

import httpx
import pytest

from jarvis_core.planning import GeminiPlanner, RuleBasedPlanner


class Catalog:
    def describe(self):
        return [{"name": "system.health", "tier": "T0", "description": "health",
                 "input_schema": {"type": "object"}}]

    def __contains__(self, name):
        return name == "system.health"


def valid_plan():
    return {
        "goal": "x",
        "steps": [{
            "id": "s1", "description": "Read health", "tool_name": "system.health",
            "arguments": {}, "rationale": "User asked", "expected_output": "health data",
            "depends_on": [], "acceptance": [{"kind": "non_empty"}],
        }],
    }


def reply(text):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})


def test_valid_gemini_plan_is_used_and_key_is_header_only():
    seen = {}

    def handler(request):
        seen["key"] = request.headers["x-goog-api-key"]
        seen["url"] = str(request.url)
        return reply(json.dumps(valid_plan()))

    planner = GeminiPlanner(Catalog(), api_key="secret-key",
                            transport=httpx.MockTransport(handler),
                            fallback=RuleBasedPlanner(Catalog()))
    plan = planner.plan("check my system health", [])
    assert plan.planner == "gemini"
    assert plan.steps[0].tool_name == "system.health"
    assert seen["key"] == "secret-key" and "secret-key" not in seen["url"]


def test_invalid_model_output_falls_back_to_rule_based():
    planner = GeminiPlanner(Catalog(), api_key="k",
                            transport=httpx.MockTransport(lambda r: reply("not json")),
                            fallback=RuleBasedPlanner(Catalog()))
    plan = planner.plan("check my system health", [])
    assert "fallback" in plan.planner


def test_unknown_tool_from_model_is_rejected():
    bad = valid_plan()
    bad["steps"][0]["tool_name"] = "shell.exec"
    planner = GeminiPlanner(Catalog(), api_key="k",
                            transport=httpx.MockTransport(lambda r: reply(json.dumps(bad))),
                            fallback=RuleBasedPlanner(Catalog()))
    assert "fallback" in planner.plan("check my system health", []).planner


def test_key_required():
    with pytest.raises(ValueError):
        GeminiPlanner(Catalog(), api_key="")
