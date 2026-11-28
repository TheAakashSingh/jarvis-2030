import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from jarvis_core import __version__
from jarvis_core.agents import agent_catalog
from jarvis_core.approval_api import router as approval_router
from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.auth import (
    Caller,
    authenticate_login,
    require_admin_token,
    require_api_token,
    require_caller,
    session_store,
)
from jarvis_core.capabilities import build_core_registry
from jarvis_core.config import settings
from jarvis_core.conversation import (
    ChatRequest,
    ContextMessage,
    ConversationCreate,
    ConversationFull,
    ConversationNotFound,
    ConversationStore,
    assemble_context,
)
from jarvis_core.langgraph_adapter import build_supervisor_graph
from jarvis_core.limits import RequestBodyLimitMiddleware
from jarvis_core.memory import (
    EncryptionUnavailable,
    MemoryCipher,
    MemoryCreate,
    RetentionPolicy,
    build_memory_store,
)
from jarvis_core.orchestration import (
    USER_PLANNER,
    IdempotencyConflict,
    TaskOrchestrator,
)
from jarvis_core.planning import describe_plan, validate_plan
from jarvis_core.providers import ModelProvider, ModelRequest, OllamaProvider
from jarvis_core.runtime import build_planner, build_worker
from jarvis_core.schemas import (
    EmergencyStopRequest,
    PlanPreviewRequest,
    StepDecisionRequest,
    SupervisorExecutionRequest,
    TaskRecord,
    TaskRequest,
    TaskStatus,
    ToolInvokeRequest,
    WorkerClaimRequest,
    WorkerFailureRequest,
    WorkerTaskRequest,
)
from jarvis_core.security import ActionProposal, PermissionTier, evaluate_action
from jarvis_core.semantic import run_evaluation, semantic_search
from jarvis_core.sessions import SESSION_COOKIE
from jarvis_core.system_tools import system_health
from jarvis_core.taskstate import InvalidTransition, is_terminal
from jarvis_core.voice import InvalidAudio, VoiceDependencyMissing, VoiceTranscriber
from jarvis_core.webheaders import SecurityHeadersMiddleware

