"""Voice HTTP API: sessions, privacy posture, emergency stop, TTS streaming and barge-in."""
import base64
import json

import pytest
from audio_helpers import chunks, silence, tone
from auth_helpers import ADMIN_HEADERS, API_HEADERS, API_PRINCIPAL
from fastapi.testclient import TestClient

from jarvis_core import main
from jarvis_core.main import app

api = TestClient(app, headers=API_HEADERS)
admin = TestClient(app, headers=ADMIN_HEADERS)
OCTET = {"Content-Type": "application/octet-stream"}


class FakeTranscriber:
    model_size = "fake"

    def transcribe_pcm(self, pcm):
        return {"text": "remember the launch review", "language": "en",
                "language_probability": 1.0, "segments": [], "model": "fake"}

    def available(self):
        return True


class FakeEngine:
    name = "fake-tts"

    def __init__(self, interrupt_after=None):
        self.interrupt_after = interrupt_after
        self.calls = 0

    def synthesize(self, text):
        self.calls += 1
        if self.interrupt_after is not None and self.calls == self.interrupt_after:
            main.playback.interrupt(API_PRINCIPAL)  # the user starts talking
        return 22050, text.encode()[:8].ljust(8, b".")


@pytest.fixture(autouse=True)
def _voice_fixtures(monkeypatch):
    monkeypatch.setattr(main.voice_sessions, "transcriber", FakeTranscriber())
    monkeypatch.setattr(main.voice_transcriber, "_model", object())  # reports STT as available
    main.voice_sessions.abort_all()
    yield
    main.voice_sessions.abort_all()
    admin.delete("/v1/emergency-stop")


def test_status_reports_the_privacy_posture():
    status = api.get("/v1/voice/status").json()
    assert status["audio_retention"] == "none" and status["enabled"] is True
    assert status["stt_available"] is True and status["tts"]["engine"] == "none"
    assert status["wake_word"]["enabled"] is False
    assert TestClient(app).get("/v1/voice/status").status_code == 401


def test_session_lifecycle_over_http_with_audit_that_contains_no_content():
    started = api.post("/v1/voice/sessions", json={"mode": "push_to_talk"})
    assert started.status_code == 201
    session_id = started.json()["id"]
    assert api.get("/v1/voice/status").json()["active_sessions"] == 1

    statuses = [
        api.post(f"/v1/voice/sessions/{session_id}/audio", content=chunk, headers=OCTET).json()
        for chunk in chunks(silence(0.3) + tone(1.2) + silence(1.0))
    ]
    assert any("speech_start" in s["events"] for s in statuses)
    assert any(s["endpoint"] for s in statuses)

    final = api.post(f"/v1/voice/sessions/{session_id}/finish").json()
    assert final["text"] == "remember the launch review" and final["audio_seconds"] > 2.0
    assert api.get("/v1/voice/status").json()["active_sessions"] == 0
    assert api.post(f"/v1/voice/sessions/{session_id}/finish").status_code == 404

    events = main.audit_log.events(limit=20, event_type="voice.session_finished", newest_first=True)
    details = json.dumps(events[0]["details"])
    assert "remember" not in details and events[0]["details"]["text_length"] == 26


def test_input_validation_and_ownership():
    session_id = api.post("/v1/voice/sessions", json={}).json()["id"]
    url = f"/v1/voice/sessions/{session_id}/audio"
    wrong_type = api.post(url, content=b"\x00\x00", headers={"Content-Type": "audio/wav"})
    assert wrong_type.status_code == 415
    assert api.post(url, content=b"\x00" * 70000, headers=OCTET).status_code == 413
    assert api.post(url, content=b"\x00\x00\x00", headers=OCTET).status_code == 413
    assert api.post("/v1/voice/sessions", json={"mode": "always_on"}).status_code == 422
    assert admin.post(url, content=b"\x00\x00", headers=OCTET).status_code == 404
    assert admin.delete(f"/v1/voice/sessions/{session_id}").status_code == 404
    assert api.delete(f"/v1/voice/sessions/{session_id}").json() == {"aborted": True}
    assert api.post("/v1/voice/sessions", json={"mode": "wake_word"}).status_code == 409


