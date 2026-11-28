"""Energy-based voice activity detection with an adaptive noise floor.

Dependency-free so it runs everywhere. It is intentionally simple: it finds speech onset
and end-of-utterance on 16 kHz mono PCM16, and is used for endpointing, barge-in and for
deciding when a partial transcript is worth computing. Accuracy on real microphones in
noisy rooms needs field measurement (see docs/adr/0008-voice-pipeline.md).
"""
import math
import sys
from array import array

SAMPLE_RATE = 16000


class EnergyVad:
    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        frame_ms: int = 30,
        min_rms: float = 250.0,
        snr_factor: float = 3.0,
        start_frames: int = 3,
        end_ms: int = 700,
    ) -> None:
        self.frame_samples = sample_rate * frame_ms // 1000
        self.frame_seconds = frame_ms / 1000
        self.min_rms = min_rms
        self.snr_factor = snr_factor
        self.start_frames = start_frames
        self.end_frames = max(1, end_ms // frame_ms)
        self.in_speech = False
        self.noise_floor = 0.0
        self.speech_seconds = 0.0
        self.total_seconds = 0.0
        self._loud_run = 0
        self._quiet_run = 0
        self._carry = bytearray()

    @staticmethod
    def _rms(frame: array) -> float:
        total = 0
        for sample in frame:
            total += sample * sample
        return math.sqrt(total / len(frame)) if frame else 0.0

    def threshold(self) -> float:
        return max(self.min_rms, self.noise_floor * self.snr_factor)

    def process(self, pcm: bytes) -> list[str]:
        """Feed PCM16 mono bytes; return ``speech_start`` / ``speech_end`` events in order."""
        self._carry.extend(pcm)
        frame_bytes = self.frame_samples * 2
        events: list[str] = []
        offset = 0
        while len(self._carry) - offset >= frame_bytes:
            frame = array("h")
            frame.frombytes(bytes(self._carry[offset:offset + frame_bytes]))
            if sys.byteorder == "big":
                frame.byteswap()
            offset += frame_bytes
            events.extend(self._frame(self._rms(frame)))
        del self._carry[:offset]
        return events

    def _frame(self, rms: float) -> list[str]:
        self.total_seconds += self.frame_seconds
        loud = rms > self.threshold()
        events: list[str] = []
        if not loud and not self.in_speech:
            # Only learn the floor from non-speech, and cap it so loud noise cannot mute us.
            self.noise_floor = (
                rms if self.noise_floor == 0 else 0.95 * self.noise_floor + 0.05 * rms
            )
            self.noise_floor = min(self.noise_floor, 2000.0)
        if loud:
            self._loud_run += 1
            self._quiet_run = 0
            if self.in_speech:
                self.speech_seconds += self.frame_seconds
            elif self._loud_run >= self.start_frames:
                self.in_speech = True
                self.speech_seconds += self._loud_run * self.frame_seconds
                events.append("speech_start")
        else:
            self._loud_run = 0
            if self.in_speech:
                self._quiet_run += 1
                if self._quiet_run >= self.end_frames:
                    self.in_speech = False
                    self._quiet_run = 0
                    events.append("speech_end")
        return events

    def reset(self) -> None:
        self.in_speech = False
        self._loud_run = self._quiet_run = 0
        self._carry.clear()
        self.speech_seconds = self.total_seconds = 0.0
