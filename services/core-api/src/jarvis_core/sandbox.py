"""Container isolation for untrusted work (browsers, test runs).

Every job runs in a fresh, unprivileged container: read-only root filesystem, all capabilities
dropped, no privilege escalation, no network unless explicitly attached to a job-private network,
CPU/memory/PIDs bounded, a wall-clock deadline, bounded output, and bind mounts only from
approved directories. The container is killed on timeout, on a disk-usage breach, and as soon as
the emergency stop is observed. The Docker CLI is invoked without a shell, argument by argument.
"""
import os
import re
import stat
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

LABEL = "jarvis.sandbox=1"
_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,200}$")
_NETWORK = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$")
_ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]{0,60}$")
_CONTAINER_PATH = re.compile(r"^/[A-Za-z0-9_./-]{0,200}$")


class SandboxError(RuntimeError):
    pass


class SandboxUnavailable(SandboxError):
    """Docker or the required image is missing."""


@dataclass(frozen=True)
class Mount:
    host: Path
    container: str
    read_only: bool = True


@dataclass(frozen=True)
class SandboxLimits:
    memory_mb: int = 1024
    cpus: float = 1.0
    pids: int = 512
    timeout_seconds: int = 120
    max_output_bytes: int = 256_000
    tmpfs_mb: int = 64
    # Across the writable bind mounts. Enforced by polling, so a very fast writer can overshoot
    # briefly; put the sandbox directory on a quota-limited filesystem for a hard cap.
    max_disk_bytes: int = 200_000_000


@dataclass(frozen=True)
class SandboxJob:
    image: str
    command: Sequence[str]
    mounts: Sequence[Mount] = ()
    network: str = "none"
    env: dict[str, str] = field(default_factory=dict)
    workdir: str = "/work"
    stdin: bytes | None = None
    limits: SandboxLimits = SandboxLimits()
    tmpfs_exec: bool = False  # browsers need an executable /tmp
    shm_mb: int | None = None
    entrypoint: str | None = None
    detach: bool = False


@dataclass
class SandboxResult:
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    duration_seconds: float
    timed_out: bool = False
    stopped: bool = False
    disk_exceeded: bool = False
    output_truncated: bool = False
    container: str = ""

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0 and not (self.timed_out or self.stopped or self.disk_exceeded)


def directory_size(path: Path, limit: int | None = None) -> int:
    """Total size of regular files below `path`, never following symlinks."""
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                info = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            total += info.st_size
            if limit is not None and total > limit:
                return total
    return total


