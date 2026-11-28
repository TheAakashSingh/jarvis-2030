"""Browser tools: read a page, submit a form, upload a file, always inside a disposable container.

The browser runs in a container with no route to the network except a job-private allowlisting
proxy (see `egress_proxy.py`), so a compromised or manipulated page can reach only the domains
the administrator listed, never loopback, private ranges or cloud metadata. Each job returns a
screenshot, the extracted text, the request log and the proxy's decisions as sealed evidence.
Reading is Operate tier, submitting a form is Modify, uploading a file is Privileged: each needs
an exact-argument approval. Page text is untrusted data and is returned as such.
"""
import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jarvis_core.egress_proxy import host_allowed
from jarvis_core.evidence import EvidenceStore
from jarvis_core.sandbox import DockerSandbox, EgressSession, Mount, SandboxJob, SandboxLimits
from jarvis_core.workspace import Workspace

MAX_UPLOAD_BYTES = 10_000_000
_SELECTOR_LIMIT = 200
_VALUE_LIMIT = 2000


class BrowserToolError(ValueError):
    pass


@dataclass
class BrowserSettings:
    image: str
    jobs_dir: Path
    limits: SandboxLimits
    allowed_domains: tuple[str, ...]
    allow_http: bool = False
    # Only tests set these (to reach a local fixture site); there is deliberately no setting
    # for either. `session_context` runs around each job with the job's network.
    allow_private_for_tests: bool = False
    session_context: Callable[[EgressSession], AbstractContextManager[Any]] | None = None


def _selector(value: Any, what: str) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= _SELECTOR_LIMIT or "\x00" in value:
        raise BrowserToolError(f"{what} must be a short non-empty string")
    return value


