from audio_helpers import chunks, silence, tone

from jarvis_core.vad import EnergyVad


def run(vad: EnergyVad, pcm: bytes, size: int = 3200) -> list[str]:
    events: list[str] = []
    for chunk in chunks(pcm, size):
        events.extend(vad.process(chunk))
    return events


def test_silence_produces_no_events_and_learns_the_noise_floor():
    vad = EnergyVad()
    assert run(vad, silence(2.0)) == []
    assert 0 < vad.noise_floor < 100 and not vad.in_speech


def test_speech_then_silence_gives_start_then_end_with_hangover():
    vad = EnergyVad()
    events = run(vad, silence(0.5) + tone(1.0) + silence(1.5))
    assert events == ["speech_start", "speech_end"]
    assert 0.9 < vad.speech_seconds < 1.2


def test_short_clicks_below_the_onset_length_are_ignored():
    vad = EnergyVad()
    assert run(vad, silence(0.3) + tone(0.04) + silence(1.0)) == []


def test_pause_shorter_than_the_hangover_does_not_split_an_utterance():
    vad = EnergyVad(end_ms=700)
    events = run(vad, tone(0.6) + silence(0.3) + tone(0.6) + silence(1.2))
    assert events == ["speech_start", "speech_end"]


def test_chunk_boundaries_do_not_change_the_result():
    audio = silence(0.4) + tone(0.8) + silence(1.0)
    reference = run(EnergyVad(), audio, 3200)
    for size in (2, 7, 480, 1000, 10001):
        assert run(EnergyVad(), audio, size - size % 2 or 2) == reference


def test_speech_is_detected_over_steady_background_noise():
    vad = EnergyVad()
    noise = silence(1.0, noise=200)
    assert run(vad, noise) == []
    loud = tone(1.0, amplitude=7000)
    assert run(vad, loud) == ["speech_start"]


def test_reset_clears_state():
    vad = EnergyVad()
    run(vad, tone(0.5))
    assert vad.in_speech
    vad.reset()
    assert not vad.in_speech and vad.speech_seconds == 0.0