Principal = Annotated[str, Depends(require_api_token)]
AdminPrincipal = Annotated[str, Depends(require_admin_token)]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to serve without credentials: authentication is never optional."""
    if not settings.api_token:
        raise RuntimeError("JARVIS_API_TOKEN is required; refusing to start unauthenticated")
    if settings.local_worker_enabled:
        local_worker.start()
    await run_in_threadpool(memory_store.purge_expired)
    state.semantic_enabled = False
    if settings.semantic_retrieval:
        report = await run_in_threadpool(run_evaluation)
        state.semantic_enabled = bool(report["passed"])
        audit_log.append(
            "memory.semantic_gate", "jarvis-core", "semantic-retrieval", report
        )
    purge_task = None
    if settings.memory_purge_interval_seconds > 0:
        purge_task = asyncio.create_task(_purge_loop())
    try:
        yield
    finally:
        if purge_task is not None:
            purge_task.cancel()
        local_worker.stop()


class _RuntimeState:
    semantic_enabled = False


state = _RuntimeState()


async def _purge_loop() -> None:
    while True:
        await asyncio.sleep(settings.memory_purge_interval_seconds)
        removed = await run_in_threadpool(memory_store.purge_expired)
        if removed:
            audit_log.append(
                "memory.expired_purged", "jarvis-core", "memory-store", {"removed": removed}
            )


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
app.add_middleware(SecurityHeadersMiddleware)
app.include_router(approval_router)

audit_log = AuditLog(settings.audit_db_path)
orchestrator = TaskOrchestrator(settings.task_db_path, audit_log)
def _ttl(seconds: int) -> int | None:
    return seconds or None


memory_store = build_memory_store(
    settings.memory_db_path,
    settings.database_url,
    retention=RetentionPolicy(
        session_seconds=_ttl(settings.memory_session_ttl_seconds),
        standard_seconds=_ttl(settings.memory_standard_ttl_seconds),
        long_term_seconds=_ttl(settings.memory_long_term_ttl_seconds),
    ),
    cipher=MemoryCipher.from_key(settings.memory_encryption_key)
    if settings.memory_encryption_key
    else None,
)
voice_transcriber = VoiceTranscriber(model_size=settings.voice_model_size)
approval_store = ApprovalStore(settings.approval_db_path)
tool_registry = build_core_registry(
    memory_store,
    audit_log,
    approval_store,
    emergency_stop_path=settings.emergency_stop_path,
)
conversation_store = ConversationStore(settings.conversation_db_path)
chat_provider: ModelProvider = OllamaProvider(
    base_url=settings.ollama_base_url, model=settings.ollama_model
)
planner = build_planner(settings, tool_registry)
local_worker = build_worker(settings, orchestrator, tool_registry)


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


class LoginRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


def _session_view(principal: str, is_admin: bool, csrf_token: str | None) -> dict[str, object]:
    return {"principal": principal, "is_admin": is_admin, "csrf_token": csrf_token}


@app.post("/v1/session/login", tags=["session"])
async def session_login(
    body: LoginRequest, request: Request, response: Response
) -> dict[str, object]:
    """Exchange a bearer token for an HttpOnly session cookie and a CSRF token."""
    caller = authenticate_login(request, body.token)
    session_id, session = session_store().create(caller.principal, caller.is_admin)
    response.set_cookie(
        SESSION_COOKIE,
        session_id,
        httponly=True,
        samesite="strict",
        secure=settings.session_cookie_secure,
        max_age=settings.session_absolute_seconds,
        path="/",
    )
    audit_log.append(
        "session.created", caller.principal, "browser", {"is_admin": caller.is_admin}
    )
    return _session_view(caller.principal, caller.is_admin, session.csrf_token)


@app.get("/v1/session", tags=["session"])
async def session_info(
    request: Request, caller: Annotated[Caller, Depends(require_caller)]
) -> dict[str, object]:
    session = getattr(request.state, "session", None)
    csrf = session.csrf_token if session else None
    return _session_view(caller.principal, caller.is_admin, csrf)


@app.post("/v1/session/logout", tags=["session"])
async def session_logout(
    request: Request, response: Response, principal: Principal
) -> dict[str, object]:
    cookie = request.cookies.get(SESSION_COOKIE)
    ended = bool(cookie) and session_store().destroy(cookie or "")
    response.delete_cookie(SESSION_COOKIE, path="/")
    if ended:
        audit_log.append("session.ended", principal, "browser")
    return {"logged_out": ended}


@app.get("/v1/audit/events", tags=["security"])
async def list_audit_events(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    event_type: Annotated[str | None, Query(max_length=80)] = None,
) -> dict[str, object]:
    """Most recent audit events first."""
    items = audit_log.events(limit=limit, event_type=event_type, newest_first=True)
    return {"items": items, "count": len(items)}


@app.get("/v1/workers", tags=["workers"])
async def list_workers() -> dict[str, object]:
    """Workers seen on active leases, plus the embedded worker's state."""
    now = datetime.now(UTC)
    leased: dict[str, dict[str, object]] = {}
    for task in orchestrator.list(100):
        if task.worker_id and task.lease_expires_at and not is_terminal(task.status):
            entry = leased.setdefault(
                task.worker_id, {"worker_id": task.worker_id, "tasks": 0, "lease_expires_at": None}
            )
            entry["tasks"] = int(entry["tasks"]) + 1  # type: ignore[call-overload]
            entry["lease_expires_at"] = task.lease_expires_at.isoformat()
            entry["lease_active"] = task.lease_expires_at > now
    return {
        "embedded": {
            "enabled": settings.local_worker_enabled,
            "running": local_worker.running,
            "worker_id": settings.worker_id,
        },
        "leased": list(leased.values()),
        "emergency_stop": tool_registry.emergency_stopped,
    }


