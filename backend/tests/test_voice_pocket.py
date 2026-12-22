"""Pocket TTS provider with a stand-in model: streaming, trimming, stopping, not ready."""

import threading
from typing import Any

import pytest

from ray.voice.base import SpeechRequest, VoiceError
from ray.voice.providers import pocket
from ray.voice.providers.pocket import PocketTextToSpeech

np = pytest.importorskip("numpy")

FRAME = 1920  # 80 ms


class Frame:
    def __init__(self, level: float) -> None:
        self.samples = np.full(FRAME, level, dtype=np.float32)

    def numpy(self) -> Any:
        return self.samples


class Model:
    def __init__(self, levels: list[float], error: Exception | None = None) -> None:
        self.levels = levels
        self.error = error
        self.made = 0
        self.stopped = threading.Event()

    def get_state_for_audio_prompt(self, path: Any) -> str:
        return f"state:{path.name}"

    def generate_audio_stream(self, state: str, text: str, stop: threading.Event) -> Any:
        for level in self.levels:
            if stop.wait(0.001):
                self.stopped.set()
                return
            self.made += 1
            yield Frame(level)
        if self.error:
            raise self.error


def _provider(tmp_path, monkeypatch, model: Model) -> PocketTextToSpeech:
    folder = tmp_path / "pocket"
    (folder / "embeddings").mkdir(parents=True)
    for name in ("model.safetensors", "tokenizer.json"):
        (folder / name).write_bytes(b"x")
    for voice in ("fantine", "peter_yearsley"):
        (folder / "embeddings" / f"{voice}.safetensors").write_bytes(b"x")
    monkeypatch.setattr(pocket.importlib.util, "find_spec", lambda name: object())
    provider = PocketTextToSpeech(models_dir=str(tmp_path))
    provider._model = model
    return provider


async def _collect(provider: PocketTextToSpeech, voice: str = "pocket:fantine") -> list[Any]:
    return [c async for c in provider.synthesize(SpeechRequest(text="Hello.", voice=voice))]


def test_every_voice_is_short_listed_and_prefixed() -> None:
    assert 3 <= len(pocket.VOICES) <= 5
    assert all(voice.id.startswith(pocket.PREFIX) for voice in pocket.VOICES)
    assert pocket.DEFAULT_VOICE == pocket.VOICES[0].id


def test_not_ready_without_files(tmp_path) -> None:
    info = PocketTextToSpeech(models_dir=str(tmp_path)).info()
    assert info.ready is False and info.detail


async def test_streams_in_pieces_and_drops_the_silence_before_the_first_word(
    tmp_path, monkeypatch
) -> None:
    provider = _provider(tmp_path, monkeypatch, Model([0.0] * 5 + [0.5] * 20))
    chunks = await _collect(provider)
    assert [c.is_final for c in chunks][-1] is True
    assert len(chunks) > 3, "sound is handed on as it is made, not all at the end"
    # One silent frame is kept so the first word is not clipped.
    assert sum(len(c.data) for c in chunks) == 21 * FRAME * 2


async def test_a_quiet_voice_is_brought_up(tmp_path, monkeypatch) -> None:
    provider = _provider(tmp_path, monkeypatch, Model([0.1] * 3))
    loud = await _collect(provider, "pocket:peter_yearsley")
    normal = await _collect(provider, "pocket:fantine")
    peak = [np.frombuffer(c[0].data, np.int16).max() for c in (loud, normal)]
    assert peak[0] > 1.9 * peak[1]


async def test_abandoning_the_stream_stops_the_model(tmp_path, monkeypatch) -> None:
    model = Model([0.5] * 2000)
    provider = _provider(tmp_path, monkeypatch, model)
    stream = provider.synthesize(SpeechRequest(text="Hello.", voice="pocket:fantine"))
    assert (await anext(stream)).data
    await stream.aclose()  # type: ignore[attr-defined]
    assert model.stopped.wait(5) and model.made < 2000


async def test_a_failure_is_reported_as_a_voice_error(tmp_path, monkeypatch) -> None:
    provider = _provider(tmp_path, monkeypatch, Model([], error=RuntimeError("boom")))
    with pytest.raises(VoiceError, match="boom"):
        await _collect(provider)


async def test_a_missing_voice_is_an_error_not_another_voice(tmp_path, monkeypatch) -> None:
    provider = _provider(tmp_path, monkeypatch, Model([0.5]))
    with pytest.raises(VoiceError, match="Mary"):
        await _collect(provider, "pocket:mary")


def test_settings_point_at_local_files_only(tmp_path) -> None:
    text = "weights_path: hf://a\n  tokenizer_path: hf://b\n"
    path = tmp_path / "a folder" / "model.safetensors"
    changed = pocket._point_at(text, "weights_path", path)
    changed = pocket._point_at(changed, "tokenizer_path", path)
    assert "hf://" not in changed and changed.count("a folder") == 2
