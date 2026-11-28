from typing import Annotated

import httpx
from fastapi import FastAPI, HTTPException, Query

from jarvis_core.config import settings
from jarvis_core.memory import MemoryCreate, SQLiteMemoryStore
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.providers import ModelRequest, OllamaProvider
from jarvis_core.schemas import TaskRecord, TaskRequest
from jarvis_core.security import ActionProposal, PermissionTier, evaluate_action
from jarvis_core.system_tools import system_health

app = FastAPI(
    title="JARVIS 2030 Core API",
    version="0.4.0",
    description="Local-first control plane with a single allowlisted read-only system tool.",
)
orchestrator = TaskOrchestrator()
memory_store = SQLiteMemoryStore(settings.memory_db_path)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "jarvis-core-api"}


@app.get("/v1/system", tags=["system"])
async def system_info() -> dict[str, str]:
    return {"name": "JARVIS 2030", "stage": "foundation", "execution": "read_only_tools_only"}


@app.post("/v1/tasks", response_model=TaskRecord, status_code=202, tags=["tasks"])
async def submit_task(request: TaskRequest) -> TaskRecord:
    return orchestrator.accept(TaskRecord(goal=request.goal))


@app.post("/v1/policy/evaluate", tags=["security"])
async def policy_evaluate(action: ActionProposal) -> dict[str, object]:
    return evaluate_action(action).model_dump()


@app.get("/v1/tools", tags=["tools"])
async def list_tools() -> dict[str, object]:
    return {
        "tools": [{
            "name": "system.health",
            "permission_tier": "T0",
            "description": "Read CPU, memory, disk and platform summary",
            "read_only": True,
        }]
    }


@app.get("/v1/tools/system.health", tags=["tools"])
async def read_system_health() -> dict[str, object]:
    decision = evaluate_action(ActionProposal(
        tool_name="system.health",
        tier=PermissionTier.OBSERVE,
        target="current-runtime",
        rationale="Read-only system health snapshot",
    ))
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    return system_health()


@app.post("/v1/models/ollama/generate", tags=["models"])
async def ollama_generate(request: ModelRequest) -> dict[str, str | bool]:
    provider = OllamaProvider(
        base_url=settings.ollama_base_url,
        model=settings.ollama_model,
    )
    try:
        response = await provider.generate(request)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Local model request timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Local model provider is unavailable") from exc
    return response.model_dump()


@app.post("/v1/memory", status_code=201, tags=["memory"])
async def create_memory(record: MemoryCreate) -> dict[str, object]:
    return memory_store.add(record)


@app.get("/v1/memory", tags=["memory"])
async def search_memory(
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, object]:
    items = memory_store.search(q, limit)
    return {"items": items, "count": len(items)}