@app.get("/v1/settings", tags=["system"])
async def effective_settings() -> dict[str, object]:
    """Non-secret effective configuration for the settings screen."""
    return {
        "environment": settings.env,
        "planner": settings.planner,
        "embedded_worker": settings.local_worker_enabled,
        "model": settings.ollama_model,
        "rate_limit": {
            "requests": settings.rate_limit_requests,
            "window_seconds": settings.rate_limit_window_seconds,
        },
        "limits": {
            "json_body_bytes": settings.max_json_body_bytes,
            "audio_body_bytes": settings.max_audio_body_bytes,
        },
        "memory": {
            "session_ttl_seconds": settings.memory_session_ttl_seconds,
            "standard_ttl_seconds": settings.memory_standard_ttl_seconds,
            "long_term_ttl_seconds": settings.memory_long_term_ttl_seconds,
            "encryption_configured": bool(settings.memory_encryption_key),
            "semantic_retrieval": state.semantic_enabled,
        },
        "session": {
            "idle_seconds": settings.session_idle_seconds,
            "absolute_seconds": settings.session_absolute_seconds,
            "secure_cookie": settings.session_cookie_secure,
        },
        "emergency_stop_active": tool_registry.emergency_stopped,
    }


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
    supplied_plan = None
    if request.plan is not None:
        supplied_plan = request.plan.model_copy(update={"planner": USER_PLANNER})
        problems = validate_plan(supplied_plan, tool_registry, request.max_steps)
        if problems or not supplied_plan.steps:
            raise HTTPException(
                status_code=422,
                detail={"plan_problems": problems or ["The plan has no steps"]},
            )
    try:
        return orchestrator.accept(
            TaskRecord(
                goal=request.goal,
                constraints=request.constraints,
                idempotency_key=request.idempotency_key,
                deadline_at=request.deadline_at,
                max_runtime_seconds=request.max_runtime_seconds,
                max_steps=request.max_steps,
                max_recoveries=request.max_recoveries,
            ),
            actor=principal,
            plan=supplied_plan,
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
    if tool_registry.emergency_stopped:
        raise HTTPException(
            status_code=409,
            detail="Emergency stop active: stop work and let the lease expire",
        )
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
    status: TaskStatus | None = None,
) -> dict[str, object]:
    tasks = orchestrator.list(limit, status)
    return {"items": tasks, "count": len(tasks)}


@app.get("/v1/tasks/{task_id}", response_model=TaskRecord, tags=["tasks"])
async def get_task(task_id: UUID) -> TaskRecord:
    task = orchestrator.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def _require_task(task_id: UUID) -> TaskRecord:
    task = orchestrator.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/v1/plans/preview", tags=["tasks"])
async def preview_plan(request: PlanPreviewRequest) -> dict[str, object]:
    """Plan without creating a task or executing anything."""
    plan = await run_in_threadpool(planner.plan, request.goal, request.constraints)
    return describe_plan(plan, tool_registry)


@app.get("/v1/tasks/{task_id}/plan", tags=["tasks"])
async def get_task_plan(task_id: UUID) -> dict[str, object]:
    task = _require_task(task_id)
    plan = orchestrator.get_plan(task_id)
    return {
        "task_id": str(task.id),
        "status": task.status,
        "plan": describe_plan(plan, tool_registry) if plan else None,
        "steps": orchestrator.steps(task_id),
        "result": orchestrator.result(task_id),
    }


@app.get("/v1/tasks/{task_id}/events", tags=["tasks"])
async def get_task_events(
    task_id: UUID,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> dict[str, object]:
    _require_task(task_id)
    events = orchestrator.events(task_id, after, limit)
    return {"items": events, "count": len(events)}


@app.get("/v1/tasks/{task_id}/stream", tags=["tasks"])
async def stream_task_events(
    task_id: UUID, request: Request, after: Annotated[int, Query(ge=0)] = 0
) -> StreamingResponse:
    """Server-sent events with live task progress; ends when the task is terminal."""
    _require_task(task_id)

    async def generate() -> AsyncIterator[str]:
        cursor = after
        idle_ticks = 0
        while idle_ticks < 600 and not await request.is_disconnected():
            events = await run_in_threadpool(orchestrator.events, task_id, cursor, 100)
            for event in events:
                cursor = int(event["sequence"])  # type: ignore[call-overload]
                yield f"id: {cursor}\nevent: task\ndata: {json.dumps(event)}\n\n"
            task = await run_in_threadpool(orchestrator.get, task_id)
            if task is None or (not events and is_terminal(task.status)):
                yield "event: end\ndata: {}\n\n"
                return
            idle_ticks = 0 if events else idle_ticks + 1
            await asyncio.sleep(0.5)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _pending_action(task: TaskRecord) -> tuple[str, ActionProposal]:
    if task.status != TaskStatus.AWAITING_APPROVAL or not task.pending_step:
        raise HTTPException(status_code=409, detail="Task is not waiting for approval")
    plan = orchestrator.get_plan(task.id)
    candidates = plan.steps if plan else []
    step = next((item for item in candidates if item.id == task.pending_step), None)
    spec = tool_registry.spec(step.tool_name) if step else None
    if step is None or spec is None:
        raise HTTPException(status_code=409, detail="Pending step is no longer executable")
    return step.id, ActionProposal(
        tool_name=step.tool_name, tier=spec.tier, target=step.target,
        rationale=step.rationale, arguments=step.arguments,
    )


@app.get("/v1/tasks/{task_id}/pending-approval", tags=["tasks"])
async def get_pending_approval(task_id: UUID) -> dict[str, object]:
    """Exactly what an approval would authorise; nothing else can be approved."""
    step_id, action = _pending_action(_require_task(task_id))
    return {"task_id": str(task_id), "step_id": step_id, "action": action.model_dump(mode="json")}


@app.post("/v1/tasks/{task_id}/steps/{step_id}/approve", tags=["tasks"])
async def approve_task_step(
    task_id: UUID, step_id: str, principal: AdminPrincipal,
    decision: StepDecisionRequest | None = None,
) -> dict[str, object]:
    """Admin approves the exact stored action of the pending step (one time, expiring)."""
    task = _require_task(task_id)
    pending_step, action = _pending_action(task)
    if pending_step != step_id:
        raise HTTPException(status_code=409, detail="Task is waiting on a different step")
    record = approval_store.issue(action, approved_by=principal, ttl_seconds=900)
    audit_log.append(
        "approval.issued", principal, str(record.id),
        {
            "action_digest": record.action_digest, "task_id": str(task_id), "step_id": step_id,
            "reason": decision.reason if decision else None,
            "expires_at": record.expires_at.isoformat(),
        },
    )
    try:
        updated = orchestrator.approve_step(task_id, step_id, record.id, principal)
    except (PermissionError, KeyError, InvalidTransition) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"task": updated, "approval_id": str(record.id)}


