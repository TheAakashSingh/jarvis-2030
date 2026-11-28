"""Coding-task tools: run tests in a disposable sandbox, review the diff, apply it, commit, push.

The sandbox only ever sees a throwaway copy of a workspace directory, with no network. What it
changes comes back as evidence (diff, logs, test report, changed files). Writing to the real
workspace is a separate approved step that re-checks every path and that each file is still
exactly as it was when the copy was taken. Committing and pushing are further approved steps
that never use `git add -A`, never force, never touch protected branches and never run hooks.
"""
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis_core.evidence import EvidenceError, EvidenceStore
from jarvis_core.sandbox import DockerSandbox, Mount, SandboxJob, SandboxLimits
from jarvis_core.workspace import Workspace

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules",
             ".venv", "venv", ".tox"}
MAX_COPY_FILES = 20_000
MAX_CHANGES = 200
MAX_CHANGED_FILE_BYTES = 1_000_000
MAX_PATCH_BYTES = 500_000
RUNNERS: dict[str, list[str]] = {
    "pytest": ["python", "-m", "pytest", "-p", "no:cacheprovider", "--junitxml=/out/junit.xml"],
    "ruff": ["ruff", "check", "--no-cache"],
    "python": ["python"],
}
BRANCH = re.compile(r"^jarvis/[A-Za-z0-9._-]{1,60}$")
REMOTE = re.compile(r"^[A-Za-z0-9._-]{1,60}$")


class CodeToolError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot_tree(workspace: Workspace, source: Path, dest: Path, max_bytes: int) -> int:
    """Copy `source` into `dest` without secrets, symlinks, caches or JARVIS data."""
    copied = total = 0
    for root, dirs, files in os.walk(source, followlinks=False):
        rel_root = Path(root).relative_to(source)
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_DIRS and not (Path(root) / d).is_symlink()
            and workspace.is_allowed(Path(root) / d)
        )
        (dest / rel_root).mkdir(parents=True, exist_ok=True)
        for name in sorted(files):
            path = Path(root) / name
            if path.is_symlink() or not path.is_file() or not workspace.is_allowed(path):
                continue
            size = path.stat().st_size
            copied += 1
            total += size
            if copied > MAX_COPY_FILES or total > max_bytes:
                raise CodeToolError("Workspace directory is too large to copy into a sandbox")
            shutil.copy2(path, dest / rel_root / name, follow_symlinks=False)
    return copied


