from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from jarvis_core import __version__
from jarvis_core.agents import agent_catalog
from jarvis_core.approval_api import router as approval_router
from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.auth import require_admin_token, require_api_token
from jarvis_core.capabilities import build_core_registry
from jarvis_core.config import settings
from jarvis_core.langgraph_adapter import build_supervisor_graph
from jarvis_core.limits import RequestBodyLimitMiddleware
from jarvis_core.memory import MemoryCreate, build_memory_store
from jarvis_core.orchestration import IdempotencyConflict, TaskOrchestrator
from jarvis_core.providers import ModelRequest, OllamaProvider
from jarvis_core.schemas import (
    EmergencyStopRequest,
    SupervisorExecutionRequest,
    TaskRecord,
    TaskRequest,
    ToolInvokeRequest,
    WorkerClaimRequest,
    WorkerFailureRequest,
    WorkerTaskRequest,
)
from jarvis_core.security import ActionProposal, PermissionTier, evaluate_action
from jarvis_core.system_tools import system_health
from jarvis_core.voice import InvalidAudio, VoiceDependencyMissing, VoiceTranscriber

Principal = Annotated[str, Depends(require_api_token)]
AdminPrincipal = Annotated[str, Depends(require_admin_token)]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to serve without credentials: authentication is never optional."""
    if not settings.api_token:
        raise RuntimeError("JARVIS_API_TOKEN is required; refusing to start unauthenticated")
    yield


app = FastAPI(
    title="JARVIS 2030 Core API",
    version=__version__,
    description=(
        "JARVIS control plane with mandatory authenticated API access, durable task "
        "intake, hash-chained audit and policy-gated capabilities."
    ),
    lifespan=lifespan,
    # Interactive docs and the schema are only exposed in development.
    docs_url="/docs" if settings.env == "development" else None,
    redoc_url="/redoc" if settings.env == "development" else None,
    openapi_url="/openapi.json" if settings.env == "development" else None,
    # Protected by default: only auth.PUBLIC_ROUTE_PATHS are exempt.
    dependencies=[Depends(require_api_token)],
)


def _body_limit_for_path(path: str) -> int:
    if path == "/v1/voice/transcribe":
        return settings.max_audio_body_bytes
    return settings.max_json_body_bytes


app.add_middleware(RequestBodyLimitMiddleware, limit_for_path=_body_limit_for_path)
app.include_router(approval_router)

audit_log = AuditLog(settings.audit_db_path)
orchestrator = TaskOrchestrator(settings.task_db_path, audit_log)
memory_store = build_memory_store(settings.memory_db_path, settings.database_url)
voice_transcriber = VoiceTranscriber(model_size=settings.voice_model_size)
approval_store = ApprovalStore(settings.approval_db_path)
tool_registry = build_core_registry(
    memory_store,
    audit_log,
    approval_store,
    emergency_stop_path=settings.emergency_stop_path,
)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "jarvis-core-api"}


@app.get("/v1/system", tags=["system"])
async def system_info() -> dict[str, str]:
    return {
        "name": "JARVIS 2030",
        "stage": "authenticated-control-plane",
        "execution": "policy_gated_read_only_tools",
    }


@app.post("/v1/voice/transcribe", tags=["voice"])
async def transcribe_voice(request: Request, principal: Principal) -> dict[str, object]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if content_type not in {"audio/wav", "audio/x-wav"}:
        raise HTTPException(status_code=415, detail="Send audio as audio/wav")
    payload = await request.body()
    if not payload:
        raise HTTPException(status_code=400, detail="Audio body is empty")
    if len(payload) > settings.max_audio_body_bytes:
        raise HTTPException(status_code=413, detail="WAV payload is too large")

    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile(suffix=".wav", delete=False) as temporary_file:
            temporary_file.write(payload)
            temporary_path = Path(temporary_file.name)
        result = await run_in_threadpool(voice_transcriber.transcribe_file, temporary_path)
    except VoiceDependencyMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except InvalidAudio as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    audit_log.append(
        "voice.transcribed",
        principal,
        "speech-input",
        {"language": result["language"], "text_length": len(result["text"])},
    )
    return result


@app.get("/v1/audit/verify", tags=["security"])
async def verify_audit_log() -> dict[str, object]:
    return audit_log.verify()


@app.get("/v1/emergency-stop", tags=["security"])
async def emergency_stop_status(
    principal: AdminPrincipal,
) -> dict[str, object]:
    return {"active": tool_registry.emergency_stopped, "principal": principal}


@app.post("/v1/emergency-stop", tags=["security"])
async def activate_emergency_stop(
    principal: AdminPrincipal, request: EmergencyStopRequest | None = None
) -> dict[str, object]:
    tool_registry.set_emergency_stop(True, principal, request.reason if request else None)
    return {"active": True}


@app.delete("/v1/emergency-stop", tags=["security"])
async def release_emergency_stop(
    principal: AdminPrincipal, request: EmergencyStopRequest | None = None
) -> dict[str, object]:
    tool_registry.set_emergency_stop(False, principal, request.reason if request else None)
    return {"active": tool_registry.emergency_stopped}


@app.get("/v1/agents", tags=["agents"])
async def list_agents() -> dict[str, object]:
    return {"agents": agent_catalog()}


@app.post("/v1/tasks", response_model=TaskRecord, status_code=202, tags=["tasks"])
async def submit_task(request: TaskRequest, principal: Principal) -> TaskRecord:
    try:
        return orchestrator.accept(
            TaskRecord(
                goal=request.goal,
                constraints=request.constraints,
                idempotency_key=request.idempotency_key,
                deadline_at=request.deadline_at,
                max_runtime_seconds=request.max_runtime_seconds,
                max_steps=request.max_steps,
            ),
            actor=principal,
        )
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/v1/worker/claim", response_model=TaskRecord | None, tags=["workers"])
async def worker_claim(
    request: WorkerClaimRequest,
    principal: AdminPrincipal,
) -> TaskRecord | None:
    # Emergency stop halts dispatch: queued work stays queued (intake and cancel remain
    # allowed because tasks are inert records) and no worker receives a lease.
    if tool_registry.emergency_stopped:
        return None
    return orchestrator.claim_next(request.worker_id, request.lease_seconds, actor=principal)


@app.post("/v1/worker/{task_id}/heartbeat", response_model=TaskRecord, tags=["workers"])
async def worker_heartbeat(
    task_id: UUID,
    request: WorkerTaskRequest,
    principal: AdminPrincipal,
) -> TaskRecord:
    try:
        return orchestrator.heartbeat(
            task_id, request.worker_id, request.lease_seconds, actor=principal
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/v1/worker/{task_id}/complete", response_model=TaskRecord, tags=["workers"])
async def worker_complete(
    task_id: UUID,
    request: WorkerTaskRequest,
    principal: AdminPrincipal,
) -> TaskRecord:
    try:
        return orchestrator.finish(task_id, request.worker_id, succeeded=True, actor=principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/v1/worker/{task_id}/fail", response_model=TaskRecord, tags=["workers"])
async def worker_fail(
    task_id: UUID,
    request: WorkerFailureRequest,
    principal: AdminPrincipal,
) -> TaskRecord:
    try:
        return orchestrator.finish(
            task_id, request.worker_id, succeeded=False, error_code=request.error_code,
            actor=principal,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/v1/tasks", tags=["tasks"])
async def list_tasks(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    tasks = orchestrator.list(limit)
    return {"items": tasks, "count": len(tasks)}


@app.get("/v1/tasks/{task_id}", response_model=TaskRecord, tags=["tasks"])
async def get_task(task_id: UUID) -> TaskRecord:
    task = orchestrator.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/v1/tasks/{task_id}/cancel", response_model=TaskRecord, tags=["tasks"])
async def cancel_task(task_id: UUID, principal: Principal) -> TaskRecord:
    task = orchestrator.cancel(task_id, actor=principal)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/v1/policy/evaluate", tags=["security"])
async def policy_evaluate(action: ActionProposal) -> dict[str, object]:
    return evaluate_action(action).model_dump()


@app.get("/v1/tools", tags=["tools"])
async def list_tools() -> dict[str, object]:
    return {"tools": tool_registry.describe()}


@app.get("/v1/tools/system.health", tags=["tools"])
async def read_system_health() -> dict[str, object]:
    decision = evaluate_action(
        ActionProposal(
            tool_name="system.health",
            tier=PermissionTier.OBSERVE,
            target="current-runtime",
            rationale="Read-only system health snapshot",
        )
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    return system_health()


@app.post("/v1/tools/{tool_name}/invoke", tags=["tools"])
async def invoke_tool(
    tool_name: str, request: ToolInvokeRequest, principal: Principal
) -> dict[str, object]:
    try:
        return tool_registry.invoke(
            tool_name,
            request.arguments,
            approval_id=request.approval_id,
            target=request.target,
            rationale=request.rationale,
            actor=principal,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/v1/supervisor/execute", tags=["agents"])
async def supervisor_execute(
    request: SupervisorExecutionRequest, principal: Principal
) -> dict[str, object]:
    try:
        graph = build_supervisor_graph(tool_registry)
        result = graph.invoke(
            {
                "tool_name": request.tool_name,
                "arguments": request.arguments,
                "actor": principal,
            }
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return result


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
async def create_memory(record: MemoryCreate, principal: Principal) -> dict[str, object]:
    saved = memory_store.add(record)
    audit_log.append(
        "memory.created",
        principal,
        str(saved["id"]),
        {"kind": record.kind, "source": record.source, "retention": record.retention},
    )
    return saved


@app.get("/v1/memory/export", tags=["memory"])
async def export_memory(
    principal: Principal,
    limit: Annotated[int, Query(ge=1, le=10000)] = 1000,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, object]:
    items = memory_store.export_all(limit=limit, offset=offset)
    audit_log.append(
        "memory.exported", principal,
        "memory-store", {"count": len(items), "limit": limit, "offset": offset},
    )
    return {"items": items, "count": len(items), "limit": limit, "offset": offset}


@app.delete("/v1/memory/{memory_id}", tags=["memory"])
async def delete_memory(memory_id: int, principal: Principal) -> dict[str, object]:
    if not memory_store.delete(memory_id):
        raise HTTPException(status_code=404, detail="Memory record not found")
    audit_log.append(
        "memory.deleted", principal, str(memory_id)
    )
    return {"deleted": True, "id": memory_id}


@app.get("/v1/memory", tags=["memory"])
async def search_memory(
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, object]:
    items = memory_store.search(q, limit)
    return {"items": items, "count": len(items)}


web_directory = Path.cwd() / "apps" / "web"
if web_directory.is_dir():
    app.mount("/", StaticFiles(directory=str(web_directory), html=True), name="web")