@app.post("/v1/tasks/{task_id}/steps/{step_id}/reject", tags=["tasks"])
async def reject_task_step(
    task_id: UUID, step_id: str, principal: AdminPrincipal,
    decision: StepDecisionRequest | None = None,
) -> TaskRecord:
    _require_task(task_id)
    try:
        return orchestrator.reject_step(
            task_id, step_id, principal, decision.reason if decision else None
        )
    except (PermissionError, KeyError, InvalidTransition) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/v1/tasks/{task_id}/requeue", tags=["tasks"])
async def requeue_task(task_id: UUID, principal: AdminPrincipal) -> TaskRecord:
    """Operator decision on a dead-lettered task: run it again with a fresh budget."""
    _require_task(task_id)
    try:
        return orchestrator.requeue(task_id, principal)
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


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


def _conversation_or_404(conversation_id: str, principal: str) -> dict[str, object]:
    try:
        return conversation_store.get(conversation_id, principal)
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc


@app.get("/v1/models/health", tags=["models"])
async def model_health() -> dict[str, object]:
    return await chat_provider.health()


@app.post("/v1/conversations", status_code=201, tags=["conversations"])
async def create_conversation(
    request: ConversationCreate, principal: Principal
) -> dict[str, object]:
    created = conversation_store.create(principal, request.title)
    audit_log.append("conversation.created", principal, str(created["id"]))
    return created


@app.get("/v1/conversations", tags=["conversations"])
async def list_conversations(principal: Principal) -> dict[str, object]:
    items = conversation_store.list(principal)
    return {"items": items, "count": len(items)}


@app.get("/v1/conversations/{conversation_id}", tags=["conversations"])
async def get_conversation(conversation_id: str, principal: Principal) -> dict[str, object]:
    conversation = _conversation_or_404(conversation_id, principal)
    messages = conversation_store.messages(conversation_id, principal)
    return {**conversation, "messages": messages}


@app.delete("/v1/conversations/{conversation_id}", tags=["conversations"])
async def delete_conversation(conversation_id: str, principal: Principal) -> dict[str, object]:
    _conversation_or_404(conversation_id, principal)
    conversation_store.delete(conversation_id, principal)
    audit_log.append("conversation.deleted", principal, conversation_id)
    return {"deleted": True, "id": conversation_id}


@app.post("/v1/conversations/{conversation_id}/messages", status_code=201, tags=["conversations"])
async def add_context_message(
    conversation_id: str, message: ContextMessage, principal: Principal
) -> dict[str, object]:
    """Attach labelled context (fact, assumption, tool observation, model suggestion)."""
    _conversation_or_404(conversation_id, principal)
    try:
        saved = conversation_store.add_message(
            conversation_id, principal, "user" if message.kind == "user" else "context",
            message.kind, message.source, message.content,
        )
    except ConversationFull as exc:
        raise HTTPException(status_code=409, detail="Conversation is full; clear it") from exc
    audit_log.append(
        "conversation.context_added", principal, conversation_id,
        {"kind": message.kind, "source": message.source},
    )
    return saved


@app.get("/v1/conversations/{conversation_id}/context", tags=["conversations"])
async def inspect_context(conversation_id: str, principal: Principal) -> dict[str, object]:
    """Show exactly what the model would receive; there is no hidden context."""
    _conversation_or_404(conversation_id, principal)
    messages = conversation_store.messages(conversation_id, principal)
    return assemble_context(messages, settings.chat_max_context_chars)


