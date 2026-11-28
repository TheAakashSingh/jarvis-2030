"""Real speech models: Piper TTS -> Whisper STT, and the openWakeWord detector.

These need optional packages and model files, so they skip cleanly when absent:

    JARVIS_TEST_PIPER_VOICE=/path/en_US-lessac-low.onnx  (a Piper voice)
    pip install -e '.[voice]'                            (faster-whisper, piper-tts, openwakeword)

Whisper ``tiny.en`` is fetched from the Hugging Face cache; if it cannot be loaded offline
the tests skip. They exercise software only; microphone hardware is a separate manual check.
"""
import os
import time

import pytest
from audio_helpers import chunks, silence

pytest.importorskip("numpy")
pytest.importorskip("piper")
pytest.importorskip("faster_whisper")
VOICE = os.environ.get("JARVIS_TEST_PIPER_VOICE")
pytestmark = pytest.mark.skipif(
    not VOICE or not os.path.isfile(VOICE), reason="set JARVIS_TEST_PIPER_VOICE to a Piper voice"
)


def to_16k(rate: int, pcm: bytes) -> bytes:
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if rate != 16000:
        count = int(len(samples) * 16000 / rate)
        samples = np.interp(np.linspace(0, len(samples) - 1, count),
                            np.arange(len(samples)), samples)
    return samples.astype(np.int16).tobytes()


@pytest.fixture(scope="module")
def engine():
    from jarvis_core.tts import PiperEngine

    return PiperEngine(VOICE)


@pytest.fixture(scope="module")
def transcriber():
    from jarvis_core.voice import VoiceTranscriber

    candidate = VoiceTranscriber(model_size="tiny.en")
    try:
        candidate._get_model()
    except Exception as exc:  # noqa: BLE001 - offline or model missing
        pytest.skip(f"Whisper tiny.en unavailable: {exc}")
    return candidate


def speak(engine, text: str) -> bytes:
    rate, pcm = engine.synthesize(text)
    return to_16k(rate, pcm)


def test_piper_speech_is_transcribed_by_whisper_and_faster_than_realtime(engine, transcriber):
    start = time.perf_counter()
    audio = speak(engine, "Remember that the launch review is on Tuesday.")
    synth_seconds = time.perf_counter() - start
    duration = len(audio) / 32000
    assert synth_seconds < duration  # real-time factor below 1 on this machine

    result = transcriber.transcribe_pcm(audio)
    text = result["text"].lower()
    assert "launch review" in text and "tuesday" in text and result["language"] == "en"


def test_a_streamed_session_with_real_models_returns_the_spoken_text(engine, transcriber):
    from jarvis_core.tts import PlaybackCoordinator
    from jarvis_core.voice_session import VoiceSessionManager

    manager = VoiceSessionManager(transcriber, PlaybackCoordinator(), partial_interval_seconds=60)
    session = manager.start("tester", "push_to_talk")
    audio = silence(0.4) + speak(engine, "Please turn on the study lights.") + silence(1.0)
    statuses = [manager.append(session.id, "tester", c) for c in chunks(audio, 3200)]
    assert any("speech_start" in s["events"] for s in statuses)
    assert any(s["endpoint"] for s in statuses)
    final = manager.finish(session.id, "tester")
    assert "study lights" in final["text"].lower()


def test_wake_word_fires_on_the_wake_phrase_only(engine):
    pytest.importorskip("openwakeword")
    from jarvis_core.wakeword import WakeWordUnavailable, build_wake_detector

    try:
        detector = build_wake_detector("hey_jarvis", 0.8)
    except WakeWordUnavailable as exc:
        pytest.skip(str(exc))

    def fires(text: str) -> bool:
        detector.reset()
        audio = silence(1.0) + speak(engine, text) + silence(1.0)
        return any(detector.process(chunk) for chunk in chunks(audio, 2560))

    # Synthetic speech is noisy, so assert on rates over several syntheses, not on one clip.
    positives = sum(fires("Hey Jarvis, what time is it?") for _ in range(4))
    negatives = sum(fires(text) for text in (
        "The launch review is on Tuesday", "Good morning everyone, let us begin") for _ in range(3))
    assert positives >= 2, positives
    assert negatives <= 1, negatives
