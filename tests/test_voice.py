import wave

import pytest

from jarvis_core.voice import InvalidAudio, VoiceTranscriber, validate_wav


class FakeSegment:
    def __init__(self, start, end, text):
        self.start = start
        self.end = end
        self.text = text


class FakeInfo:
    language = "hi"
    language_probability = 0.98


class FakeModel:
    def transcribe(self, path, **kwargs):
        assert kwargs == {"beam_size": 3, "vad_filter": True}
        return iter([FakeSegment(0.0, 1.2, "नमस्ते"), FakeSegment(1.2, 2.0, "दोस्त")]), FakeInfo()


def write_wav(path, channels=1, sample_rate=16000, sample_width=2, frames=16000):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(channels)
        audio.setframerate(sample_rate)
        audio.setsampwidth(sample_width)
        audio.writeframes(b"\x00" * frames * channels * sample_width)


def test_voice_transcriber_returns_language_and_segments(tmp_path):
    audio_path = tmp_path / "speech.wav"
    write_wav(audio_path)
    result = VoiceTranscriber(model=FakeModel()).transcribe_file(audio_path)

    assert result["text"] == "नमस्ते दोस्त"
    assert result["language"] == "hi"
    assert result["language_probability"] == 0.98
    assert len(result["segments"]) == 2


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"channels": 2}, "mono"),
        ({"sample_rate": 44100}, "16000 Hz"),
        ({"sample_width": 1}, "16-bit PCM"),
        ({"frames": 16000 * 121}, "120-second"),
    ],
)
def test_validate_wav_rejects_unsupported_audio(tmp_path, kwargs, message):
    audio_path = tmp_path / "invalid.wav"
    write_wav(audio_path, **kwargs)

    with pytest.raises(InvalidAudio, match=message):
        validate_wav(audio_path)


def test_validate_wav_rejects_non_wav_payload(tmp_path):
    audio_path = tmp_path / "not-a-wav.wav"
    audio_path.write_bytes(b"not audio")

    with pytest.raises(InvalidAudio, match="valid WAV"):
        validate_wav(audio_path)


def test_voice_transcription_endpoint_accepts_wav(monkeypatch, tmp_path):
    import io
    from fastapi.testclient import TestClient

    from jarvis_core import main
    from jarvis_core.voice import VoiceTranscriber

    audio_buffer = io.BytesIO()
    with wave.open(audio_buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setframerate(16000)
        audio.setsampwidth(2)
        audio.writeframes(b"\x00" * 32000)

    monkeypatch.setattr(main, "voice_transcriber", VoiceTranscriber(model=FakeModel()))
    client = TestClient(main.app)
    response = client.post(
        "/v1/voice/transcribe",
        content=audio_buffer.getvalue(),
        headers={"content-type": "audio/wav"},
    )

    assert response.status_code == 200
    assert response.json()["text"] == "नमस्ते दोस्त"


def test_voice_transcription_endpoint_rejects_wrong_content_type():
    from fastapi.testclient import TestClient

    from jarvis_core.main import app

    response = TestClient(app).post(
        "/v1/voice/transcribe",
        content=b"not wav",
        headers={"content-type": "application/octet-stream"},
    )
    assert response.status_code == 415
