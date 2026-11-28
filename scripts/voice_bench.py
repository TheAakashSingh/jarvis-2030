#!/usr/bin/env python3
"""Measure the local voice pipeline on this machine and print JSON.

    PYTHONPATH=services/core-api/src python scripts/voice_bench.py \
        --voice /path/en_US-lessac-low.onnx [--model tiny.en] [--runs 3]

Reports Piper real-time factor and time to first audio, Whisper latency for a finished
utterance, voice-activity-detection cost per 100 ms chunk, and how long after the wake phrase
begins the detector fires. Numbers depend on the host, so they are guidance, not a gate.
"""
import argparse
import json
import statistics
import threading
import time

PHRASE = "Remember that the launch review is on Tuesday."
WAKE_PHRASE = "Hey Jarvis, what is the launch review?"


def to_16k(rate: int, pcm: bytes) -> bytes:
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if rate != 16000:
        count = int(len(samples) * 16000 / rate)
        samples = np.interp(np.linspace(0, len(samples) - 1, count),
                            np.arange(len(samples)), samples)
    return samples.astype(np.int16).tobytes()


def seconds(pcm: bytes) -> float:
    return len(pcm) / 32000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", required=True, help="Piper .onnx voice")
    parser.add_argument("--model", default="tiny.en", help="faster-whisper model size")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    from jarvis_core.tts import PiperEngine, synthesize_stream
    from jarvis_core.vad import EnergyVad
    from jarvis_core.voice import VoiceTranscriber

    report: dict[str, object] = {"model": args.model, "voice": args.voice}
    engine = PiperEngine(args.voice)
    engine.synthesize("warm up")

    factors, firsts = [], []
    for _ in range(args.runs):
        start = time.perf_counter()
        rate, pcm = engine.synthesize(PHRASE)
        elapsed = time.perf_counter() - start
        factors.append(elapsed / (len(pcm) / 2 / rate))
        start = time.perf_counter()
        next_chunk = synthesize_stream(engine, PHRASE, threading.Event())
        next_chunk()
        firsts.append(time.perf_counter() - start)
    report["tts"] = {"real_time_factor": round(statistics.median(factors), 3),
                     "first_audio_ms": round(statistics.median(firsts) * 1000)}

    audio = b"\x00\x00" * 8000 + to_16k(*engine.synthesize(PHRASE)) + b"\x00\x00" * 16000
    load_start = time.perf_counter()
    transcriber = VoiceTranscriber(model_size=args.model)
    transcriber.transcribe_pcm(audio)  # includes model load
    load_seconds = time.perf_counter() - load_start
    latencies = []
    text = ""
    for _ in range(args.runs):
        start = time.perf_counter()
        text = transcriber.transcribe_pcm(audio)["text"]
        latencies.append(time.perf_counter() - start)
    report["stt"] = {"model_load_s": round(load_seconds, 2),
                     "audio_s": round(seconds(audio), 2),
                     "utterance_latency_ms": round(statistics.median(latencies) * 1000),
                     "text": text.strip()}

    vad = EnergyVad()
    chunk = 3200
    costs = []
    for offset in range(0, len(audio) - chunk, chunk):
        start = time.perf_counter()
        vad.process(audio[offset:offset + chunk])
        costs.append(time.perf_counter() - start)
    report["vad"] = {"ms_per_100ms_chunk": round(statistics.median(costs) * 1000, 3)}

    try:
        from jarvis_core.wakeword import build_wake_detector

        detector = build_wake_detector("hey_jarvis", 0.5)
        wake = b"\x00\x00" * 16000 + to_16k(*engine.synthesize(WAKE_PHRASE)) + b"\x00\x00" * 16000
        fired_at = None
        for offset in range(0, len(wake) - 2560, 2560):
            if detector.process(wake[offset:offset + 2560]):
                fired_at = (offset + 2560) / 32000
                break
        report["wake_word"] = {"fired_after_audio_s": fired_at,
                               "speech_starts_at_s": 1.0}
    except Exception as exc:  # noqa: BLE001 - optional component
        report["wake_word"] = {"unavailable": str(exc)}

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
