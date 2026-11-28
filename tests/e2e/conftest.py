"""Browser end-to-end fixtures: a real server process, a fake Ollama and system Chrome."""
import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
import wave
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


PIPER_VOICE = os.environ.get("JARVIS_TEST_PIPER_VOICE")
SPOKEN_PHRASE = "Hey Jarvis, remember that the launch review is on Tuesday."


@pytest.fixture(scope="session")
def speech_wav(tmp_path_factory) -> Path | None:
    """A spoken phrase rendered by Piper, played to Chrome as its fake microphone."""
    if not PIPER_VOICE or not os.path.isfile(PIPER_VOICE):
        return None
    pytest.importorskip("piper")
    from jarvis_core.tts import PiperEngine

    rate, pcm = PiperEngine(PIPER_VOICE).synthesize(SPOKEN_PHRASE)
    path = tmp_path_factory.mktemp("mic") / "speech.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x00\x00" * rate + pcm + b"\x00\x00" * rate * 3)
    return path


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(scope="session")
def evidence_seed(tmp_path_factory):
    """Two sealed evidence bundles written before the server starts (one gets tampered with)."""
    from jarvis_core.evidence import EvidenceStore

    base = tmp_path_factory.mktemp("evidence")
    store = EvidenceStore(base)
    seeded = {}
    for key in ("good", "tamper"):
        evidence_id, directory = store.create()
        (directory / "page.json").write_text(json.dumps({"text": "<b>untrusted</b>"}))
        (directory / "screenshot.png").write_bytes(PNG)
        store.seal(evidence_id, {"kind": "browser.read", "summary": f"seeded {key} evidence"})
        seeded[key] = (evidence_id, directory)
    return base, seeded


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def server(tmp_path_factory, speech_wav, evidence_seed):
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
        "JARVIS_EVIDENCE_DIR": str(evidence_seed[0]),
        "JARVIS_DESKTOP_ENABLED": "true",
    }
    if speech_wav is not None:  # real speech models for the voice UI tests
        env.update({
            "JARVIS_VOICE_MODEL_SIZE": "tiny.en", "JARVIS_VOICE_TTS_ENGINE": "piper",
            "JARVIS_VOICE_PIPER_VOICE_PATH": PIPER_VOICE or "",
            "JARVIS_VOICE_WAKE_WORD_ENABLED": "true",
        })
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
def browser(speech_wav):
    flags = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]
    if speech_wav is not None:
        flags.append(f"--use-file-for-fake-audio-capture={speech_wav}")
    with playwright_sync.sync_playwright() as p:
        launched = None
        for options in ({"args": flags}, {"channel": "chrome", "args": flags}):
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
