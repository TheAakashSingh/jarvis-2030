"""The remote-worker listener: a separate, mutual-TLS-only application.

Workers never see the admin API and never hold the admin token. This app serves only the
`/v1/remote/*` routes; the worker is identified by the fingerprint of the client certificate
that the TLS layer verified against the configured CA (`MtlsH11Protocol` records it in the ASGI
scope, so a client cannot supply or forge it through headers).
"""
import asyncio
import ssl
import threading
from typing import Annotated, Any
from uuid import UUID

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn.protocols.http.h11_impl import H11Protocol

from jarvis_core.limits import RequestBodyLimitMiddleware
from jarvis_core.pki import fingerprint_der
from jarvis_core.remote_workers import (
    MAX_RESULT_ENVELOPE_BYTES,
    RemoteConflict,
    RemoteDenied,
    RemoteDispatcher,
    Worker,
)

PEER_KEY = "jarvis.peer_cert_sha256"


class LeaseRequest(BaseModel):
    lease_seconds: int = Field(default=30, ge=5, le=300)


class ResultRequest(BaseModel):
    payload: dict[str, Any]
    signature: str = Field(max_length=200)


def build_remote_app(dispatcher: RemoteDispatcher) -> FastAPI:
    app = FastAPI(title="JARVIS remote worker API", docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.add_middleware(RequestBodyLimitMiddleware,
                       limit_for_path=lambda _path: MAX_RESULT_ENVELOPE_BYTES)

    def identity(request: Request) -> Worker:
        fingerprint = request.scope.get(PEER_KEY)
        try:
            return dispatcher.authenticate(fingerprint)
        except RemoteDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    Caller = Annotated[Worker, Depends(identity)]

    def guarded(call: Any, *args: Any) -> Any:
        try:
            return call(*args)
        except RemoteDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except RemoteConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/v1/remote/core-key")
    def core_key(worker: Caller) -> dict[str, str]:
        return {"public_key": dispatcher.public_key, "worker_id": worker.worker_id,
                "region": worker.region}

    @app.post("/v1/remote/claim")
    def claim(body: LeaseRequest, worker: Caller) -> dict[str, Any]:
        result: dict[str, Any] = guarded(dispatcher.claim, worker, body.lease_seconds)
        return result

    @app.post("/v1/remote/tasks/{task_id}/heartbeat")
    def heartbeat(task_id: UUID, body: LeaseRequest,
                  worker: Caller) -> dict[str, Any]:
        result: dict[str, Any] = guarded(dispatcher.heartbeat, worker, task_id,
                                         body.lease_seconds)
        return result

    @app.post("/v1/remote/tasks/{task_id}/result")
    def result(task_id: UUID, body: ResultRequest,
               worker: Caller) -> dict[str, Any]:
        if body.payload.get("task_id") != str(task_id):
            raise HTTPException(status_code=422, detail="Envelope is for a different task")
        out: dict[str, Any] = guarded(
            dispatcher.complete, worker, {"payload": body.payload, "signature": body.signature})
        return out

    return app


class MtlsH11Protocol(H11Protocol):
    """uvicorn's HTTP/1.1 protocol that exposes the verified client-certificate fingerprint."""

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        fingerprint = None
        ssl_object = transport.get_extra_info("ssl_object")
        if ssl_object is not None:
            der = ssl_object.getpeercert(binary_form=True)
            fingerprint = fingerprint_der(der) if der else None
        inner: ASGIApp = self.app

        async def with_peer(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                scope[PEER_KEY] = fingerprint  # always overwritten: never client supplied
            await inner(scope, receive, send)

        self.app = with_peer


class RemoteServer:
    """Runs the mTLS listener in a background thread."""

    def __init__(self, app: FastAPI, host: str, port: int, cert: str, key: str,
                 client_ca: str) -> None:
        config = uvicorn.Config(
            app, host=host, port=port, ssl_certfile=cert, ssl_keyfile=key,
            ssl_ca_certs=client_ca, ssl_cert_reqs=ssl.CERT_REQUIRED, http=MtlsH11Protocol,
            log_level="warning", lifespan="off", access_log=False)
        self._server = uvicorn.Server(config)
        self._thread: threading.Thread | None = None

    def start(self, timeout: float = 10.0) -> None:
        self._thread = threading.Thread(target=self._server.run, name="remote-mtls", daemon=True)
        self._thread.start()
        deadline = threading.Event()
        for _ in range(int(timeout * 20)):
            if self._server.started:
                return
            deadline.wait(0.05)
        raise RuntimeError("Remote worker listener failed to start")

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)
