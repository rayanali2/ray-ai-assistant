"""A spoken conversation: speech starts early, can be stopped, and never loses the answer."""

import asyncio
import json
import threading
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import WebSocket

from ray.config import Settings
from ray.core.events import DoneEvent, TokenEvent
from ray.voice import manager as manager_module
from ray.voice.base import (
    AudioChunk,
    SpeechRequest,
    Transcript,
    VoiceError,
    VoiceProviderInfo,
)
from ray.voice.manager import AnswerVoice, VoiceManager, VoiceSession
from ray.voice.providers import local
from ray.voice.providers.kokoro import DEFAULT_VOICE, KokoroTextToSpeech
from ray.voice.providers.pocket import PocketTextToSpeech


class Answerer:
    """Stands in for the orchestrator: each answer waits to be let through."""

    def __init__(self) -> None:
        self.gates: dict[str, asyncio.Event] = {}
        self.finished: list[str] = []

    def gate(self, message: str) -> asyncio.Event:
        return self.gates.setdefault(message, asyncio.Event())

    async def run(self, session: Any, request: Any, user_name: str) -> AsyncIterator[object]:
        yield TokenEvent(text=f"First of {request.message}. ")
        await self.gate(request.message).wait()
        yield TokenEvent(text=f"Second of {request.message}.")
        self.finished.append(request.message)
        yield DoneEvent(
            conversation_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            agent_name="executive",
            speech_text="",
            duration_ms=1,
        )


def _manager(**overrides: object) -> VoiceManager:
    manager = VoiceManager(Settings(_env_file=None, **overrides))  # type: ignore[arg-type]
    manager.stt = MagicMock(spec=local.LocalSpeechToText)
    manager.stt.transcribe = AsyncMock(
        side_effect=lambda audio: Transcript(text=audio.decode(), confidence=1.0)
    )
    manager.tts = MagicMock(spec=local.LocalTextToSpeech)
    manager.kokoro = MagicMock(spec=KokoroTextToSpeech)
    manager.kokoro.info.return_value = VoiceProviderInfo("kokoro_tts", True, "")
    manager.pocket = MagicMock(spec=PocketTextToSpeech)
    manager.pocket.info.return_value = VoiceProviderInfo("pocket_tts", True, "")
    manager.pocket.has_voice.return_value = True
    return manager


class Voice:
    """A fake engine that says which voice and words it was given."""

    def __init__(self, fail_on: str = "", delay: float = 0) -> None:
        self.said: list[tuple[str, str]] = []
        self.fail_on = fail_on
        self.delay = delay

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        if self.fail_on and self.fail_on in request.text:
            raise VoiceError("broke")
        self.said.append((request.voice, request.text))
        await asyncio.sleep(self.delay)
        yield AudioChunk(data=request.text.encode(), sample_rate=24_000)
        yield AudioChunk(data=b"", sample_rate=24_000, is_final=True)


def _socket() -> tuple[AsyncMock, list[dict[str, Any]]]:
    socket = AsyncMock(spec=WebSocket)
    sent: list[dict[str, Any]] = []
    socket.send_json = AsyncMock(side_effect=sent.append)
    return socket, sent


async def _until(condition: Any) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - polling a list of sent messages
            await asyncio.sleep(0.01)


async def _say(session: VoiceSession, socket: AsyncMock, words: str) -> None:
    await session._handle_text(socket, json.dumps({"type": "start"}))
    await session._handle_bytes(socket, words.encode())
    await session._handle_text(socket, json.dumps({"type": "stop"}))


@pytest.fixture
def answerer(monkeypatch: pytest.MonkeyPatch) -> Answerer:
    answerer = Answerer()
    monkeypatch.setattr(manager_module, "Orchestrator", lambda **kwargs: answerer)
    return answerer


def _audio(sent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in sent if message["type"] == "audio" and "data" in message]


