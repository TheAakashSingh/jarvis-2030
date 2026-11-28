"""Synthetic PCM16 mono 16 kHz audio for voice tests (no numpy needed)."""
import math
import random
from array import array

RATE = 16000


def tone(seconds: float, amplitude: int = 6000, freq: float = 220.0) -> bytes:
    samples = array("h", (
        int(amplitude * math.sin(2 * math.pi * freq * n / RATE))
        for n in range(int(seconds * RATE))
    ))
    return samples.tobytes()


def silence(seconds: float, noise: int = 20, seed: int = 1) -> bytes:
    rng = random.Random(seed)
    return array("h", (rng.randint(-noise, noise) for _ in range(int(seconds * RATE)))).tobytes()


def chunks(pcm: bytes, size: int = 3200):
    for start in range(0, len(pcm), size):
        yield pcm[start:start + size]