@app.delete("/v1/conversations/{conversation_id}/messages", tags=["conversations"])
async def clear_context(conversation_id: str, principal: Principal) -> dict[str, object]:
    _conversation_or_404(conversation_id, principal)
    removed = conversation_store.clear(conversation_id, principal)
    audit_log.append("conversation.cleared", principal, conversation_id, {"removed": removed})
    return {"cleared": True, "removed": removed}


def _sse(event: str, payload: object) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@app.post("/v1/conversations/{conversation_id}/chat/stream", tags=["conversations"])
async def chat_stream(
    conversation_id: str, chat: ChatRequest, request: Request, principal: Principal
) -> StreamingResponse:
    """Stream a model reply as server-sent events: ``token`` ... ``done`` or ``error``."""
    _conversation_or_404(conversation_id, principal)
    try:
        user_message = conversation_store.add_message(
            conversation_id, principal, "user", "user", principal, chat.message
        )
    except ConversationFull as exc:
        raise HTTPException(status_code=409, detail="Conversation is full; clear it") from exc
    context = assemble_context(
        conversation_store.messages(conversation_id, principal), settings.chat_max_context_chars
    )
    model_request = ModelRequest(
        prompt=context["prompt"], system=context["system"],
        model=chat.model, temperature=chat.temperature,
    )
    audit_log.append(
        "chat.requested", principal, conversation_id,
        {"message_id": user_message["id"], "context_characters": context["characters"],
         "dropped": len(context["dropped_message_ids"])},
    )

    async def generate() -> AsyncIterator[str]:
        parts: list[str] = []
        size = 0
        yield _sse("start", {"message_id": user_message["id"]})
        try:
            async for chunk in chat_provider.stream(model_request):
                if await request.is_disconnected():
                    return
                size += len(chunk)
                if size > settings.chat_max_response_chars:
                    yield _sse("error", {"detail": "Response exceeded the size limit"})
                    return
                parts.append(chunk)
                yield _sse("token", {"text": chunk})
        except httpx.TimeoutException:
            yield _sse("error", {"detail": "Local model request timed out"})
            return
        except httpx.HTTPError:
            yield _sse("error", {"detail": "Local model provider is unavailable"})
            return
        reply = "".join(parts).strip()
        if reply:
            saved = conversation_store.add_message(
                conversation_id, principal, "assistant", "model_suggestion", "model", reply
            )
            yield _sse("done", {"message_id": saved["id"], "characters": len(reply)})
        else:
            yield _sse("error", {"detail": "Model returned no text"})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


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
    # Origin and actor are set by the server; clients cannot forge them.
    stamped = record.model_copy(
        update={"provenance": {**record.provenance, "origin": "api", "actor": principal}}
    )
    try:
        saved = memory_store.add(stamped)
    except EncryptionUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit_log.append(
        "memory.created",
        principal,
        str(saved["id"]),
        {"kind": record.kind, "source": record.source, "retention": record.retention,
         "sensitive": record.sensitive},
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


@app.post("/v1/memory/purge", tags=["memory"])
async def purge_memory(principal: AdminPrincipal) -> dict[str, object]:
    removed = await run_in_threadpool(memory_store.purge_expired)
    audit_log.append("memory.expired_purged", principal, "memory-store", {"removed": removed})
    return {"purged": removed}


@app.get("/v1/memory/semantic", tags=["memory"])
async def semantic_memory(
    q: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> dict[str, object]:
    if not state.semantic_enabled:
        raise HTTPException(
            status_code=409,
            detail="Semantic retrieval is disabled (flag off or evaluation gate not passed)",
        )
    items = await run_in_threadpool(semantic_search, memory_store, q, None, limit)
    return {"items": items, "count": len(items)}


@app.get("/v1/memory/{memory_id}/reveal", tags=["memory"])
async def reveal_memory(memory_id: int, principal: AdminPrincipal) -> dict[str, object]:
    """Decrypt one record. Admin only and always audited."""
    try:
        record = memory_store.reveal(memory_id)
    except EncryptionUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="Memory record not found")
    audit_log.append(
        "memory.revealed", principal, str(memory_id), {"sensitive": record["sensitive"]}
    )
    return record


@app.get("/v1/memory/{memory_id}/verify-deleted", tags=["memory"])
async def verify_memory_deleted(memory_id: int) -> dict[str, object]:
    return memory_store.verify_deleted(memory_id)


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