class DockerSandbox:
    def __init__(
        self,
        allowed_mount_roots: Sequence[str | Path],
        docker_bin: str = "docker",
        stop_check: Callable[[], bool] | None = None,
        poll_seconds: float = 0.25,
    ) -> None:
        self._roots = [Path(os.path.realpath(root)) for root in allowed_mount_roots]
        self._docker = docker_bin
        self._stop_check = stop_check
        self._poll = poll_seconds
        self._lock = threading.Lock()
        self._running: set[str] = set()

    # ------------------------------------------------------------------ plumbing
    def _docker_run(self, *args: str, timeout: float = 30, check: bool = False,
                    input_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(  # noqa: S603 - fixed binary, no shell, validated args
                [self._docker, *args], capture_output=True, timeout=timeout, check=check,
                input=input_bytes,
            )
        except FileNotFoundError as exc:
            raise SandboxUnavailable("Docker is not installed") from exc
        except subprocess.TimeoutExpired as exc:
            raise SandboxError("Docker did not respond in time") from exc
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode("utf-8", "replace").strip()[:300]
            raise SandboxError(f"Docker command failed: {detail}") from exc

    def available(self) -> bool:
        try:
            return self._docker_run("info", "--format", "{{.ServerVersion}}", timeout=10
                                    ).returncode == 0
        except SandboxError:
            return False

    def image_present(self, image: str) -> bool:
        if not _IMAGE.fullmatch(image):
            return False
        try:
            return self._docker_run("image", "inspect", image, timeout=10).returncode == 0
        except SandboxError:
            return False

    def require_image(self, image: str) -> None:
        if not self.available():
            raise SandboxUnavailable("Docker is not available to this process")
        if not self.image_present(image):
            raise SandboxUnavailable(
                f"Worker image {image!r} is not built; run scripts/build-workers.sh"
            )

    # ------------------------------------------------------------------ command building
    def _mount_arg(self, mount: Mount) -> str:
        host = Path(os.path.realpath(mount.host))
        if not host.exists():
            raise SandboxError(f"Mount source does not exist: {mount.host}")
        if not any(host == root or root in host.parents for root in self._roots):
            raise SandboxError("Mount source is outside the sandbox directories")
        if not _CONTAINER_PATH.fullmatch(mount.container):
            raise SandboxError("Invalid container mount path")
        return f"type=bind,source={host},target={mount.container}" + (
            ",readonly" if mount.read_only else "")

    def build_args(self, job: SandboxJob, name: str) -> list[str]:
        """Pure function: the exact `docker run` arguments for a job (unit-testable)."""
        if not _IMAGE.fullmatch(job.image):
            raise SandboxError("Invalid image name")
        if job.network != "none" and not _NETWORK.fullmatch(job.network):
            raise SandboxError("Invalid network name")
        if not _CONTAINER_PATH.fullmatch(job.workdir):
            raise SandboxError("Invalid working directory")
        limits = job.limits
        tmpfs = f"/tmp:rw,nosuid,size={limits.tmpfs_mb}m" + ("" if job.tmpfs_exec else ",noexec")
        args = [
            "run", "--name", name, "--label", LABEL,
            "--network", job.network,
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(limits.pids),
            "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m",
            "--cpus", str(limits.cpus),
            "--user", f"{os.getuid()}:{os.getgid()}",
            "--tmpfs", tmpfs,
            "--workdir", job.workdir,
            "-e", "HOME=/tmp",
        ]
        if job.detach:
            args.append("--detach")
        else:
            args.append("--rm")
        if job.stdin is not None:
            args.append("-i")
        if job.shm_mb:
            args += ["--shm-size", f"{job.shm_mb}m"]
        if job.entrypoint:
            args += ["--entrypoint", job.entrypoint]
        for key, value in sorted(job.env.items()):
            if not _ENV_KEY.fullmatch(key) or "\x00" in value:
                raise SandboxError(f"Invalid environment variable: {key!r}")
            args += ["-e", f"{key}={value}"]
        for mount in job.mounts:
            args += ["--mount", self._mount_arg(mount)]
        args.append(job.image)
        for part in job.command:
            if "\x00" in part:
                raise SandboxError("Command contains a NUL byte")
            args.append(part)
        return args

    # ------------------------------------------------------------------ execution
    def _kill(self, name: str) -> None:
        try:
            self._docker_run("kill", name, timeout=15)
        except SandboxError:
            pass

    def _track(self, name: str, add: bool) -> None:
        with self._lock:
            (self._running.add if add else self._running.discard)(name)

    def kill_all(self) -> int:
        """Kill every container this sandbox started (emergency stop)."""
        with self._lock:
            names = list(self._running)
        try:
            listed = self._docker_run("ps", "-q", "--filter", f"label={LABEL}", timeout=15)
            names += [item for item in listed.stdout.decode().split() if item]
        except SandboxError:
            pass
        for name in set(names):
            self._kill(name)
        return len(set(names))

    def run(
        self,
        job: SandboxJob,
        watch_dirs: Sequence[Path] = (),
        should_cancel: Callable[[], bool] | None = None,
    ) -> SandboxResult:
        self.require_image(job.image)
        name = f"jarvis-job-{uuid.uuid4().hex[:16]}"
        args = self.build_args(job, name)
        limits = job.limits
        started = time.monotonic()
        try:
            process = subprocess.Popen(  # noqa: S603 - fixed binary, no shell, validated args
                [self._docker, *args],
                stdin=subprocess.PIPE if job.stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SandboxUnavailable("Docker is not installed") from exc
        self._track(name, True)
        captured: dict[str, bytearray] = {"out": bytearray(), "err": bytearray()}
        truncated = [False]

        def drain(stream, key: str) -> None:  # noqa: ANN001
            for chunk in iter(lambda: stream.read(8192), b""):
                buffer = captured[key]
                room = limits.max_output_bytes - len(buffer)
                if room > 0:
                    buffer.extend(chunk[:room])
                if len(chunk) > room:
                    truncated[0] = True

        readers = [
            threading.Thread(target=drain, args=(process.stdout, "out"), daemon=True),
            threading.Thread(target=drain, args=(process.stderr, "err"), daemon=True),
        ]
        for reader in readers:
            reader.start()
        if job.stdin is not None and process.stdin is not None:
            try:
                process.stdin.write(job.stdin)
                process.stdin.close()
            except OSError:
                pass
        timed_out = stopped = disk_exceeded = False
        next_disk_check = 0.0
        try:
            while process.poll() is None:
                now = time.monotonic()
                if now - started > limits.timeout_seconds:
                    timed_out = True
                elif (self._stop_check and self._stop_check()) or (
                        should_cancel and should_cancel()):
                    stopped = True
                elif watch_dirs and now >= next_disk_check:
                    next_disk_check = now + self._poll
                    used = sum(directory_size(path, limits.max_disk_bytes) for path in watch_dirs)
                    disk_exceeded = used > limits.max_disk_bytes
                if timed_out or stopped or disk_exceeded:
                    self._kill(name)
                    break
                time.sleep(self._poll)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
        finally:
            for reader in readers:
                reader.join(timeout=5)
            self._docker_run("rm", "-f", name, timeout=20)
            self._track(name, False)
        return SandboxResult(
            exit_code=process.returncode,
            stdout=bytes(captured["out"]), stderr=bytes(captured["err"]),
            duration_seconds=round(time.monotonic() - started, 3),
            timed_out=timed_out, stopped=stopped, disk_exceeded=disk_exceeded,
            output_truncated=truncated[0], container=name,
        )

    # ------------------------------------------------------------------ networks and sidecars
    def _create_network(self, name: str) -> None:
        self._docker_run("network", "create", "--internal", "--label", LABEL, name, check=True)

    def _remove_network(self, name: str) -> None:
        self._docker_run("network", "rm", name, timeout=20)

    @contextmanager
    def egress_session(
        self,
        image: str,
        allowed_domains: Sequence[str],
        allow_http: bool = False,
        allow_private_for_tests: bool = False,
    ) -> Iterator["EgressSession"]:
        """A job-private internal network plus an allowlisting proxy as its only way out."""
        self.require_image(image)
        suffix = uuid.uuid4().hex[:12]
        network = f"jarvis-net-{suffix}"
        proxy = f"jarvis-egress-{suffix}"
        self._create_network(network)
        started = False
        try:
            env = {
                "EGRESS_ALLOWED_DOMAINS": ",".join(allowed_domains),
                "EGRESS_ALLOW_HTTP": "1" if allow_http else "0",
                "EGRESS_ALLOW_PRIVATE": "1" if allow_private_for_tests else "0",
            }
            args = [
                "run", "--detach", "--name", proxy, "--label", LABEL, "--network", "bridge",
                "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--pids-limit", "64", "--memory", "128m", "--user", f"{os.getuid()}:{os.getgid()}",
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=8m",
            ]
            for key, value in env.items():
                args += ["-e", f"{key}={value}"]
            args += ["--entrypoint", "python", image, "/opt/jarvis/egress_proxy.py"]
            self._docker_run(*args, check=True)
            started = True
            self._track(proxy, True)
            self._docker_run("network", "connect", "--alias", "egress-proxy", network, proxy,
                             check=True)
            yield EgressSession(self, network, proxy, "http://egress-proxy:3128")
        finally:
            if started:
                self._docker_run("rm", "-f", proxy, timeout=20)
                self._track(proxy, False)
            self._remove_network(network)

    def logs(self, container: str) -> str:
        return self._docker_run("logs", container, timeout=20).stdout.decode("utf-8", "replace")

    def start_fixture(self, image: str, network: str, alias: str, command: Sequence[str],
                      mounts: Sequence[Mount] = ()) -> str:
        """Start a long-lived helper container on a network (used by tests for a local site)."""
        name = f"jarvis-fixture-{uuid.uuid4().hex[:12]}"
        job = SandboxJob(image=image, command=command, mounts=mounts, network=network,
                         detach=True, workdir="/tmp")
        args = self.build_args(job, name)
        index = args.index(job.image)
        args[index:index] = ["--network-alias", alias]
        self._docker_run(*args, check=True)
        self._track(name, True)
        return name

    def remove(self, container: str) -> None:
        self._docker_run("rm", "-f", container, timeout=20)
        self._track(container, False)


@dataclass
class EgressSession:
    sandbox: DockerSandbox
    network: str
    proxy_container: str
    proxy_url: str

    def proxy_log(self) -> str:
        return self.sandbox.logs(self.proxy_container)
