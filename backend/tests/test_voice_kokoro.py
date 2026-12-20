"""Kokoro voice: sentence cutting, voice choice, fallback to Piper, streaming per sentence."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ray.config import Settings
from ray.voice.base import AudioChunk, SpeechRequest, VoiceProviderInfo
from ray.voice.manager import VoiceManager
from ray.voice.providers import kokoro
from ray.voice.providers.kokoro import KokoroTextToSpeech, split_sentences


def test_split_sentences_joins_tiny_pieces_and_strips_markup() -> None:
    parts = split_sentences("Sure. **Done.** I moved the review to Thursday. Anything else?")
    assert parts == ["Sure. Done.", "I moved the review to Thursday. Anything else?"]
    assert all("*" not in part for part in parts)


def test_split_sentences_cuts_a_long_run_at_a_comma() -> None:
    text = ", ".join(["a fairly long clause of words"] * 20)
    parts = split_sentences(text)
    assert len(parts) > 1
    assert all(len(part) <= 285 for part in parts)


def test_first_piece_is_short_so_speech_starts_early() -> None:
    parts = split_sentences(
        "Good morning. I have put your three priorities on today's plan, and moved the review."
    )
    assert parts[0] == "Good morning."
    long_first = (
        "Here is what changed on your calendar this week, and why I moved the review to Thursday."
    )
    assert len(split_sentences(long_first)[0]) <= 90


def test_split_sentences_empty() -> None:
    assert split_sentences("  \n ") == []


def test_every_listed_voice_is_known() -> None:
    assert 3 <= len(kokoro.VOICES) <= 5
    assert kokoro.DEFAULT_VOICE in {voice.id for voice in kokoro.VOICES}
    assert all(voice.id.startswith(kokoro.PREFIX) for voice in kokoro.VOICES)


def test_not_ready_without_model_files(tmp_path) -> None:
    tts = KokoroTextToSpeech(models_dir=str(tmp_path))
    info = tts.info()
    assert info.ready is False
    assert "not" in info.detail


async def test_streams_one_chunk_per_sentence(tmp_path, monkeypatch) -> None:
    tts = KokoroTextToSpeech(models_dir=str(tmp_path))
    spoken: list[tuple[str, str]] = []

    async def fake_render(text: str, voice: str, speed: float) -> tuple[bytes, int]:
        spoken.append((text, voice))
        return b"\x01\x00" * 10, 24_000

    monkeypatch.setattr(tts, "_render", fake_render)
    chunks = [
        c
        async for c in tts.synthesize(
            SpeechRequest(
                text="First, I looked at your calendar. Then I moved the review.",
                voice="kokoro:bm_george",
            )
        )
    ]
    assert [c.is_final for c in chunks] == [False, False, True]
    assert {voice for _, voice in spoken} == {"kokoro:bm_george"}


async def test_unknown_voice_falls_back_to_default(tmp_path, monkeypatch) -> None:
    tts = KokoroTextToSpeech(models_dir=str(tmp_path))
    seen: list[str] = []

    async def fake_render(text: str, voice: str, speed: float) -> tuple[bytes, int]:
        seen.append(voice)
        return b"\x00\x00", 24_000

    monkeypatch.setattr(tts, "_render", fake_render)
    _ = [
        c
        async for c in tts.synthesize(SpeechRequest(text="Hello there, this is a test.", voice="x"))
    ]
    assert seen == [kokoro.DEFAULT_VOICE]


def _manager(**overrides: object) -> VoiceManager:
    return VoiceManager(Settings(_env_file=None, **overrides))  # type: ignore[arg-type]


def test_pick_voice_prefers_the_owners_choice() -> None:
    manager = _manager()
    assert manager.pick_voice("kokoro:af_heart") == "kokoro:af_heart"
    assert manager.pick_voice(None) == manager.settings.tts_voice
    assert manager.pick_voice("default") == manager.settings.tts_voice
    assert manager.pick_voice("kokoro:nobody") == kokoro.DEFAULT_VOICE


async def test_manager_falls_back_to_piper_when_kokoro_is_missing() -> None:
    manager = _manager()
    manager.kokoro = MagicMock(spec=KokoroTextToSpeech)
    manager.kokoro.info.return_value = VoiceProviderInfo("kokoro_tts", False, "missing")
    used: list[str] = []

    async def piper(request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        used.append("piper")
        yield AudioChunk(data=b"", is_final=True)

    manager.tts = MagicMock()
    manager.tts.synthesize = piper
    _ = [c async for c in manager.synthesize(SpeechRequest(text="hi", voice="kokoro:bf_emma"))]
    assert used == ["piper"]


async def test_manager_uses_kokoro_when_ready() -> None:
    manager = _manager()
    manager.kokoro = MagicMock(spec=KokoroTextToSpeech)
    manager.kokoro.info.return_value = VoiceProviderInfo("kokoro_tts", True, "")
    got: list[str] = []

    async def fake(request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        got.append(request.voice)
        yield AudioChunk(data=b"", is_final=True)

    manager.kokoro.synthesize = fake
    _ = [c async for c in manager.synthesize(SpeechRequest(text="hi", voice="kokoro:af_heart"))]
    assert got == ["kokoro:af_heart"]


@pytest.mark.parametrize("voice", [v.id for v in kokoro.VOICES])
def test_voices_are_listed_with_readiness(voice: str) -> None:
    manager = _manager()
    listed = {v["id"]: v for v in manager.voices()}
    assert voice in listed and isinstance(listed[voice]["ready"], bool)
