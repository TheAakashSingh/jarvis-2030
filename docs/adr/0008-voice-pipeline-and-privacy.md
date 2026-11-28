# ADR 0008: Voice pipeline and privacy

Status: accepted

## Decisions

- **Capture in the browser, processing on the server.** An `AudioWorklet` downsamples the
  microphone to 16 kHz mono PCM16 and posts ~100 ms chunks to
  `POST /v1/voice/sessions/{id}/audio`. The server runs an energy VAD, reports
  `speech_start`/`speech_end`/`endpoint` events and a partial transcript, and returns the final
  text from `POST .../finish`. Chunks are rate-limited by the normal per-principal limiter and
  size-capped (`JARVIS_VOICE_MAX_CHUNK_BYTES`, `JARVIS_VOICE_MAX_UTTERANCE_SECONDS`).
- **Two modes.** `push_to_talk` records between press and release. `wake_word` runs
  openWakeWord on a short rolling window and discards everything until the phrase fires, so
  nothing from before the wake word can be transcribed or retained.
- **Audio never persists.** Samples live in a `bytearray` per session and are zeroed when the
  utterance is finished, aborted or idles out. There is no setting that enables retention, and
  neither audio nor transcripts go to the audit log (only session lifecycle metadata, the
  principal and text lengths). Transcripts become chat text only when the dashboard submits them.
- **Visible microphone state.** The UI shows "MIC LIVE" whenever a capture stream exists and
  turns it off (stopping the tracks) the instant the user releases, untoggles hands-free, or the
  session expires, before the server finishes transcribing.
- **STT.** faster-whisper receives a float32 numpy array rather than a file path (avoids a
  decoder dependency and temp files). The model size is configurable; `tiny.en` is the fast option.
- **TTS.** Piper, selected with `JARVIS_VOICE_TTS_ENGINE`. Text is split into sentences and
  streamed as SSE so the first sentence plays while the rest synthesizes. Input is capped
  (`JARVIS_VOICE_TTS_MAX_CHARS`) and the engine is loaded once and reused.
- **Barge-in.** A `PlaybackCoordinator` tracks the active playback per principal. Starting to
  talk (push-to-talk press or a detected speech start) stops local playback and calls
  `POST /v1/voice/speak/cancel`; the next sentence is not synthesized. Emergency stop aborts
  all voice sessions and playback and blocks new ones.
- **Optional dependencies fail soft.** `GET /v1/voice/status` states what is missing and the
  controls disable themselves; the rest of the system is unaffected.

## Measured on the development host (8 CPU cores, no GPU)

`scripts/voice_bench.py`, Piper `en_US-lessac-low`, Whisper `tiny.en`:

| Measure | Result |
| --- | --- |
| TTS real-time factor | 0.08 (about 12x faster than real time) |
| TTS first audio | ~200 ms |
| STT latency for a 4.2 s utterance | ~670 ms (3 s one-time model load) |
| VAD cost | 0.2 ms per 100 ms chunk |
| Wake word | fires ~0.8 s after the phrase starts |

## Known limits

- The only wake phrase is the pre-trained `hey_jarvis`; there is no custom training.
- Energy VAD suits a quiet room; noisy environments need a model-based VAD.
- Echo cancellation relies on the browser's `echoCancellation`; hands-free with loudspeakers
  and a poor microphone can trigger itself. Real microphone and speaker quality is a manual check.
- Sessions and playback state are per process (single node).
- Whisper `tiny.en` is English only; multilingual models are slower.