def _scan(tree: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    files: dict[str, dict[str, Any]] = {}
    skipped: list[dict[str, str]] = []
    for root, dirs, names in os.walk(tree, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(root) / name
            relative = str(path.relative_to(tree))
            if name.endswith(".pyc"):
                continue
            if path.is_symlink() or not path.is_file():
                skipped.append({"path": relative, "reason": "not a regular file"})
                continue
            data = path.read_bytes() if path.stat().st_size <= MAX_CHANGED_FILE_BYTES else None
            files[relative] = {
                "size": path.stat().st_size, "mode": path.stat().st_mode & 0o777,
                "sha256": _sha(data) if data is not None else None, "data": data,
            }
    return files, skipped


def diff_trees(
    workspace: Workspace, base: Path, changed: Path, destination: Path
) -> dict[str, Any]:
    """Compare two trees; `destination` is where the changes would land in the workspace."""
    before, _ = _scan(base)
    after, skipped = _scan(changed)
    changes: list[dict[str, Any]] = []
    patch: list[str] = []
    for relative in sorted(set(before) | set(after)):
        old, new = before.get(relative), after.get(relative)
        if old and new and old["sha256"] == new["sha256"] and old["mode"] == new["mode"]:
            continue
        op = "add" if old is None else "delete" if new is None else "modify"
        subject = new or old
        assert subject is not None
        if subject["sha256"] is None:
            skipped.append({"path": relative, "reason": "file is too large to carry back"})
            continue
        if not workspace.is_allowed(destination / relative):
            skipped.append({"path": relative, "reason": "protected path"})
            continue
        if len(changes) >= MAX_CHANGES:
            skipped.append({"path": relative, "reason": "too many changed files"})
            continue
        changes.append({
            "path": relative, "op": op,
            "base_sha256": old["sha256"] if old else None,
            "new_sha256": new["sha256"] if new else None,
            "mode": new["mode"] if new else None,
        })
        old_data = old["data"] if old else b""
        new_data = new["data"] if new else b""
        if b"\x00" in old_data[:8192] or b"\x00" in new_data[:8192]:
            patch.append(f"Binary file {relative} changed\n")
        else:
            patch.extend(difflib.unified_diff(
                old_data.decode("utf-8", "replace").splitlines(keepends=True),
                new_data.decode("utf-8", "replace").splitlines(keepends=True),
                fromfile="/dev/null" if old is None else f"a/{relative}",
                tofile="/dev/null" if new is None else f"b/{relative}",
            ))
    text = "".join(patch)
    truncated = len(text.encode()) > MAX_PATCH_BYTES
    if truncated:
        text = text.encode()[:MAX_PATCH_BYTES].decode("utf-8", "ignore") + "\n[patch truncated]\n"
    return {"changes": changes, "patch": text, "patch_truncated": truncated, "skipped": skipped}


def _report(junit: Path) -> dict[str, int] | None:
    """Read the suite counters with a regex; the XML comes from a sandbox and is never parsed."""
    if not junit.is_file():
        return None
    head = junit.read_bytes()[:8192].decode("utf-8", "replace")
    tag = re.search(r"<testsuite\b[^>]*>", head)
    if not tag:
        return None
    result = {}
    for key in ("tests", "failures", "errors", "skipped"):
        found = re.search(rf'\b{key}="(\d+)"', tag.group(0))
        result[key] = int(found.group(1)) if found else 0
    return result


@dataclass
class CodeSettings:
    image: str
    jobs_dir: Path
    limits: SandboxLimits
    max_copy_bytes: int = 100_000_000
    push_remotes: tuple[str, ...] = ()
    author_name: str = "JARVIS 2030"
    author_email: str = "jarvis@localhost"


class CodeTools:
    def __init__(self, workspace: Workspace, sandbox: DockerSandbox, evidence: EvidenceStore,
                 settings: CodeSettings, stop_check: Callable[[], bool] | None = None) -> None:
        self.workspace = workspace
        self.sandbox = sandbox
        self.evidence = evidence
        self.settings = settings
        self._stop_check = stop_check

    # ------------------------------------------------------------------ code.run
    def run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"path", "runner", "args"}
        if unknown:
            raise CodeToolError(f"Unsupported code.run arguments: {sorted(unknown)}")
        runner = arguments.get("runner", "pytest")
        extra = arguments.get("args", [])
        if runner not in RUNNERS:
            raise CodeToolError(f"runner must be one of {sorted(RUNNERS)}")
        if (not isinstance(extra, list) or len(extra) > 20 or not all(
                isinstance(item, str) and 0 < len(item) <= 300 and "\x00" not in item
                for item in extra)):
            raise CodeToolError("args must be a list of up to 20 short strings")
        source = self.workspace.resolve(arguments.get("path", "."))
        if not source.is_dir():
            raise CodeToolError("path must be a directory")
        evidence_id, evidence_dir = self.evidence.create()
        self.settings.jobs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        job_dir = Path(tempfile.mkdtemp(prefix="job-", dir=self.settings.jobs_dir))
        try:
            base, work, out = job_dir / "base", job_dir / "work", job_dir / "out"
            out.mkdir()
            snapshot_tree(self.workspace, source, base, self.settings.max_copy_bytes)
            shutil.copytree(base, work, symlinks=True)
            result = self.sandbox.run(
                SandboxJob(
                    image=self.settings.image,
                    command=[*RUNNERS[runner], *extra],
                    mounts=[Mount(work, "/work", read_only=False),
                            Mount(out, "/out", read_only=False)],
                    limits=self.settings.limits,
                ),
                watch_dirs=[work, out],
            )
            outcome = diff_trees(self.workspace, base, work, source)
            report = _report(out / "junit.xml")
            (evidence_dir / "stdout.txt").write_bytes(result.stdout)
            (evidence_dir / "stderr.txt").write_bytes(result.stderr)
            (evidence_dir / "diff.patch").write_text(outcome["patch"], encoding="utf-8")
            if (out / "junit.xml").is_file() and not (out / "junit.xml").is_symlink():
                shutil.copyfile(out / "junit.xml", evidence_dir / "junit.xml")
            for change in outcome["changes"]:
                if change["op"] != "delete":
                    target = evidence_dir / "changed" / change["path"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(work / change["path"], target)
            diff_sha = _sha(outcome["patch"].encode())
            summary = {
                "exit_code": result.exit_code, "passed": result.succeeded,
                "timed_out": result.timed_out, "stopped": result.stopped,
                "disk_exceeded": result.disk_exceeded, "report": report,
                "duration_seconds": result.duration_seconds,
            }
            (evidence_dir / "result.json").write_text(json.dumps(summary), encoding="utf-8")
            manifest = self.evidence.seal(evidence_id, {
                "kind": "code.run",
                "summary": f"{runner} in {self.workspace.relative(source)}: "
                           f"{'passed' if result.succeeded else 'failed'}",
                "workspace_path": self.workspace.relative(source), "runner": runner,
                "args": extra, "result": summary, "changes": outcome["changes"],
                "skipped": outcome["skipped"], "diff_sha256": diff_sha,
            })
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)
        if result.stopped:
            raise RuntimeError(
                f"Sandbox job stopped by the emergency stop (evidence {evidence_id})")
        return {
            "evidence_id": evidence_id, "manifest_sha256": manifest["manifest_sha256"],
            **summary, "changes": [{"path": c["path"], "op": c["op"]} for c in outcome["changes"]],
            "diff_sha256": diff_sha, "patch_truncated": outcome["patch_truncated"],
            "skipped": outcome["skipped"][:20],
            "stdout_tail": result.stdout[-4000:].decode("utf-8", "replace"),
            "stderr_tail": result.stderr[-2000:].decode("utf-8", "replace"),
            "output_truncated": result.output_truncated,
        }

    # ------------------------------------------------------------------ code.apply_diff
    def apply_diff(self, arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"evidence_id", "diff_sha256"}
        if unknown or "evidence_id" not in arguments or "diff_sha256" not in arguments:
            raise CodeToolError("code.apply_diff requires exactly evidence_id and diff_sha256")
        try:
            manifest = self.evidence.manifest(arguments["evidence_id"])
            if not self.evidence.verify(arguments["evidence_id"]):
                raise CodeToolError("Evidence has been modified since it was sealed")
        except EvidenceError as exc:
            raise CodeToolError(str(exc)) from exc
        meta = manifest["metadata"]
        if meta.get("kind") != "code.run":
            raise CodeToolError("Evidence is not from a code.run job")
        if meta["diff_sha256"] != arguments["diff_sha256"]:
            raise CodeToolError("diff_sha256 does not match the evidence")
        changes = meta["changes"]
        if not changes:
            raise CodeToolError("The job produced no changes to apply")
        directory = self.evidence.directory(arguments["evidence_id"])
        base = meta["workspace_path"]
        plan: list[tuple[dict[str, Any], Path]] = []
        for change in changes:  # verify everything before writing anything
            target = self.workspace.resolve(f"{base}/{change['path']}", must_exist=False)
            current = target.read_bytes() if target.is_file() and not target.is_symlink() else None
            if change["op"] == "add":
                if target.exists() or target.is_symlink():
                    raise CodeToolError(f"{change['path']} already exists; refusing to overwrite")
            else:
                if current is None or _sha(current) != change["base_sha256"]:
                    raise CodeToolError(
                        f"{change['path']} changed since the sandbox copy was made")
            if change["op"] != "delete":
                source = self.evidence.file_path(
                    arguments["evidence_id"], f"changed/{change['path']}")
                if _sha(source.read_bytes()) != change["new_sha256"]:
                    raise CodeToolError(f"Evidence for {change['path']} does not match")
            plan.append((change, target))
        applied = []
        for change, target in plan:
            if change["op"] == "delete":
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                if not self.workspace.is_allowed(target.parent):
                    raise CodeToolError("Destination directory is protected")
                content = (directory / "changed" / change["path"]).read_bytes()
                handle, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".jarvis-")
                try:
                    with os.fdopen(handle, "wb") as temp:
                        temp.write(content)
                    os.chmod(temp_name, change["mode"] or 0o644)
                    os.replace(temp_name, target)
                finally:
                    if os.path.exists(temp_name):
                        os.unlink(temp_name)
            applied.append({"path": change["path"], "op": change["op"]})
        return {"applied": applied, "evidence_id": arguments["evidence_id"]}

    # ------------------------------------------------------------------ git
    def _git(self, repo: Path, *args: str, timeout: int = 60) -> str:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": self.settings.author_name,
            "GIT_AUTHOR_EMAIL": self.settings.author_email,
            "GIT_COMMITTER_NAME": self.settings.author_name,
            "GIT_COMMITTER_EMAIL": self.settings.author_email,
        }
        try:
            done = subprocess.run(  # noqa: S603 - fixed binary, no shell, validated args
                ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                 "-c", "commit.gpgsign=false", "-c", "core.fsmonitor=false", *args],
                capture_output=True, timeout=timeout, env=env, check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise CodeToolError(f"git could not run: {type(exc).__name__}") from exc
        if done.returncode != 0:
            detail = done.stderr.decode("utf-8", "replace").strip()[:400]
            raise CodeToolError("git failed: " + detail)
        return done.stdout.decode("utf-8", "replace").strip()

    def _repo(self, path: str) -> Path:
        repo = self.workspace.resolve(path)
        if not repo.is_dir():
            raise CodeToolError("path must be a repository directory")
        top = Path(os.path.realpath(self._git(repo, "rev-parse", "--show-toplevel")))
        if top != repo:
            raise CodeToolError("path must be the root of a git repository inside the workspace")
        return repo

    def git_commit(self, arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"path", "branch", "message", "files"}
        if unknown or not {"path", "branch", "message", "files"} <= set(arguments):
            raise CodeToolError("git.commit requires path, branch, message and files")
        branch, message, files = arguments["branch"], arguments["message"], arguments["files"]
        if not isinstance(branch, str) or not BRANCH.fullmatch(branch) or ".." in branch:
            raise CodeToolError("branch must look like jarvis/<name>")
        if not isinstance(message, str) or not 1 <= len(message) <= 500 or "\x00" in message:
            raise CodeToolError("message must be 1-500 characters")
        if not isinstance(files, list) or not 1 <= len(files) <= 100:
            raise CodeToolError("files must list 1-100 paths")
        repo = self._repo(arguments["path"])
        relative = []
        for item in files:
            resolved = self.workspace.resolve(item)
            if repo not in resolved.parents:
                raise CodeToolError("every file must be inside the repository")
            relative.append(str(resolved.relative_to(repo)))
        current = self._git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        if current != branch:
            exists = subprocess.run(  # noqa: S603, S607
                ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet",
                 f"refs/heads/{branch}"],
                capture_output=True, check=False, timeout=30,
            ).returncode == 0
            if exists:
                raise CodeToolError(f"branch {branch} exists but is not checked out")
            self._git(repo, "switch", "-c", branch)
        self._git(repo, "add", "--", *relative)
        self._git(repo, "commit", "--no-verify", "-m", message, "--", *relative)
        return {
            "commit": self._git(repo, "rev-parse", "HEAD"),
            "branch": branch,
            "files": relative,
            "stat": self._git(repo, "show", "--stat", "--format=", "HEAD"),
        }

    def git_push(self, arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"path", "remote", "branch"}
        if unknown or not {"path", "remote", "branch"} <= set(arguments):
            raise CodeToolError("git.push requires path, remote and branch")
        remote, branch = arguments["remote"], arguments["branch"]
        if not isinstance(remote, str) or not REMOTE.fullmatch(remote):
            raise CodeToolError("invalid remote name")
        if remote not in self.settings.push_remotes:
            raise CodeToolError(f"remote {remote!r} is not in JARVIS_GIT_PUSH_REMOTES")
        if not isinstance(branch, str) or not BRANCH.fullmatch(branch) or ".." in branch:
            raise CodeToolError("branch must look like jarvis/<name>")
        repo = self._repo(arguments["path"])
        if remote not in self._git(repo, "remote").split():
            raise CodeToolError("remote is not configured in this repository")
        output = self._git(repo, "push", "--no-verify", remote,
                           f"refs/heads/{branch}:refs/heads/{branch}", timeout=120)
        return {"remote": remote, "branch": branch, "output": output[-1000:]}

