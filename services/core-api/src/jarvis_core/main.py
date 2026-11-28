import asyncio
import base64
import json
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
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
from jarvis_core.desktop import DesktopController, default_backend
from jarvis_core.envelopes import load_or_create_private_key
from jarvis_core.evidence import EvidenceError
from jarvis_core.langgraph_adapter import build_supervisor_graph
from jarvis_core.limits import RequestBodyLimitMiddleware
from jarvis_core.memory import (
    EncryptionUnavailable,
    MemoryCipher,
    MemoryCreate,
    RetentionPolicy,
    build_memory_store,
)
from jarvis_core.metrics import (
    REGISTRY,
    TraceMetricsMiddleware,
    gauge,
    install_log_correlation,
)
from jarvis_core.orchestration import (
    USER_PLANNER,
    IdempotencyConflict,
    TaskOrchestrator,
)
from jarvis_core.planning import describe_plan, validate_plan
from jarvis_core.providers import (
    GeminiProvider,
    ModelProvider,
    ModelRequest,
    OllamaProvider,
)
from jarvis_core.registry_factory import build_registry
from jarvis_core.remote_api import RemoteServer, build_remote_app
from jarvis_core.remote_workers import RemoteDispatcher, WorkerRegistry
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
from jarvis_core.tts import (
    PlaybackCoordinator,
    TtsEngine,
    TtsUnavailable,
    build_tts_engine,
    synthesize_stream,
)
from jarvis_core.voice import InvalidAudio, VoiceDependencyMissing, VoiceTranscriber
from jarvis_core.voice_session import VoiceSessionError, VoiceSessionManager
from jarvis_core.wakeword import WakeWordUnavailable, build_wake_detector
from jarvis_core.webheaders import SecurityHeadersMiddleware
from jarvis_core.worker_tools import build_evidence_store, sandbox_status

