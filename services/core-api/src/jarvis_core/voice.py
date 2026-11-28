import wave
from pathlib import Path
from typing import Any


class VoiceDependencyMissing(RuntimeError):
    """The optional faster-whisper runtime is not installed."""


class InvalidAudio(ValueError):
    """Audio does not meet the bounded WAV input contract."""


def validate_wav(path: str | Path, max_duration_seconds: int = 120) -> None:
    try:
        with wave.open(str(path), "rb") as audio:
            if audio.getnchannels() != 1:
                raise InvalidAudio("Audio must be mono")
            if audio.getframerate() != 16000:
                raise InvalidAudio("Audio sample rate must be 16000 Hz")
            if audio.getsampwidth() != 2 or audio.getcomptype() != "NONE":
                raise InvalidAudio("Audio must be uncompressed 16-bit PCM WAV")
            if audio.getnframes() > audio.getframerate() * max_duration_seconds:
                raise InvalidAudio("Audio exceeds the 120-second limit")
    except (wave.Error, EOFError) as exc:
        raise InvalidAudio("Request body is not a valid WAV file") from exc


class VoiceTranscriber:
    """CPU-oriented faster-whisper adapter; model loading is lazy and injectable for tests."""

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        model: Any | None = None,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = model

    def _get_model(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise VoiceDependencyMissing(
                    "Install the optional voice dependencies with pip install -e '.[voice]'"
                ) from exc
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def transcribe_file(self, path: str | Path) -> dict[str, Any]:
        validate_wav(path)
        segments, info = self._get_model().transcribe(
            str(path),
            beam_size=3,
            vad_filter=True,
        )
        transcript_segments: list[dict[str, Any]] = [
            {
                "start": float(segment.start),
                "end": float(segment.end),
                "text": str(segment.text).strip(),
            }
            for segment in segments
        ]
        return {
            "text": " ".join(str(item["text"]) for item in transcript_segments).strip(),
            "language": getattr(info, "language", None),
            "language_probability": getattr(info, "language_probability", None),
            "segments": transcript_segments,
            "model": self.model_size,
        }