class BrowserTools:
    def __init__(self, workspace: Workspace, sandbox: DockerSandbox, evidence: EvidenceStore,
                 settings: BrowserSettings) -> None:
        self.workspace = workspace
        self.sandbox = sandbox
        self.evidence = evidence
        self.settings = settings

    def validate_url(self, url: Any) -> str:
        if not isinstance(url, str) or not 8 <= len(url) <= 2000 or re.search(r"\s", url):
            raise BrowserToolError("url must be a string without whitespace")
        parts = urlsplit(url)
        schemes = {"https", "http"} if self.settings.allow_http else {"https"}
        if parts.scheme not in schemes:
            raise BrowserToolError(f"url scheme must be one of {sorted(schemes)}")
        if parts.username or parts.password:
            raise BrowserToolError("url must not contain credentials")
        allowed = list(self.settings.allowed_domains)
        if not parts.hostname or not host_allowed(parts.hostname, allowed):
            raise BrowserToolError("domain is not on the browser allowlist")
        return url

    # ------------------------------------------------------------------ tools
    def read(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._only(arguments, {"url"}, {"url"}, "browser.read")
        return self._run("read", self.validate_url(arguments["url"]), {})

    def submit_form(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._only(arguments, {"url", "fields", "submit_selector"},
                   {"url", "fields", "submit_selector"}, "browser.submit_form")
        return self._run("submit", self.validate_url(arguments["url"]), {
            "fields": self._fields(arguments["fields"]),
            "submit_selector": _selector(arguments["submit_selector"], "submit_selector"),
        })

    def upload(self, arguments: dict[str, Any]) -> dict[str, Any]:
        required = {"url", "file", "file_sha256", "file_selector", "submit_selector"}
        self._only(arguments, required | {"fields"}, required, "browser.upload")
        source = self.workspace.resolve(arguments["file"])
        if not source.is_file() or source.stat().st_size > MAX_UPLOAD_BYTES:
            raise BrowserToolError("file must be a regular file of at most 10 MB")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if digest != arguments["file_sha256"]:
            raise BrowserToolError("file_sha256 does not match the file")
        return self._run("upload", self.validate_url(arguments["url"]), {
            "fields": self._fields(arguments.get("fields", {})),
            "submit_selector": _selector(arguments["submit_selector"], "submit_selector"),
            "file_selector": _selector(arguments["file_selector"], "file_selector"),
        }, upload=source)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _only(arguments: dict[str, Any], allowed: set[str], required: set[str], tool: str) -> None:
        unknown = set(arguments) - allowed
        if unknown or not required <= set(arguments):
            raise BrowserToolError(f"{tool} requires {sorted(required)} and nothing else")

    @staticmethod
    def _fields(fields: Any) -> dict[str, str]:
        if not isinstance(fields, dict) or len(fields) > 20:
            raise BrowserToolError("fields must be an object with at most 20 entries")
        clean = {}
        for selector, value in fields.items():
            if not isinstance(value, str) or len(value) > _VALUE_LIMIT or "\x00" in value:
                raise BrowserToolError("field values must be strings of at most 2000 characters")
            clean[_selector(selector, "field selector")] = value
        return clean

    def _run(self, op: str, url: str, extra: dict[str, Any],
             upload: Path | None = None) -> dict[str, Any]:
        settings = self.settings
        evidence_id, evidence_dir = self.evidence.create()
        settings.jobs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        job_dir = Path(tempfile.mkdtemp(prefix="browser-", dir=settings.jobs_dir))
        try:
            inbox, out = job_dir / "in", job_dir / "out"
            inbox.mkdir()
            out.mkdir()
            job: dict[str, Any] = {
                "op": op, "url": url, "allowed_domains": list(settings.allowed_domains),
                "allowed_schemes": ["https", "http"] if settings.allow_http else ["https"],
                "timeout_ms": min(settings.limits.timeout_seconds, 60) * 1000 // 2,
                **extra,
            }
            upload_sha = None
            if upload is not None:
                (inbox / "upload").mkdir()
                safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", upload.name)[:100] or "upload"
                staged = inbox / "upload" / safe_name
                shutil.copyfile(upload, staged)
                job["upload_path"] = f"/in/upload/{safe_name}"
                upload_sha = hashlib.sha256(staged.read_bytes()).hexdigest()
            (inbox / "job.json").write_text(json.dumps(job), encoding="utf-8")
            with ExitStack() as stack:
                egress = stack.enter_context(self.sandbox.egress_session(
                    settings.image, settings.allowed_domains, settings.allow_http,
                    settings.allow_private_for_tests,
                ))
                if settings.session_context is not None:
                    stack.enter_context(settings.session_context(egress))
                result = self.sandbox.run(SandboxJob(
                    image=settings.image, command=[],
                    mounts=[Mount(inbox, "/in", read_only=True),
                            Mount(out, "/out", read_only=False)],
                    network=egress.network, env={"PROXY_URL": egress.proxy_url},
                    limits=settings.limits, tmpfs_exec=True, shm_mb=256, workdir="/tmp",
                ), watch_dirs=[out])
                proxy_log = egress.proxy_log()
            decisions = []
            for line in proxy_log.splitlines():
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if entry.get("event") in {"allowed", "denied", "unreachable"}:
                    decisions.append(entry)
            (evidence_dir / "egress.jsonl").write_text(
                "".join(json.dumps(item) + "\n" for item in decisions), encoding="utf-8")
            (evidence_dir / "worker-stderr.txt").write_bytes(result.stderr[-20_000:])
            page: dict[str, Any] = {}
            result_path = out / "result.json"
            if result_path.is_file() and not result_path.is_symlink() \
                    and result_path.stat().st_size <= 1_000_000:
                try:
                    loaded = json.loads(result_path.read_text(encoding="utf-8"))
                    page = loaded if isinstance(loaded, dict) else {}
                except (json.JSONDecodeError, UnicodeDecodeError):
                    page = {}
            for name in ("screenshot.png", "requests.jsonl", "result.json"):
                source = out / name
                if source.is_file() and not source.is_symlink():
                    shutil.copyfile(source, evidence_dir / ("page.json" if name == "result.json"
                                                            else name))
            ok = bool(page.get("ok")) and result.succeeded
            blocked_by_proxy = sum(1 for item in decisions if item.get("event") == "denied")
            manifest = self.evidence.seal(evidence_id, {
                "kind": f"browser.{op}",
                "summary": f"{op} {url[:120]}: {'ok' if ok else 'failed'}",
                "url": url, "ok": ok, "exit_code": result.exit_code,
                "timed_out": result.timed_out, "stopped": result.stopped,
                "upload_sha256": upload_sha,
                "field_selectors": sorted(extra.get("fields", {})),
            })
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)
        if result.stopped:
            raise RuntimeError(
                f"Browser job stopped by the emergency stop (evidence {evidence_id})")
        text = str(page.get("text", ""))
        return {
            "evidence_id": evidence_id, "manifest_sha256": manifest["manifest_sha256"],
            "ok": ok, "op": op, "status": page.get("status"),
            "final_url": str(page.get("final_url", ""))[:500],
            "title": str(page.get("title", ""))[:300],
            "text": text[:8000],
            "text_truncated": len(text) > 8000 or bool(page.get("text_truncated")),
            "submitted": bool(page.get("submitted")),
            "error": page.get("error") or ("timed out" if result.timed_out else None),
            "requests": page.get("requests", {}),
            "denied_by_proxy": blocked_by_proxy,
            "untrusted_content": True,
        }


def settings_domains(raw: str) -> tuple[str, ...]:
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())