def test_session_cap_is_enforced_per_principal():
    ids = [api.post("/v1/voice/sessions", json={}).json()["id"] for _ in range(2)]
    assert api.post("/v1/voice/sessions", json={}).status_code == 429
    assert admin.post("/v1/voice/sessions", json={}).status_code == 201
    for session_id in ids:
        api.delete(f"/v1/voice/sessions/{session_id}")


def test_emergency_stop_kills_active_sessions_and_blocks_new_ones():
    session_id = api.post("/v1/voice/sessions", json={}).json()["id"]
    assert admin.post("/v1/emergency-stop", json={"reason": "voice drill"}).status_code == 200
    assert api.get("/v1/voice/status").json()["active_sessions"] == 0
    assert api.post(
        f"/v1/voice/sessions/{session_id}/audio", content=b"\x00\x00", headers=OCTET
    ).status_code == 409
    assert api.post("/v1/voice/sessions", json={}).status_code == 409
    admin.delete("/v1/emergency-stop")
    assert api.post("/v1/voice/sessions", json={}).status_code == 201


def test_voice_can_be_disabled_entirely(monkeypatch):
    monkeypatch.setattr(main.settings, "voice_enabled", False)
    assert api.post("/v1/voice/sessions", json={}).status_code == 403
    assert api.post("/v1/voice/speak", json={"text": "hi"}).status_code == 403
    assert api.post("/v1/voice/transcribe", content=b"x",
                    headers={"Content-Type": "audio/wav"}).status_code == 403
    assert api.get("/v1/voice/status").json()["enabled"] is False


def sse(response) -> list[tuple[str, dict]]:
    out = []
    for block in response.text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((fields["event"], json.loads(fields["data"])))
    return out


def test_speak_streams_one_audio_event_per_sentence(monkeypatch):
    monkeypatch.setitem(main._tts_cache, "engine", FakeEngine())
    response = api.post("/v1/voice/speak", json={"text": "First one. Second one! Third?"})
    events = sse(response)
    assert [name for name, _ in events] == ["start", "audio", "audio", "audio", "done"]
    first = events[1][1]
    assert first["sample_rate"] == 22050 and base64.b64decode(first["pcm"]).startswith(b"First on")
    assert not main.playback.is_speaking(API_PRINCIPAL)


def test_speaking_stops_between_sentences_when_the_user_barges_in(monkeypatch):
    monkeypatch.setitem(main._tts_cache, "engine", FakeEngine(interrupt_after=2))
    events = sse(api.post("/v1/voice/speak", json={"text": "A one. B two. C three. D four."}))
    names = [name for name, _ in events]
    assert names[-1] == "interrupted" and names.count("audio") == 2


def test_speech_session_audio_interrupts_a_reply_in_progress(monkeypatch):
    token = main.playback.begin(API_PRINCIPAL)
    session_id = api.post("/v1/voice/sessions", json={}).json()["id"]
    assert token.is_set()  # pressing push-to-talk is a barge-in
    assert api.post("/v1/voice/speak/cancel").json() == {"cancelled": False}
    api.delete(f"/v1/voice/sessions/{session_id}")


def test_speak_errors(monkeypatch):
    assert api.post("/v1/voice/speak", json={"text": "hello"}).status_code == 503  # no engine
    monkeypatch.setitem(main._tts_cache, "engine", FakeEngine())
    assert api.post("/v1/voice/speak", json={"text": "x" * 1001}).status_code == 413
    assert api.post("/v1/voice/speak", json={"text": ""}).status_code == 422
    assert TestClient(app).post("/v1/voice/speak", json={"text": "hi"}).status_code == 401