async def test_speech_starts_while_the_answer_is_still_being_written(
    answerer: Answerer,
) -> None:
    manager = _manager()
    manager.pocket.synthesize = Voice().synthesize
    socket, sent = _socket()
    session = VoiceSession(manager, uuid.uuid4())
    await _say(session, socket, "one")
    await _until(lambda: _audio(sent))
    assert answerer.finished == []
    assert {"type": "state", "state": "speaking"} in sent
    answerer.gate("one").set()
    await session.current_task  # type: ignore[misc]
    assert len(_audio(sent)) == 2
    assert sent[-1] == {"type": "state", "state": "idle"}


@pytest.mark.parametrize("message", ["hush", "barge"])
async def test_stopping_the_speech_keeps_the_whole_answer(answerer: Answerer, message: str) -> None:
    manager = _manager()
    voice = Voice()
    manager.pocket.synthesize = voice.synthesize
    socket, sent = _socket()
    session = VoiceSession(manager, uuid.uuid4())
    await _say(session, socket, "one")
    await _until(lambda: _audio(sent))
    await session._handle_text(socket, json.dumps({"type": message}))
    answerer.gate("one").set()
    await session.current_task  # type: ignore[misc]

    assert answerer.finished == ["one"]
    tokens = [m["event"]["text"] for m in sent if m.get("event", {}).get("event") == "token"]
    assert tokens == ["First of one. ", "Second of one."]
    assert [text for _, text in voice.said] == ["First of one."]
    if message == "barge":
        # The finished turn must not take the person out of their new recording.
        assert session.state == "listening"


async def test_a_new_request_waits_for_the_answer_before_it(answerer: Answerer) -> None:
    manager = _manager()
    voice = Voice()
    manager.pocket.synthesize = voice.synthesize
    socket, sent = _socket()
    session = VoiceSession(manager, uuid.uuid4())
    await _say(session, socket, "one")
    await _until(lambda: _audio(sent))
    first = session.current_task
    await _say(session, socket, "two")
    await asyncio.sleep(0.05)
    assert [m["text"] for m in sent if m["type"] == "transcript"] == ["one"]

    answerer.gate("one").set()
    answerer.gate("two").set()
    await session.current_task  # type: ignore[misc]
    assert first is not None and first.done()
    assert answerer.finished == ["one", "two"]
    # The old answer is not read out over the new one.
    assert [text for _, text in voice.said] == [
        "First of one.",
        "First of two.",
        "Second of two.",
    ]


async def test_cancel_drops_the_recording_only(answerer: Answerer) -> None:
    manager = _manager()
    manager.pocket.synthesize = Voice().synthesize
    socket, sent = _socket()
    session = VoiceSession(manager, uuid.uuid4())
    await _say(session, socket, "one")
    await _until(lambda: _audio(sent))
    await session._handle_text(socket, json.dumps({"type": "start"}))
    await session._handle_text(socket, json.dumps({"type": "cancel"}))
    answerer.gate("one").set()
    await session.current_task  # type: ignore[misc]
    assert answerer.finished == ["one"]


async def test_nothing_is_synthesised_when_spoken_replies_are_off(answerer: Answerer) -> None:
    manager = _manager()
    voice = Voice()
    manager.pocket.synthesize = voice.synthesize
    answerer.gate("one").set()
    socket, _ = _socket()
    session = VoiceSession(manager, uuid.uuid4())
    await session._handle_text(socket, json.dumps({"type": "start", "speak": False}))
    await session._handle_bytes(socket, b"one")
    await session._handle_text(socket, json.dumps({"type": "stop"}))
    await session.current_task  # type: ignore[misc]
    assert voice.said == [] and answerer.finished == ["one"]


async def test_one_voice_for_a_whole_answer_and_kokoro_if_it_cannot_start() -> None:
    manager = _manager()
    kokoro = Voice()
    manager.kokoro.synthesize = kokoro.synthesize
    manager.pocket.synthesize = Voice(fail_on="Hello").synthesize
    answer = AnswerVoice(manager, "pocket:mary")
    for text in ("Hello.", "More."):
        assert [c.data async for c in answer.say(text) if c.data]
    assert kokoro.said == [(DEFAULT_VOICE, "Hello."), (DEFAULT_VOICE, "More.")]