Principal = Annotated[str, Depends(require_api_token)]
AdminPrincipal = Annotated[str, Depends(require_admin_token)]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to serve without credentials: authentication is never optional."""
    if not settings.api_token:
        raise RuntimeError("JARVIS_API_TOKEN is required; refusing to start unauthenticated")
    if settings.local_worker_enabled:
        local_worker.start()
    if remote_server is not None:
        await run_in_threadpool(remote_server.start)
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
        if remote_server is not None:
            await run_in_threadpool(remote_server.stop)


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
    if path.startswith("/v1/voice/sessions/") and path.endswith("/audio"):
        return settings.voice_max_chunk_bytes
    return settings.max_json_body_bytes


app.add_middleware(RequestBodyLimitMiddleware, limit_for_path=_body_limit_for_path)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TraceMetricsMiddleware)  # outermost: measures everything, incl. 401/413/429
install_log_correlation()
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
desktop_controller = (
    DesktopController(
        default_backend(), audit_log, build_evidence_store(settings),
        max_grant_seconds=settings.desktop_max_grant_seconds,
        max_actions_per_minute=settings.desktop_max_actions_per_minute,
    )
    if settings.desktop_enabled
    else None
)
tool_registry = build_registry(
    settings, memory_store, audit_log, approval_store, desktop=desktop_controller
)
conversation_store = ConversationStore(settings.conversation_db_path)
chat_provider: ModelProvider = (
    GeminiProvider(settings.gemini_api_key or "", settings.gemini_model)
    if settings.model_provider == "gemini"
    else OllamaProvider(base_url=settings.ollama_base_url, model=settings.ollama_model)
)
playback = PlaybackCoordinator()
voice_sessions = VoiceSessionManager(
    voice_transcriber,
    playback,
    wake_detector_factory=(
        (
            lambda: build_wake_detector(
                settings.voice_wake_word_model, settings.voice_wake_word_threshold
            )
        )
        if settings.voice_wake_word_enabled
        else None
    ),
    max_sessions_per_principal=settings.voice_max_sessions_per_principal,
    max_utterance_seconds=settings.voice_max_utterance_seconds,
    idle_timeout_seconds=settings.voice_idle_timeout_seconds,
    partial_interval_seconds=settings.voice_partial_interval_seconds,
    max_chunk_bytes=settings.voice_max_chunk_bytes,
)
_tts_cache: dict[str, TtsEngine | None] = {}
_tts_lock = threading.Lock()
planner = build_planner(settings, tool_registry)
local_worker = build_worker(settings, orchestrator, tool_registry)

remote_dispatcher: RemoteDispatcher | None = None
remote_server: RemoteServer | None = None
if settings.remote_workers_enabled:
    assert settings.remote_tls_cert and settings.remote_tls_key and settings.remote_client_ca
    remote_dispatcher = RemoteDispatcher(
        orchestrator,
        WorkerRegistry(settings.remote_db_path),
        load_or_create_private_key(settings.remote_signing_key_path),
        audit_log,
        emergency_stopped=lambda: tool_registry.emergency_stopped,
        stale_seconds=settings.remote_stale_seconds,
    )
    tool_registry.add_emergency_stop_hook(remote_dispatcher.emergency_stop)
    remote_server = RemoteServer(
        build_remote_app(remote_dispatcher), settings.remote_host, settings.remote_port,
        settings.remote_tls_cert, settings.remote_tls_key, settings.remote_client_ca,
    )


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "jarvis-core-api"}


_audit_chain_cache: dict[str, float] = {"checked_at": 0.0, "valid": 1.0, "events": 0.0}
AUDIT_VERIFY_TTL_SECONDS = 60.0


def _collect_gauges() -> dict[str, list[tuple[dict[str, str], float]]]:
    now = time.monotonic()
    if now - _audit_chain_cache["checked_at"] >= AUDIT_VERIFY_TTL_SECONDS:
        report = audit_log.verify()  # full chain walk, so cached between scrapes
        _audit_chain_cache.update(
            checked_at=now, valid=1.0 if report["valid"] else 0.0,
            events=float(report["events_checked"]))
    by_status = orchestrator.count_by_status()
    grants = desktop_controller.active() if desktop_controller else []
    remote_states: dict[str, int] = {}
    if remote_dispatcher is not None:
        for worker in remote_dispatcher.describe():
            remote_states[worker["state"]] = remote_states.get(worker["state"], 0) + 1
    return {
        "jarvis_up": [gauge(1)],
        "jarvis_emergency_stop_active": [gauge(1 if tool_registry.emergency_stopped else 0)],
        "jarvis_tasks": [gauge(n, status=status) for status, n in sorted(by_status.items())],
        "jarvis_task_queue_oldest_age_seconds": [gauge(orchestrator.oldest_queued_age_seconds())],
        "jarvis_audit_chain_valid": [gauge(_audit_chain_cache["valid"])],
        "jarvis_audit_events": [gauge(_audit_chain_cache["events"])],
        "jarvis_desktop_grants_active": [gauge(len(grants))],
        "jarvis_remote_workers": [gauge(n, state=s) for s, n in sorted(remote_states.items())],
        "jarvis_local_worker_running": [gauge(1 if local_worker.running else 0)],
    }


@app.get("/metrics", tags=["system"], response_class=Response)
async def metrics() -> Response:
    """Prometheus text metrics. Authenticated: scrape with the API token as a bearer token."""
    body = REGISTRY.render(await run_in_threadpool(_collect_gauges))
    return Response(body, media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/v1/system", tags=["system"])
async def system_info() -> dict[str, str]:
    return {
        "name": "JARVIS 2030",
        "stage": "authenticated-control-plane",
        "execution": "policy_gated_read_only_tools",
    }


def _voice_guard() -> None:
    if not settings.voice_enabled:
        raise HTTPException(status_code=403, detail="Voice features are disabled")


def _voice_session_guard() -> None:
    _voice_guard()
    if tool_registry.emergency_stopped:
        voice_sessions.abort_all()
        raise HTTPException(status_code=409, detail="Emergency stop is active; voice is paused")


def _tts_engine() -> TtsEngine | None:
    with _tts_lock:
        if "engine" not in _tts_cache:
            _tts_cache["engine"] = build_tts_engine(
                settings.voice_tts_engine, settings.voice_piper_voice_path
            )
        return _tts_cache["engine"]


def _voice_http_error(exc: VoiceSessionError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@app.get("/v1/voice/status", tags=["voice"])
async def voice_status(principal: Principal) -> dict[str, object]:
    """Capabilities and privacy posture for the voice indicator and settings."""
    wake_ready = settings.voice_wake_word_enabled and find_spec("openwakeword") is not None
    return {
        "enabled": settings.voice_enabled,
        "stt_available": voice_transcriber.available(),
        "stt_model": settings.voice_model_size,
        "wake_word": {
            "enabled": settings.voice_wake_word_enabled,
            "available": wake_ready,
            "model": settings.voice_wake_word_model,
        },
        "tts": {"engine": settings.voice_tts_engine,
                "available": settings.voice_tts_engine != "none"},
        "audio_retention": "none",
        "active_sessions": voice_sessions.active(principal),
        "limits": {
            "max_sessions": settings.voice_max_sessions_per_principal,
            "max_utterance_seconds": settings.voice_max_utterance_seconds,
            "max_chunk_bytes": settings.voice_max_chunk_bytes,
        },
        "emergency_stop": tool_registry.emergency_stopped,
    }


class VoiceSessionRequest(BaseModel):
    mode: str = Field(default="push_to_talk", pattern="^(push_to_talk|wake_word)$")


@app.post("/v1/voice/sessions", status_code=201, tags=["voice"])
async def start_voice_session(
    body: VoiceSessionRequest, principal: Principal
) -> dict[str, object]:
    _voice_session_guard()
    try:
        session = await run_in_threadpool(voice_sessions.start, principal, body.mode)
    except VoiceSessionError as exc:
        raise _voice_http_error(exc) from exc
    except WakeWordUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit_log.append("voice.session_started", principal, session.id, {"mode": body.mode})
    return {"id": session.id, "mode": session.mode, "state": session.state,
            "sample_rate": 16000, "format": "pcm_s16le_mono"}


@app.post("/v1/voice/sessions/{session_id}/audio", tags=["voice"])
async def append_voice_audio(
    session_id: str, request: Request, principal: Principal
) -> dict[str, object]:
    _voice_session_guard()
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if content_type != "application/octet-stream":
        raise HTTPException(status_code=415, detail="Send raw PCM16 as application/octet-stream")
    payload = await request.body()
    try:
        return await run_in_threadpool(voice_sessions.append, session_id, principal, payload)
    except VoiceSessionError as exc:
        raise _voice_http_error(exc) from exc


@app.post("/v1/voice/sessions/{session_id}/finish", tags=["voice"])
async def finish_voice_session(session_id: str, principal: Principal) -> dict[str, object]:
    _voice_guard()
    try:
        result = await run_in_threadpool(voice_sessions.finish, session_id, principal)
    except VoiceSessionError as exc:
        raise _voice_http_error(exc) from exc
    except VoiceDependencyMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit_log.append(
        "voice.session_finished", principal, session_id,
        {"audio_seconds": result["audio_seconds"], "text_length": len(result["text"])},
    )
    return result


@app.delete("/v1/voice/sessions/{session_id}", tags=["voice"])
async def abort_voice_session(session_id: str, principal: Principal) -> dict[str, object]:
    try:
        aborted = voice_sessions.abort(session_id, principal)
    except VoiceSessionError as exc:
        raise _voice_http_error(exc) from exc
    audit_log.append("voice.session_aborted", principal, session_id)
    return {"aborted": aborted}


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@app.post("/v1/voice/speak", tags=["voice"])
async def speak(body: SpeakRequest, request: Request, principal: Principal) -> StreamingResponse:
    """Stream synthesised sentences as SSE (``audio`` events with base64 PCM16)."""
    _voice_guard()
    if len(body.text) > settings.voice_tts_max_chars:
        raise HTTPException(status_code=413, detail="Text is too long to speak")
    try:
        engine = await run_in_threadpool(_tts_engine)
    except TtsUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if engine is None:
        raise HTTPException(status_code=503, detail="No TTS engine is configured")
    token = playback.begin(principal)
    next_chunk = synthesize_stream(engine, body.text, token)
    audit_log.append("voice.speak", principal, engine.name, {"characters": len(body.text)})

    async def generate() -> AsyncIterator[str]:
        yield _sse("start", {"engine": engine.name})
        try:
            while True:
                chunk = await run_in_threadpool(next_chunk)
                if chunk is None:
                    break
                if await request.is_disconnected():
                    token.set()
                    return
                index, rate, pcm = chunk
                yield _sse("audio", {"index": index, "sample_rate": rate,
                                     "pcm": base64.b64encode(pcm).decode()})
        finally:
            interrupted = token.is_set()
            playback.finish(principal, token)
        yield _sse("interrupted" if interrupted else "done", {})

    return StreamingResponse(
        generate(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.post("/v1/voice/speak/cancel", tags=["voice"])
async def cancel_speech(principal: Principal) -> dict[str, object]:
    return {"cancelled": playback.interrupt(principal)}


@app.post("/v1/voice/transcribe", tags=["voice"])
async def transcribe_voice(request: Request, principal: Principal) -> dict[str, object]:
    _voice_guard()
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


evidence_store = build_evidence_store(settings)


class RemoteWorkerEnrollment(BaseModel):
    worker_id: str = Field(min_length=1, max_length=64)
    region: str = Field(min_length=1, max_length=32)
    cert_sha256: str = Field(min_length=64, max_length=64)
    public_key: str = Field(min_length=1, max_length=100)


@app.get("/v1/remote/workers", tags=["workers"])
async def list_remote_workers() -> dict[str, object]:
    if remote_dispatcher is None:
        return {"enabled": False, "workers": []}
    workers = await run_in_threadpool(remote_dispatcher.describe)
    return {"enabled": True, "core_public_key": remote_dispatcher.public_key,
            "workers": workers}


@app.post("/v1/remote/workers", status_code=201, tags=["workers"])
async def enroll_remote_worker(
    body: RemoteWorkerEnrollment, principal: AdminPrincipal
) -> dict[str, object]:
    if remote_dispatcher is None:
        raise HTTPException(status_code=403, detail="Remote workers are disabled")
    try:
        worker = await run_in_threadpool(
            remote_dispatcher.registry.register, body.worker_id, body.region,
            body.cert_sha256, body.public_key, principal,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit_log.append("remote.worker_enrolled", principal, worker.worker_id,
                     {"region": worker.region, "cert_sha256": worker.cert_sha256})
    return {"worker_id": worker.worker_id, "region": worker.region, "status": worker.status}


@app.delete("/v1/remote/workers/{worker_id}", tags=["workers"])
async def revoke_remote_worker(worker_id: str, principal: AdminPrincipal) -> dict[str, object]:
    if remote_dispatcher is None:
        raise HTTPException(status_code=403, detail="Remote workers are disabled")
    try:
        return await run_in_threadpool(remote_dispatcher.revoke, worker_id, principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Active worker not found") from exc


@app.get("/v1/evidence", tags=["workers"])
async def list_evidence(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, object]:
    return {"items": evidence_store.recent(limit)}


@app.get("/v1/evidence/{evidence_id}", tags=["workers"])
async def get_evidence(evidence_id: str) -> dict[str, object]:
    try:
        manifest = evidence_store.manifest(evidence_id)
        verified = evidence_store.verify(evidence_id)
    except EvidenceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {**manifest, "verified": verified}


@app.get("/v1/evidence/{evidence_id}/files/{name:path}", tags=["workers"])
async def download_evidence_file(
    evidence_id: str, name: str, principal: Principal
) -> FileResponse:
    """Evidence is untrusted content: it is served as text or an image, never as a page."""
    try:
        path = evidence_store.file_path(evidence_id, name)
    except EvidenceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit_log.append("evidence.read", principal, evidence_id, {"file": name})
    is_image = name.endswith(".png")
    return FileResponse(
        path,
        media_type="image/png" if is_image else "text/plain; charset=utf-8",
        headers={"Content-Disposition": "inline" if is_image else "attachment"},
    )


class DesktopGrantRequest(BaseModel):
    scopes: list[str] = Field(min_length=1, max_length=2)
    minutes: float = Field(gt=0, le=60)
    reason: str = Field(min_length=1, max_length=300)


@app.get("/v1/desktop/status", tags=["desktop"])
async def desktop_status() -> dict[str, object]:
    """Whether desktop control is available and any active grants (drives the indicator)."""
    if desktop_controller is None:
        return {"enabled": False, "indicator": False, "grants": []}
    return await asyncio.to_thread(desktop_controller.status)


def _desktop() -> DesktopController:
    if desktop_controller is None:
        raise HTTPException(status_code=403, detail="Desktop control is disabled")
    return desktop_controller


@app.post("/v1/desktop/grants", status_code=201, tags=["desktop"])
async def create_desktop_grant(
    body: DesktopGrantRequest, principal: AdminPrincipal
) -> dict[str, object]:
    if tool_registry.emergency_stopped:
        raise HTTPException(status_code=409, detail="Emergency stop is active")
    try:
        return _desktop().grant(principal, body.scopes, int(body.minutes * 60), body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/v1/desktop/grants", tags=["desktop"])
async def revoke_all_desktop_grants(principal: AdminPrincipal) -> dict[str, object]:
    return {"revoked": _desktop().revoke_all(principal)}


@app.delete("/v1/desktop/grants/{grant_id}", tags=["desktop"])
async def revoke_desktop_grant(grant_id: str, principal: AdminPrincipal) -> dict[str, object]:
    if not _desktop().revoke(grant_id, principal):
        raise HTTPException(status_code=404, detail="Grant not found")
    return {"revoked": True}


@app.get("/v1/sandbox/status", tags=["workers"])
async def get_sandbox_status() -> dict[str, object]:
    return await asyncio.to_thread(sandbox_status, settings)


@app.get("/v1/settings", tags=["system"])
async def effective_settings() -> dict[str, object]:
    """Non-secret effective configuration for the settings screen."""
    return {
        "environment": settings.env,
        "planner": settings.planner,
        "embedded_worker": settings.local_worker_enabled,
        "model": settings.gemini_model
        if settings.model_provider == "gemini" else settings.ollama_model,
        "model_provider": settings.model_provider,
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
        "sandbox": {
            "enabled": settings.sandbox_enabled,
            "timeout_seconds": settings.sandbox_timeout_seconds,
            "memory_mb": settings.sandbox_memory_mb,
            "browser_allowed_domains": settings.browser_allowed_domains.split(",")
            if settings.browser_allowed_domains else [],
            "git_push_remotes": settings.git_push_remotes.split(",")
            if settings.git_push_remotes else [],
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
    # Listening and speaking stop immediately; the microphone must not outlive a kill switch.
    voice_sessions.abort_all()
    playback.interrupt_all()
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
        except httpx.HTTPStatusError as exc:
            # Status code only: never echo provider bodies or request URLs (they may hold keys).
            status = exc.response.status_code
            yield _sse("error", {"detail": f"Model provider returned HTTP {status}"})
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
