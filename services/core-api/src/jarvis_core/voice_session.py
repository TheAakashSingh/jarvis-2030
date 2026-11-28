"""Streaming speech-to-text sessions with VAD, optional wake word and strict privacy.

Privacy rules (enforced here, asserted in tests):

* Audio lives only in process memory, in the session buffer. It is never written to disk and
  is zeroed when the session finishes, is aborted, idles out or the emergency stop fires.
* In wake-word mode nothing is buffered until the wake word is heard.
* Transcripts are returned to the caller and not stored; audit events record only lengths.
* Sessions are capped per principal, in duration and in chunk size.
"""
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from jarvis_core.tts import PlaybackCoordinator
from jarvis_core.vad import SAMPLE_RATE, EnergyVad
from jarvis_core.wakeword import WakeWordDetector

BYTES_PER_SECOND = SAMPLE_RATE * 2
MODES = ("push_to_talk", "wake_word")


class VoiceSessionError(RuntimeError):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class VoiceSession:
    id: str
    principal: str
    mode: str
    created: float
    last_activity: float
    vad: EnergyVad
    state: str  # "waiting" (wake word) or "listening"
    buffer: bytearray = field(default_factory=bytearray)
    last_partial_bytes: int = 0
    partial_text: str = ""
    heard_speech: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def wipe(self) -> None:
        self.buffer[:] = b"\x00" * len(self.buffer)  # overwrite before releasing
        self.buffer.clear()