async def test_a_voice_that_has_been_heard_does_not_change_midway() -> None:
    manager = _manager()
    kokoro = Voice()
    manager.kokoro.synthesize = kokoro.synthesize
    manager.pocket.synthesize = Voice(fail_on="More").synthesize
    answer = AnswerVoice(manager, "pocket:mary")
    assert [c async for c in answer.say("Hello.")]
    with pytest.raises(VoiceError):
        _ = [c async for c in answer.say("More.")]
    assert kokoro.said == []


def test_without_pocket_the_answer_is_in_kokoro() -> None:
    manager = _manager()
    manager.pocket.info.return_value = VoiceProviderInfo("pocket_tts", False, "missing")
    assert AnswerVoice(manager, None).voice == DEFAULT_VOICE
    assert AnswerVoice(manager, "kokoro:af_heart").voice == "kokoro:af_heart"
    assert {v["ready"] for v in manager.voices() if str(v["id"]).startswith("pocket:")} == {False}


async def test_transcribing_does_not_stop_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """faster-whisper decodes as its segments are read; that must happen off the event loop."""
    reading_thread: list[int] = []

    def segments() -> Any:
        reading_thread.append(threading.get_ident())
        yield SimpleNamespace(text="hi")

    model = MagicMock()
    model.transcribe.return_value = (segments(), SimpleNamespace(language="en", duration=1.0))
    stt = local.LocalSpeechToText()
    stt._model = local._Lazy(lambda: model)
    assert (await stt.transcribe(b"\x00\x00" * 800)).text == "hi"
    assert reading_thread and reading_thread[0] != threading.get_ident()


@pytest.mark.parametrize(("seconds", "cut_at_pauses"), [(5, False), (90, True)])
async def test_a_long_dictation_is_cut_at_pauses(
    monkeypatch: pytest.MonkeyPatch, seconds: int, cut_at_pauses: bool
) -> None:
    heard = ([SimpleNamespace(text="hi")], SimpleNamespace(language="en", duration=seconds))
    model = MagicMock()
    model.transcribe.return_value = heard
    pipeline = MagicMock()
    pipeline.transcribe.return_value = heard
    monkeypatch.setattr(local, "BatchedInferencePipeline", lambda wrapped: pipeline)
    stt = local.LocalSpeechToText(names=["FirstMate"])
    stt._model = local._Lazy(lambda: model)

    await stt.transcribe(b"\x00\x00" * 16_000 * seconds)

    used, unused = (pipeline, model) if cut_at_pauses else (model, pipeline)
    assert used.transcribe.call_args.kwargs["hotwords"] == "FirstMate"
    unused.transcribe.assert_not_called()


async def test_preview_speaks_exactly_the_voice_asked_for_or_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ray.api.routes import voice as route

    manager = _manager()
    heard = Voice()
    manager.pocket.synthesize = heard.synthesize
    monkeypatch.setattr(route, "get_voice_manager", lambda: manager)

    for passage, text in (("short", route.PREVIEW_TEXT), ("long", route.LONG_PREVIEW_TEXT)):
        body = route.PreviewRequest(voice="pocket:mary", passage=passage)
        response = await route.preview_voice(body, uuid.uuid4())
        assert response.body.startswith(b"RIFF")
        assert heard.said[-1] == ("pocket:mary", text)
    assert [v["default"] for v in manager.voices()].count(True) == 1

    manager.pocket.info.return_value = VoiceProviderInfo("pocket_tts", False, "missing")
    with pytest.raises(route.HTTPException) as refused:
        await route.preview_voice(route.PreviewRequest(voice="pocket:mary"), uuid.uuid4())
    assert refused.value.status_code == 503
    assert [v["id"] for v in manager.voices() if v["default"]] == [DEFAULT_VOICE]
