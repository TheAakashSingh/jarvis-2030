"""Local text-to-speech behind an engine protocol, with barge-in support.

Engines synthesise one sentence at a time so playback can start early and a barge-in can
stop generation between sentences. The selection rationale and benchmark are recorded in
docs/adr/0008-voice-pipeline.md.
"""
import re
import threading
from collections.abc import Callable
from typing import Any, Protocol


class TtsUnavailable(RuntimeError):
    pass


class TtsEngine(Protocol):
    name: str

    def synthesize(self, text: str) -> tuple[int, bytes]:
        """Return ``(sample_rate, mono PCM16 bytes)`` for one sentence."""
        ...


_SENTENCE = re.compile(r"(?<=[.!?।])\s+")


def split_sentences(text: str, max_sentences: int = 40) -> list[str]:
    parts = [part.strip() for part in _SENTENCE.split(text.strip()) if part.strip()]
    return parts[:max_sentences]


class PiperEngine:
    """Piper (ONNX) engine. Needs ``piper-tts`` and a downloaded voice ``.onnx`` file."""

    name = "piper"

    def __init__(self, voice_path: str) -> None:
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise TtsUnavailable("Install the voice extra: pip install -e '.[voice]'") from exc
        try:
            self._voice: Any = PiperVoice.load(voice_path)
        except (OSError, ValueError) as exc:
            raise TtsUnavailable(f"cannot load Piper voice {voice_path!r}: {exc}") from exc
        self._lock = threading.Lock()

    def synthesize(self, text: str) -> tuple[int, bytes]:
        with self._lock:  # onnxruntime sessions are not guaranteed re-entrant per voice
            chunks = list(self._voice.synthesize(text))
        if not chunks:
            return 16000, b""
        return int(chunks[0].sample_rate), b"".join(c.audio_int16_bytes for c in chunks)


def build_tts_engine(engine: str, voice_path: str | None) -> TtsEngine | None:
    if engine == "none":
        return None
    if engine == "piper":
        if not voice_path:
            raise TtsUnavailable("JARVIS_VOICE_PIPER_VOICE_PATH is required for the piper engine")
        return PiperEngine(voice_path)
    raise TtsUnavailable(f"unknown TTS engine {engine!r}")


class PlaybackCoordinator:
    """Tracks who is being spoken to so the user's voice can interrupt (barge-in)."""

    def __init__(self) -> None:
        self._active: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def begin(self, principal: str) -> threading.Event:
        interrupted = threading.Event()
        with self._lock:
            previous = self._active.get(principal)
            if previous is not None:
                previous.set()  # a new utterance replaces the old one
            self._active[principal] = interrupted
        return interrupted

    def finish(self, principal: str, token: threading.Event) -> None:
        with self._lock:
            if self._active.get(principal) is token:
                del self._active[principal]

    def is_speaking(self, principal: str) -> bool:
        with self._lock:
            token = self._active.get(principal)
            return token is not None and not token.is_set()

    def interrupt(self, principal: str) -> bool:
        with self._lock:
            token = self._active.get(principal)
            if token is None or token.is_set():
                return False
            token.set()
            return True

    def interrupt_all(self) -> None:
        with self._lock:
            for token in self._active.values():
                token.set()


def synthesize_stream(
    engine: TtsEngine, text: str, interrupted: threading.Event
) -> Callable[[], tuple[int, int, bytes] | None]:
    """Return a ``next()``-style callable yielding ``(index, sample_rate, pcm)`` or ``None``."""
    sentences = split_sentences(text)
    position = {"index": 0}

    def next_chunk() -> tuple[int, int, bytes] | None:
        if interrupted.is_set() or position["index"] >= len(sentences):
            return None
        index = position["index"]
        position["index"] += 1
        rate, pcm = engine.synthesize(sentences[index])
        return index, rate, pcm

    return next_chunk
