"""Registers the sandboxed worker tools according to settings. Everything fails closed."""
from pathlib import Path
from typing import Any

from jarvis_core.browser_tools import BrowserSettings, BrowserTools, settings_domains
from jarvis_core.capabilities import ToolRegistry, ToolSpec
from jarvis_core.code_tools import CodeSettings, CodeTools
from jarvis_core.config import Settings
from jarvis_core.evidence import EvidenceStore
from jarvis_core.sandbox import DockerSandbox, SandboxLimits
from jarvis_core.security import PermissionTier
from jarvis_core.workspace import Workspace

_PATH = {"type": "string", "maxLength": 1000}
_SHA = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def build_evidence_store(settings: Settings) -> EvidenceStore:
    return EvidenceStore(settings.evidence_dir)


def build_sandbox(settings: Settings, registry: ToolRegistry | None = None) -> DockerSandbox:
    return DockerSandbox(
        [settings.sandbox_dir],
        stop_check=(lambda: registry.emergency_stopped) if registry is not None else None,
    )


def sandbox_status(settings: Settings) -> dict[str, Any]:
    sandbox = build_sandbox(settings)
    docker_ok = sandbox.available() if settings.sandbox_enabled else False
    return {
        "enabled": settings.sandbox_enabled,
        "docker_available": docker_ok,
        "code_image_present": docker_ok and sandbox.image_present(settings.code_worker_image),
        "browser_image_present": docker_ok and sandbox.image_present(
            settings.browser_worker_image),
        "browser_allowed_domains": list(settings_domains(settings.browser_allowed_domains)),
        "git_push_remotes": list(settings_domains(settings.git_push_remotes)),
    }


def install_worker_tools(
    registry: ToolRegistry, settings: Settings, workspace: Workspace
) -> None:
    if not settings.sandbox_enabled:
        return
    sandbox = build_sandbox(settings, registry)
    registry.add_emergency_stop_hook(sandbox.kill_all)
    evidence = build_evidence_store(settings)
    jobs_dir = Path(settings.sandbox_dir)
    limits = SandboxLimits(
        memory_mb=settings.sandbox_memory_mb, cpus=settings.sandbox_cpus,
        pids=settings.sandbox_pids, timeout_seconds=settings.sandbox_timeout_seconds,
        max_disk_bytes=settings.sandbox_max_disk_mb * 1_000_000,
    )
    code = CodeTools(
        workspace, sandbox, evidence,
        CodeSettings(
            image=settings.code_worker_image, jobs_dir=jobs_dir, limits=limits,
            max_copy_bytes=settings.sandbox_max_copy_mb * 1_000_000,
            push_remotes=settings_domains(settings.git_push_remotes),
            author_name=settings.git_author_name, author_email=settings.git_author_email,
        ),
    )

    def add(name: str, description: str, tier: PermissionTier, handler: Any,
            properties: dict[str, Any], required: list[str]) -> None:
        registry.register(ToolSpec(
            name=name, description=description, tier=tier, read_only=False, handler=handler,
            input_schema={"type": "object", "properties": properties, "required": required,
                          "additionalProperties": False},
        ))

    add("code.run",
        "Run pytest, ruff or a python script on a throwaway copy of a workspace directory in an "
        "isolated container (no network). Returns logs, test report and a reviewable diff as "
        "evidence; the real workspace is not changed.",
        PermissionTier.OPERATE, code.run,
        {"path": _PATH, "runner": {"enum": ["pytest", "ruff", "python"]},
         "args": {"type": "array", "items": {"type": "string", "maxLength": 300}, "maxItems": 20}},
        [])
    add("code.apply_diff",
        "Apply the changes from a sealed code.run evidence to the workspace, only where files are "
        "still exactly as copied. Bound to the diff digest.",
        PermissionTier.MODIFY, code.apply_diff,
        {"evidence_id": {"type": "string"}, "diff_sha256": _SHA}, ["evidence_id", "diff_sha256"])
    add("git.commit",
        "Commit exactly the listed files on a jarvis/* branch. No hooks, no add -A.",
        PermissionTier.PRIVILEGED, code.git_commit,
        {"path": _PATH, "branch": {"type": "string", "pattern": "^jarvis/"},
         "message": {"type": "string", "maxLength": 500},
         "files": {"type": "array", "items": _PATH, "minItems": 1, "maxItems": 100}},
        ["path", "branch", "message", "files"])
    if settings_domains(settings.git_push_remotes):
        add("git.push",
            "Push a jarvis/* branch to an allowlisted remote. Never forced.",
            PermissionTier.CRITICAL, code.git_push,
            {"path": _PATH, "remote": {"type": "string"},
             "branch": {"type": "string", "pattern": "^jarvis/"}},
            ["path", "remote", "branch"])

    domains = settings_domains(settings.browser_allowed_domains)
    if not domains:
        return
    browser = BrowserTools(
        workspace, sandbox, evidence,
        BrowserSettings(
            image=settings.browser_worker_image, jobs_dir=jobs_dir, limits=limits,
            allowed_domains=domains, allow_http=settings.browser_allow_http,
        ),
    )
    url = {"type": "string", "maxLength": 2000}
    selector = {"type": "string", "maxLength": 200}
    fields = {"type": "object", "additionalProperties": {"type": "string", "maxLength": 2000}}
    add("browser.read",
        "Open an allowlisted web page in an isolated browser; returns text (untrusted), a "
        "screenshot and the request log as evidence.",
        PermissionTier.OPERATE, browser.read, {"url": url}, ["url"])
    add("browser.submit_form",
        "Fill fields and submit a form on an allowlisted page in an isolated browser.",
        PermissionTier.MODIFY, browser.submit_form,
        {"url": url, "fields": fields, "submit_selector": selector},
        ["url", "fields", "submit_selector"])
    add("browser.upload",
        "Upload one workspace file through a form on an allowlisted page. "
        "Bound to the file digest.",
        PermissionTier.PRIVILEGED, browser.upload,
        {"url": url, "file": _PATH, "file_sha256": _SHA, "file_selector": selector,
         "submit_selector": selector, "fields": fields},
        ["url", "file", "file_sha256", "file_selector", "submit_selector"])
