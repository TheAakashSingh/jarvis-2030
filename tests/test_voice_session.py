"""Voice session manager: streaming, endpointing, wake word and privacy guarantees."""
import tempfile

import pytest
from audio_helpers import RATE, chunks, silence, tone

from jarvis_core.tts import PlaybackCoordinator
from jarvis_core.voice_session import VoiceSessionError, VoiceSessionManager


class FakeTranscriber:
    model_size = "fake"

    def __init__(self):
        self.calls: list[int] = []

    def transcribe_pcm(self, pcm: bytes):
        self.calls.append(len(pcm))
        return {"text": f"heard {len(pcm) // (RATE * 2)}s", "language": "en",
                "language_probability": 0.9, "segments": [], "model": "fake"}


class FakeWake:
    """Fires once it has seen ``after`` bytes of loud audio."""

    def __init__(self, after=6400):
        self.seen = 0
        self.after = after

    def process(self, pcm: bytes) -> bool:
        if max(pcm, default=0) > 0 or any(pcm):
            self.seen += len(pcm)
        return self.seen >= self.after

    def reset(self):
        self.seen = 0


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def parts():
    clock = Clock()
    transcriber = FakeTranscriber()
    playback = PlaybackCoordinator()
    manager = VoiceSessionManager(
        transcriber, playback, wake_detector_factory=lambda: FakeWake(),
        partial_interval_seconds=1.0, idle_timeout_seconds=30, clock=clock,
        max_sessions_per_principal=2, max_utterance_seconds=10,
    )
    return manager, transcriber, playback, clock


def feed(manager, session, pcm, size=3200):
    last = None
    for chunk in chunks(pcm, size):
        last = manager.append(session.id, session.principal, chunk)
    return last


def test_push_to_talk_streams_partials_and_returns_the_final_transcript(parts):
    manager, transcriber, _, _ = parts
    session = manager.start("alice", "push_to_talk")
    statuses = [manager.append(session.id, "alice", c) for c in chunks(silence(0.5) + tone(2.5))]
    assert any("speech_start" in s["events"] for s in statuses)
    partials = [s["partial"] for s in statuses if s["partial"]]
    assert partials and partials[-1].startswith("heard")
    statuses = [manager.append(session.id, "alice", c) for c in chunks(silence(1.0))]
    assert any(s["endpoint"] for s in statuses)

    final = manager.finish(session.id, "alice")
    assert final["text"].startswith("heard") and final["audio_seconds"] > 3.9
    assert final["speech_seconds"] > 2.0
    with pytest.raises(VoiceSessionError) as missing:
        manager.append(session.id, "alice", b"\x00\x00")
    assert missing.value.status == 404


def test_audio_is_wiped_on_finish_abort_idle_and_stop_and_never_touches_disk(
    parts, tmp_path, monkeypatch
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    manager, _, _, clock = parts
    sessions = [manager.start("alice", "push_to_talk") for _ in range(2)]
    for session in sessions:
        feed(manager, session, tone(1.0))
    held = [s.buffer for s in sessions]
    assert all(len(b) > 0 for b in held)

    manager.abort(sessions[0].id, "alice")
    assert len(held[0]) == 0
    manager.finish(sessions[1].id, "alice")
    assert len(held[1]) == 0 and manager.active() == 0

    idle = manager.start("bob", "push_to_talk")
    feed(manager, idle, tone(0.5))
    buffer = idle.buffer
    clock.now += 31
    assert manager.active() == 0 and len(buffer) == 0

    stopped = manager.start("bob", "push_to_talk")
    feed(manager, stopped, tone(0.5))
    assert manager.abort_all() == 1 and len(stopped.buffer) == 0
    assert list(tmp_path.iterdir()) == []


def test_nothing_is_buffered_until_the_wake_word_is_heard(parts):
    manager, transcriber, _, _ = parts
    session = manager.start("alice", "wake_word")
    first = manager.append(session.id, "alice", tone(0.1))
    assert first["state"] == "waiting" and first["seconds"] == 0 and len(session.buffer) == 0
    assert transcriber.calls == []
    woke = manager.append(session.id, "alice", tone(0.1))
    assert woke["state"] == "listening" and "wake" in woke["events"]
    feed(manager, session, tone(1.0))
    assert len(session.buffer) > 0
    assert manager.finish(session.id, "alice")["text"].startswith("heard")


def test_wake_word_mode_requires_a_configured_detector():
    manager = VoiceSessionManager(FakeTranscriber(), PlaybackCoordinator())
    with pytest.raises(VoiceSessionError) as error:
        manager.start("alice", "wake_word")
    assert error.value.status == 409
    with pytest.raises(VoiceSessionError) as bad_mode:
        manager.start("alice", "always_on")
    assert bad_mode.value.status == 422


def test_barge_in_when_the_user_starts_speaking_over_a_reply(parts):
    manager, _, playback, _ = parts
    token = playback.begin("alice")
    assert playback.is_speaking("alice")
    session = manager.start("alice", "push_to_talk")  # pressing the button interrupts
    assert token.is_set() and not playback.is_speaking("alice")

    token = playback.begin("alice")
    statuses = [manager.append(session.id, "alice", c) for c in chunks(silence(0.3) + tone(0.6))]
    assert token.is_set()
    assert [s["barge_in"] for s in statuses].count(True) == 1  # reported exactly once
    assert not any(s["barge_in"] for s in statuses if "speech_start" not in s["events"])
    # Another principal's playback is untouched.
    other = playback.begin("bob")
    feed(manager, session, tone(0.5))
    assert not other.is_set()


def test_limits_and_ownership(parts):
    manager, _, _, _ = parts
    first = manager.start("alice", "push_to_talk")
    manager.start("alice", "push_to_talk")
    with pytest.raises(VoiceSessionError) as too_many:
        manager.start("alice", "push_to_talk")
    assert too_many.value.status == 429
    manager.start("bob", "push_to_talk")  # limits are per principal

    for bad in (b"\x00" * 64002, b"\x00\x00\x00"):
        with pytest.raises(VoiceSessionError) as invalid:
            manager.append(first.id, "alice", bad)
        assert invalid.value.status == 413
    for call in (lambda: manager.append(first.id, "bob", b"\x00\x00"),
                 lambda: manager.finish(first.id, "bob"),
                 lambda: manager.abort(first.id, "bob")):
        with pytest.raises(VoiceSessionError) as foreign:
            call()
        assert foreign.value.status == 404

    long_audio = tone(11.0)
    with pytest.raises(VoiceSessionError) as too_long:
        feed(manager, first, long_audio)
    assert too_long.value.status == 413


def test_finishing_without_speech_does_not_call_the_model(parts):
    manager, transcriber, _, _ = parts
    session = manager.start("alice", "push_to_talk")
    feed(manager, session, silence(1.5))
    assert manager.finish(session.id, "alice")["text"] == ""
    assert transcriber.calls == []


def test_a_failing_partial_transcription_does_not_kill_the_session(parts):
    manager, transcriber, _, _ = parts
    session = manager.start("alice", "push_to_talk")

    def explode(_pcm):
        raise RuntimeError("model crashed")

    transcriber.transcribe_pcm = explode
    status = feed(manager, session, tone(2.5))
    assert status["partial"] is None and manager.active() == 1
