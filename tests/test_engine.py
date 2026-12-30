"""The engine's own behaviour, with the provider faked.

The shared conformance suite asserts the fleet contract; this file keeps the
provider-specific promise: a happy path, a refused empty prompt, and a failure
reported per file.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine_elevenlabs import Engine, EngineError, InputFile  # noqa: E402
from engine_elevenlabs.catalog import load_catalog  # noqa: E402
from engine_elevenlabs.transport import ProviderError  # noqa: E402

MP3 = b"ID3\x04\x00" + b"speech"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"speech"
VOICE = "aMSt68OGf4xUZAnLpTU8"
MODEL = "elevenlabs/eleven_v3"


class FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def request_bytes(self, method, path, payload=None, *, headers=None, params=None):
        self.calls.append({"method": method, "path": path, "payload": payload, "params": params})
        if not self.script:
            raise AssertionError("unexpected extra request")
        response = self.script.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def make_engine(tmp_path, monkeypatch, client, **parameters):
    monkeypatch.setattr(Engine, "_client", lambda self: client)
    spec = load_catalog().get(MODEL)
    defaults = {k: v["default"] for k, v in spec.params.items() if "default" in v}
    profile = {
        "platform": "elevenlabs",
        "endpoint": MODEL,
        "media_type": "audio",
        "parameters": {**defaults, **parameters},
        "retry_on_429": 0,
    }
    return Engine(profile, tmp_path, api_key="test-key")


def an_input(tmp_path, prompt="a paper lantern"):
    path = tmp_path / "input.md"
    path.write_text(prompt + "\n")
    return InputFile(path=path, prompt=prompt)


def test_a_good_run_saves_the_speech_as_mp3(tmp_path, monkeypatch):
    client = FakeClient([MP3])
    results = make_engine(tmp_path, monkeypatch, client).run([an_input(tmp_path)])
    assert [result.status for result in results] == ["ok"]
    assert results[0].path.suffix == ".mp3"
    assert results[0].path.read_bytes() == MP3
    call = client.calls[0]
    assert call["path"] == f"v1/text-to-speech/{VOICE}"
    assert call["params"] == {"output_format": "mp3_44100_128"}
    assert call["payload"] == {
        "text": "a paper lantern",
        "model_id": "eleven_v3",
        "apply_text_normalization": "auto",
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }


def test_a_wav_format_is_saved_as_wav(tmp_path, monkeypatch):
    client = FakeClient([WAV])
    results = make_engine(tmp_path, monkeypatch, client, output_format="wav_44100").run(
        [an_input(tmp_path)]
    )
    assert results[0].path.suffix == ".wav"


def test_an_empty_prompt_fails_before_any_call(tmp_path, monkeypatch):
    client = FakeClient([])
    results = make_engine(tmp_path, monkeypatch, client).run([an_input(tmp_path, prompt="")])
    assert results[0].status == "error"
    assert client.calls == []


def test_an_empty_answer_is_an_error(tmp_path, monkeypatch):
    results = make_engine(tmp_path, monkeypatch, FakeClient([b""])).run([an_input(tmp_path)])
    assert results[0].status == "error"


def test_without_the_key_nothing_is_sent(tmp_path, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    client = FakeClient([])
    engine = make_engine(tmp_path, monkeypatch, client)
    engine._api_key = None
    with pytest.raises(EngineError, match="ELEVENLABS_API_KEY"):
        engine.run([an_input(tmp_path)])
    assert client.calls == []


def test_a_fatal_error_stops_the_batch(tmp_path, monkeypatch):
    client = FakeClient([ProviderError(401, "unauthorized")])
    results = make_engine(tmp_path, monkeypatch, client).run(
        [an_input(tmp_path), an_input(tmp_path)]
    )
    assert len(results) == 1


def test_the_catalogue_has_only_elevenlabs_models():
    assert len(load_catalog()) == 11


def test_sound_effects_post_to_sound_generation_and_save_the_sound(tmp_path, monkeypatch):
    client = FakeClient([WAV])
    monkeypatch.setattr(Engine, "_client", lambda self: client)
    spec = load_catalog().get("elevenlabs/eleven_text_to_sound_v3")
    defaults = {k: v["default"] for k, v in spec.params.items() if "default" in v}
    profile = {
        "endpoint": spec.model,
        "media_type": "audio",
        "parameters": {**defaults, "output_format": "wav_48000"},
        "retry_on_429": 0,
    }
    results = Engine(profile, tmp_path, api_key="test-key").run([an_input(tmp_path, "a creaking door")])
    assert results[0].path.suffix == ".wav"
    assert results[0].path.read_bytes() == WAV
    call = client.calls[0]
    assert call["path"] == "v1/sound-generation"
    assert call["params"] == {"output_format": "wav_48000"}
    assert call["payload"] == {
        "text": "a creaking door",
        "model_id": "eleven_text_to_sound_v3",
        "prompt_influence": 0.3,
        "loop": False,
    }


@pytest.mark.parametrize("model", ["music_v2_5", "music_v2"])
def test_music_sends_the_words_as_prompt_and_saves_auto_as_mp3(tmp_path, monkeypatch, model):
    client = FakeClient([MP3])
    monkeypatch.setattr(Engine, "_client", lambda self: client)
    spec = load_catalog().get(f"elevenlabs/{model}")
    defaults = {k: v["default"] for k, v in spec.params.items() if "default" in v}
    profile = {"endpoint": spec.model, "media_type": "audio", "parameters": defaults}
    results = Engine(profile, tmp_path, api_key="test-key").run([an_input(tmp_path, "slow piano")])
    assert results[0].path.suffix == ".mp3"
    assert results[0].path.read_bytes() == MP3
    call = client.calls[0]
    assert call["path"] == "v1/music"
    assert call["params"] == {"output_format": "auto"}
    assert call["payload"] == {"prompt": "slow piano", "model_id": model, "force_instrumental": False}


def test_request_bytes_passes_an_ssl_context_to_urlopen(monkeypatch):
    from engine_elevenlabs import transport

    sentinel = object()
    seen = {}

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return MP3

    def fake_urlopen(request, timeout=None, context=None):
        seen["context"] = context
        return Reply()

    monkeypatch.setattr(transport, "_ssl_context", lambda: sentinel)
    monkeypatch.setattr(transport.urllib.request, "urlopen", fake_urlopen)
    assert transport.Client("test-key").request_bytes("GET", "v1/x") == MP3
    assert seen["context"] is sentinel


LIPSYNC = "elevenlabs/eleven_lipsync_v1"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"lipsync"


class LipsyncClient:
    def __init__(self, states):
        self.states = list(states)
        self.calls = []

    def request_bytes(self, method, path, payload=None, *, headers=None, params=None, form=None):
        import json

        self.calls.append({"method": method, "path": path, "form": form})
        if method == "POST":
            return json.dumps({"lipsync_id": "ls_1", "status": "preparing"}).encode()
        return json.dumps(self.states.pop(0)).encode()


def lipsync_run(tmp_path, monkeypatch, client, references):
    monkeypatch.setattr(Engine, "_client", lambda self: client)
    monkeypatch.setattr("engine_elevenlabs.tasks.download", lambda url: MP4)
    profile = {"endpoint": LIPSYNC, "poll_interval": 0, "retry_on_429": 0}
    path = tmp_path / "shot.md"
    path.write_text("\n")
    item = InputFile(path=path, prompt="", reference_urls=["https://x/v.mp4"], references=references)
    return Engine(profile, tmp_path / "out", api_key="test-key").run([item])


def test_lipsync_posts_the_form_without_an_audio_url_the_file_does_not_give(tmp_path, monkeypatch):
    client = LipsyncClient([{"status": "completed", "outputs": {"synced_video": "https://x/s.mp4"}}])
    lipsync_run(tmp_path, monkeypatch, client, {})
    assert client.calls[0] == {
        "method": "POST",
        "path": "v1/lipsync",
        "form": {"video_url": "https://x/v.mp4", "model_id": "eleven_lipsync_v1"},
    }


def test_lipsync_polls_until_completed_and_saves_the_mp4(tmp_path, monkeypatch):
    client = LipsyncClient(
        [
            {"status": "queued"},
            {"status": "processing"},
            {"status": "completed", "outputs": {"synced_video": "https://x/s.mp4"}},
        ]
    )
    results = lipsync_run(tmp_path, monkeypatch, client, {"audio_url": ["https://x/a.mp3"]})
    assert client.calls[0]["form"]["audio_url"] == "https://x/a.mp3"
    assert [c["path"] for c in client.calls[1:]] == ["v1/lipsync/ls_1"] * 3
    assert [r.status for r in results] == ["ok"]
    assert results[0].path.suffix == ".mp4" and results[0].path.read_bytes() == MP4


def test_a_rejected_lipsync_job_is_an_error_with_the_reason_and_saves_nothing(tmp_path, monkeypatch):
    client = LipsyncClient(
        [{"status": "rejected", "error": {"message_type": "error", "error": "no face found"}}]
    )
    results = lipsync_run(tmp_path, monkeypatch, client, {})
    assert [r.status for r in results] == ["error"]
    assert "no face found" in results[0].error_msg
    assert not list((tmp_path / "out").glob("*.mp4"))