class VoiceSessionManager:
    def __init__(
        self,
        transcriber: Any,
        playback: PlaybackCoordinator,
        *,
        wake_detector_factory: Callable[[], WakeWordDetector] | None = None,
        max_sessions_per_principal: int = 2,
        max_utterance_seconds: int = 60,
        max_wake_session_seconds: int = 3600,
        idle_timeout_seconds: int = 30,
        partial_interval_seconds: float = 2.0,
        max_chunk_bytes: int = 64000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transcriber = transcriber
        self.playback = playback
        self.wake_detector_factory = wake_detector_factory
        self.max_sessions_per_principal = max_sessions_per_principal
        self.max_utterance_seconds = max_utterance_seconds
        self.max_wake_session_seconds = max_wake_session_seconds
        self.idle_timeout_seconds = idle_timeout_seconds
        self.partial_interval_seconds = partial_interval_seconds
        self.max_chunk_bytes = max_chunk_bytes
        self.clock = clock
        self._sessions: dict[str, VoiceSession] = {}
        self._detectors: dict[str, WakeWordDetector] = {}
        self._lock = threading.Lock()

    # ---- lifecycle ----------------------------------------------------------------------
    def _reap(self) -> None:
        now = self.clock()
        for session_id, session in list(self._sessions.items()):
            limit = (
                self.max_wake_session_seconds if session.mode == "wake_word"
                else self.max_utterance_seconds * 2
            )
            idle = now - session.last_activity > self.idle_timeout_seconds
            if idle or now - session.created > limit:
                self._drop(session_id)

    def _drop(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id, None)
        self._detectors.pop(session_id, None)
        if session is None:
            return False
        session.wipe()
        return True

    def start(self, principal: str, mode: str) -> VoiceSession:
        if mode not in MODES:
            raise VoiceSessionError(f"mode must be one of {MODES}", 422)
        detector: WakeWordDetector | None = None
        if mode == "wake_word":
            if self.wake_detector_factory is None:
                raise VoiceSessionError("Wake-word listening is not enabled", 409)
            detector = self.wake_detector_factory()
        with self._lock:
            self._reap()
            mine = [s for s in self._sessions.values() if s.principal == principal]
            if len(mine) >= self.max_sessions_per_principal:
                raise VoiceSessionError("Too many active voice sessions", 429)
            now = self.clock()
            session = VoiceSession(
                id=uuid4().hex, principal=principal, mode=mode, created=now,
                last_activity=now, vad=EnergyVad(),
                state="waiting" if mode == "wake_word" else "listening",
            )
            self._sessions[session.id] = session
            if detector is not None:
                self._detectors[session.id] = detector
        if mode == "push_to_talk":
            # Starting to talk is itself a barge-in: stop any reply being spoken.
            self.playback.interrupt(principal)
        return session

    def _get(self, session_id: str, principal: str) -> VoiceSession:
        with self._lock:
            self._reap()
            session = self._sessions.get(session_id)
        if session is None or session.principal != principal:
            raise VoiceSessionError("Voice session not found", 404)
        return session

    def abort(self, session_id: str, principal: str) -> bool:
        session = self._get(session_id, principal)
        with self._lock:
            return self._drop(session.id)

    def abort_all(self) -> int:
        with self._lock:
            ids = list(self._sessions)
            for session_id in ids:
                self._drop(session_id)
        return len(ids)

    def active(self, principal: str | None = None) -> int:
        with self._lock:
            self._reap()
            return sum(1 for s in self._sessions.values() if principal in (None, s.principal))

    # ---- audio --------------------------------------------------------------------------
    def append(self, session_id: str, principal: str, pcm: bytes) -> dict[str, Any]:
        if len(pcm) > self.max_chunk_bytes or len(pcm) % 2:
            raise VoiceSessionError("Audio chunk must be PCM16 and within the size limit", 413)
        session = self._get(session_id, principal)
        with session.lock:
            session.last_activity = self.clock()
            events: list[str] = []
            barge_in = False
            if session.state == "waiting":
                detector = self._detectors[session.id]
                if detector.process(pcm):
                    session.state = "listening"
                    events.append("wake")
                    barge_in = self.playback.interrupt(principal)
                    session.vad.reset()
                return self._status(session, events, barge_in, None)

            vad_events = session.vad.process(pcm)
            events.extend(vad_events)
            if "speech_start" in vad_events:
                session.heard_speech = True
                barge_in = self.playback.interrupt(principal)
            if len(session.buffer) + len(pcm) > self.max_utterance_seconds * BYTES_PER_SECOND:
                raise VoiceSessionError("Utterance exceeds the maximum duration", 413)
            session.buffer.extend(pcm)
            partial = self._maybe_partial(session)
            return self._status(session, events, barge_in, partial)

    def _maybe_partial(self, session: VoiceSession) -> str | None:
        grown = len(session.buffer) - session.last_partial_bytes
        if not session.heard_speech or grown < self.partial_interval_seconds * BYTES_PER_SECOND:
            return None
        session.last_partial_bytes = len(session.buffer)
        window = bytes(session.buffer[-15 * BYTES_PER_SECOND:])
        try:
            session.partial_text = self.transcriber.transcribe_pcm(window)["text"]
        except Exception:  # noqa: BLE001 - a failed partial must not kill the session
            return None
        return session.partial_text

    def _status(
        self, session: VoiceSession, events: list[str], barge_in: bool, partial: str | None
    ) -> dict[str, Any]:
        return {
            "state": session.state,
            "events": events,
            "speaking": session.vad.in_speech,
            "endpoint": "speech_end" in events and session.heard_speech,
            "barge_in": barge_in,
            "partial": partial,
            "seconds": round(len(session.buffer) / BYTES_PER_SECOND, 2),
        }

    def finish(self, session_id: str, principal: str) -> dict[str, Any]:
        session = self._get(session_id, principal)
        with session.lock:
            audio = bytes(session.buffer)
            seconds = len(audio) / BYTES_PER_SECOND
            heard = session.heard_speech
        try:
            if not audio or not heard:
                result: dict[str, Any] = {
                    "text": "", "language": None, "language_probability": None,
                    "segments": [], "model": getattr(self.transcriber, "model_size", None),
                }
            else:
                result = self.transcriber.transcribe_pcm(audio)
        finally:
            with self._lock:
                self._drop(session.id)
        result["audio_seconds"] = round(seconds, 2)
        result["speech_seconds"] = round(session.vad.speech_seconds, 2)
        return result
