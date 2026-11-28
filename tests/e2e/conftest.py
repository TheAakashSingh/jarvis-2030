"""Browser end-to-end fixtures: a real server process, a fake Ollama and system Chrome."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
API_TOKEN = "e2e-api-token-" + "a" * 32
ADMIN_TOKEN = "e2e-admin-token-" + "b" * 32

playwright_sync = pytest.importorskip("playwright.sync_api")


class FakeOllama(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": "qwen2.5:3b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        for piece in ("Hello ", "from ", "the local model"):
            self.wfile.write(json.dumps({"response": piece, "done": False}).encode() + b"\n")
            self.wfile.flush()
            time.sleep(0.05)
        self.wfile.write(json.dumps({"response": "", "done": True}).encode() + b"\n")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    from jarvis_core.memory import MemoryCipher

    fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    data = tmp_path_factory.mktemp("e2e-data")
    port = _free_port()
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "services" / "core-api" / "src"),
        "JARVIS_API_TOKEN": API_TOKEN, "JARVIS_ADMIN_TOKEN": ADMIN_TOKEN,
        "JARVIS_API_PRINCIPAL": "e2e-user", "JARVIS_ADMIN_PRINCIPAL": "e2e-admin",
        "JARVIS_HOST": "127.0.0.1", "JARVIS_PORT": str(port),
        "JARVIS_MEMORY_DB_PATH": str(data / "m.db"), "JARVIS_TASK_DB_PATH": str(data / "t.db"),
        "JARVIS_APPROVAL_DB_PATH": str(data / "a.db"), "JARVIS_AUDIT_DB_PATH": str(data / "au.db"),
        "JARVIS_CONVERSATION_DB_PATH": str(data / "c.db"),
        "JARVIS_EMERGENCY_STOP_PATH": str(data / "STOP"),
        "JARVIS_LOCAL_WORKER_ENABLED": "true", "JARVIS_WORKER_POLL_SECONDS": "0.2",
        "JARVIS_MEMORY_ENCRYPTION_KEY": MemoryCipher.generate_key(),
        "JARVIS_OLLAMA_BASE_URL": f"http://127.0.0.1:{fake.server_port}",
        "JARVIS_RATE_LIMIT_REQUESTS": "100000",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "jarvis_core.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        process.kill()
        pytest.fail("server did not start: " + (process.stdout.read() or b"").decode())
    yield base
    process.terminate()
    process.wait(timeout=10)
    fake.shutdown()


# Module scope: Playwright's sync driver keeps an event loop running in this thread, which
# would break later tests that call asyncio.run() if it outlived this module.
@pytest.fixture(scope="module")
def browser():
    with playwright_sync.sync_playwright() as p:
        launched = None
        for options in ({}, {"channel": "chrome"}):
            try:
                launched = p.chromium.launch(**options)
                break
            except Exception:  # noqa: BLE001 - any launch failure means "no usable browser"
                continue
        if launched is None:
            pytest.skip("no Chromium or Chrome available for end-to-end tests")
        yield launched
        launched.close()


@pytest.fixture
def make_page(browser, server):
    contexts = []

    def _open(token: str | None = None):
        context = browser.new_context()
        contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(8000)
        page.goto(server)
        if token:
            page.get_by_test_id("login-token").fill(token)
            page.get_by_test_id("login-submit").click()
            page.get_by_test_id("who").wait_for()
        return page

    yield _open
    for context in contexts:
        context.close()
