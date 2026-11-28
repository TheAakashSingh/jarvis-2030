"""Wake-word detection behind a small protocol.

Audio is only ever handed to the detector in 80 ms frames and is not retained by the
session while it is waiting for the wake word.
"""
import os
from pathlib import Path
from typing import Any, Protocol

FRAME_SAMPLES = 1280  # 80 ms at 16 kHz, the frame size openWakeWord expects


class WakeWordUnavailable(RuntimeError):
    pass


class WakeWordDetector(Protocol):
    def process(self, pcm: bytes) -> bool: ...

    def reset(self) -> None: ...


class OpenWakeWordDetector:
    """openWakeWord ONNX adapter. ``model`` is a bundled name (e.g. ``hey_jarvis``) or a path."""

    def __init__(self, model: str = "hey_jarvis", threshold: float = 0.5) -> None:
        try:
            import numpy
            import openwakeword
            from openwakeword.model import Model
        except ImportError as exc:  # pragma: no cover - exercised only without the extra
            raise WakeWordUnavailable(
                "Install the wake-word extra: pip install -e '.[voice]'"
            ) from exc
        self._np: Any = numpy
        path = Path(model)
        if not path.is_file():
            bundled = Path(openwakeword.__file__).parent / "resources" / "models"
            matches = sorted(bundled.glob(f"{model}*.onnx"))
            if not matches:
                raise WakeWordUnavailable(f"wake-word model {model!r} was not found")
            path = matches[0]
        try:
            self._model = Model(wakeword_model_paths=[str(path)])
        except TypeError:  # newer openWakeWord renamed the argument
            self._model = Model(wakeword_models=[str(path)], inference_framework="onnx")
        self.threshold = threshold
        self._pending = bytearray()
        self._streak = 0

    def process(self, pcm: bytes) -> bool:
        self._pending.extend(pcm)
        step = FRAME_SAMPLES * 2
        detected = False
        while len(self._pending) >= step:
            frame = self._np.frombuffer(bytes(self._pending[:step]), dtype=self._np.int16)
            del self._pending[:step]
            score = max(self._model.predict(frame).values(), default=0.0)
            # Two consecutive frames above threshold cut single-frame false triggers.
            self._streak = self._streak + 1 if score >= self.threshold else 0
            detected = detected or self._streak >= 2
        return detected

    def reset(self) -> None:
        self._pending.clear()
        self._streak = 0
        try:
            self._model.reset()
        except AttributeError:  # pragma: no cover
            pass


def build_wake_detector(model: str, threshold: float) -> WakeWordDetector:
    if os.environ.get("JARVIS_WAKE_WORD_DISABLE") == "1":  # pragma: no cover - ops escape hatch
        raise WakeWordUnavailable("wake word disabled by environment")
    return OpenWakeWordDetector(model, threshold)
