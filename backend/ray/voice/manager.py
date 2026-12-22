"""Voice runtime: wires STT, TTS, and wake-word into one local pipeline.

The manager is intentionally small. It loads optional local providers, exposes a
single ``info()`` surface for ``/health``, and creates per-connection sessions
that drive the ``/voice/stream`` WebSocket.
"""

import asyncio
import base64
import contextlib
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field

import structlog
from fastapi import WebSocket

from ray.api.sse import format_event
from ray.config import Settings, get_settings
from ray.core.contracts import RayRequest
from ray.core.orchestrator import Orchestrator
from ray.domain.enums import Modality
from ray.llm.catalog import CATALOG
from ray.services import user_service, workspace_service
from ray.voice import names
from ray.voice.base import AudioChunk, SpeechRequest, VoiceError
from ray.voice.providers import kokoro, pocket
from ray.voice.providers.kokoro import KokoroTextToSpeech
from ray.voice.providers.local import LocalSpeechToText, LocalTextToSpeech, LocalWakeWord
from ray.voice.providers.pocket import PocketTextToSpeech
from ray.voice.spoken import SpokenText, spoken

log = structlog.get_logger()


_shared: "VoiceManager | None" = None


def _get_voice_manager() -> "VoiceManager":
    """One manager per process, so the voice model is loaded once, not on every request."""
    global _shared
    settings = get_settings()
    if _shared is None or _shared.settings is not settings:
        _shared = VoiceManager(settings)
    return _shared


@dataclass
class VoiceCapabilities:
    """Snapshot reported by ``/health``."""

    stt_backend: str
    tts_backend: str
    wake_word_enabled: bool
    wake_words: list[str] = field(default_factory=lambda: ["ray", "jarvis"])
    local_ready: bool = False
    local_detail: str = ""


class VoiceManager:
    """Owns local voice provider instances for the process lifetime."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.stt = self._build_stt()
        self.tts = self._build_tts()
        self.kokoro = KokoroTextToSpeech(
            models_dir=self.settings.voice_models_dir, model_file=self.settings.kokoro_model
        )
        self.pocket = PocketTextToSpeech(models_dir=self.settings.voice_models_dir)
        self.wake = self._build_wake()

    def _build_stt(self) -> LocalSpeechToText:
        return LocalSpeechToText(
            model_name=self.settings.stt_model,
            language=self.settings.stt_language,
            # The recogniser only reads so many hints, so the owner's names go first.
            names=list(
                dict.fromkeys(
                    [
                        *self.settings.voice_names,
                        *names.NAMES,
                        *(word.capitalize() for word in self.settings.wake_words),
                        *(entry.label for entry in CATALOG),
                        *workspace_service.projects(self.settings),
                    ]
                )
            ),
        )

    def _build_tts(self) -> LocalTextToSpeech:
        """Piper: the last fallback, used when neither Pocket TTS nor Kokoro is installed."""
        configured = self.settings.tts_voice
        return LocalTextToSpeech(
            voice_path=(
                self.settings.tts_fallback_voice
                if configured.startswith((kokoro.PREFIX, pocket.PREFIX))
                else configured
            ),
            length_scale=self.settings.tts_length_scale,
            voice_models_dir=self.settings.voice_models_dir,
        )

    def _build_wake(self) -> LocalWakeWord:
        return LocalWakeWord(
            model_path=self.settings.wake_word_model,
            keywords=self.settings.wake_words,
            stt_model=self.settings.stt_model,
            stt_language=self.settings.stt_language,
        )

    def info(self) -> VoiceCapabilities:
        stt_info = self.stt.info()
        tts_info = self.tts.info()
        kokoro_info = self.kokoro.info()
        if kokoro_info.ready:
            tts_info = kokoro_info
        if self._pocket_ready(self.pick_voice()):
            tts_info = self.pocket.info()
        wake_info = self.wake.info()
        ready = stt_info.ready and tts_info.ready
        details = []
        if not stt_info.ready:
            details.append(f"stt: {stt_info.detail}")
        if not tts_info.ready:
            details.append(f"tts: {tts_info.detail}")
        if self.settings.wake_word_enabled and not wake_info.ready:
            details.append(f"wake: {wake_info.detail}")
        return VoiceCapabilities(
            stt_backend=self.settings.stt_backend,
            tts_backend=self.settings.tts_backend,
            wake_word_enabled=self.settings.wake_word_enabled,
            wake_words=self.settings.wake_words,
            local_ready=ready,
            local_detail="; ".join(details) if details else "",
        )

    def pick_voice(self, wanted: str | None = None) -> str:
        """The voice to use: the one asked for, else the configured one."""
        voice = wanted if wanted and wanted != "default" else self.settings.tts_voice
        if voice.startswith(kokoro.PREFIX) and kokoro.voice_choice(voice) is None:
            voice = kokoro.DEFAULT_VOICE
        if voice.startswith(pocket.PREFIX) and pocket.voice_choice(voice) is None:
            voice = pocket.DEFAULT_VOICE
        return voice

    def _pocket_ready(self, voice: str) -> bool:
        return (
            voice.startswith(pocket.PREFIX)
            and self.pocket.info().ready
            and self.pocket.has_voice(voice)
        )

    def voices(self) -> list[dict[str, object]]:
        kokoro_ready = self.kokoro.info().ready
        unchosen = AnswerVoice(self, None).voice
        return [
            {
                "id": v.id,
                "label": v.label,
                "description": v.description,
                "ready": self._pocket_ready(v.id),
                "default": v.id == unchosen,
            }
            for v in pocket.VOICES
        ] + [
            {
                "id": v.id,
                "label": v.label,
                "description": v.description,
                "ready": kokoro_ready,
                "default": v.id == unchosen,
            }
            for v in kokoro.VOICES
        ]

    async def speak_as(
        self, voice: str, request: SpeechRequest
    ) -> AsyncGenerator[AudioChunk, None]:
        """Speak with exactly this engine. Piper stands in only when Kokoro is missing."""
        request = SpeechRequest(
            text=request.text, voice=voice, speed=request.speed, metadata=request.metadata
        )
        if voice.startswith(pocket.PREFIX):
            engine = self.pocket.synthesize(request)
        elif voice.startswith(kokoro.PREFIX) and self.kokoro.info().ready:
            engine = self.kokoro.synthesize(request)
        else:
            engine = self.tts.synthesize(request)
        try:
            async for chunk in engine:
                yield chunk
        finally:
            if isinstance(engine, AsyncGenerator):
                await engine.aclose()

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        """Speak one complete piece of text, falling back to Kokoro if need be."""
        answer = AnswerVoice(self, request.voice, request.speed)
        async with contextlib.aclosing(answer.say(request.text)) as chunks:
            async for chunk in chunks:
                yield chunk

    async def warm(self, wanted: str | None = None) -> None:
        """Get hearing and the voice ready, so the first answer does not wait for loading."""

        async def voice() -> None:
            chosen = self.pick_voice(wanted)
            if self._pocket_ready(chosen):
                await self.pocket.warm(chosen)
            else:
                await self.kokoro.warm()

        for outcome in await asyncio.gather(self.stt.warm(), voice(), return_exceptions=True):
            if isinstance(outcome, Exception):  # warming is only an optimisation
                log.warning("voice.warm_failed", error=str(outcome))

    async def session(self, user_id: uuid.UUID) -> "VoiceSession":
        return VoiceSession(self, user_id)


class AnswerVoice:
    """The one voice an answer is spoken in, from its first sentence to its last."""

    def __init__(self, manager: VoiceManager, wanted: str | None, speed: float = 1.0) -> None:
        self.manager = manager
        self.speed = speed
        self.voice = manager.pick_voice(wanted)
        if self.voice.startswith(pocket.PREFIX) and not manager._pocket_ready(self.voice):
            self.voice = kokoro.DEFAULT_VOICE
        self._heard = False

    async def say(self, text: str) -> AsyncGenerator[AudioChunk, None]:
        request = SpeechRequest(text=text, speed=self.speed)
        try:
            async with contextlib.aclosing(self.manager.speak_as(self.voice, request)) as chunks:
                async for chunk in chunks:
                    self._heard = self._heard or bool(chunk.data)
                    yield chunk
        except Exception as exc:
            # Once Ray has been heard, changing voice would be worse than stopping.
            if self._heard or not self.voice.startswith(pocket.PREFIX):
                raise
            log.warning("voice.pocket_failed", error=str(exc))
            self.voice = kokoro.DEFAULT_VOICE
            async for chunk in self.say(text):
                yield chunk


class _Speech:
    """Speaks one answer's sentences as they arrive. Stopping it leaves the answer alone."""

    def __init__(self, session: "VoiceSession", websocket: WebSocket, turn: int) -> None:
        self.session = session
        self.websocket = websocket
        self.turn = turn
        self.stopped = not session.speak or turn != session.turn
        self._pieces: asyncio.Queue[str | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    def say(self, pieces: list[str]) -> None:
        for piece in pieces:
            if self.stopped:
                return
            self._pieces.put_nowait(piece)
            if self._task is None:
                self._task = asyncio.create_task(self._run())

    async def finish(self) -> None:
        """Wait until everything has been said, or until someone stops it."""
        if self._task is None:
            if not self.stopped:
                await self.session._send(self.websocket, "audio", {"is_final": True})
            return
        self._pieces.put_nowait(None)
        await asyncio.wait([self._task])

    def stop(self) -> None:
        self.stopped = True
        if self._task is not None:
            self._task.cancel()

    async def _run(self) -> None:
        session, websocket = self.session, self.websocket
        voice = AnswerVoice(session.manager, session.voice)
        started = False
        try:
            while (piece := await self._pieces.get()) is not None:
                async with contextlib.aclosing(voice.say(piece)) as chunks:
                    async for chunk in chunks:
                        if not chunk.data:
                            continue
                        if not started:
                            started = True
                            await session._set_state(websocket, "speaking", self.turn)
                        await session._send(
                            websocket,
                            "audio",
                            {
                                "data": base64.b64encode(chunk.data).decode("ascii"),
                                "sample_rate": chunk.sample_rate,
                                "is_final": False,
                            },
                        )
            await session._send(websocket, "audio", {"is_final": True})
        except Exception as exc:
            self.stopped = True
            log.warning("voice.tts_failed", error=str(exc))
            await session._send(websocket, "audio", {"is_final": True, "error": str(exc)})


class VoiceSession:
    """One WebSocket connection's state machine.

    States: armed -> listening -> thinking -> speaking -> armed
    The wake word, if enabled, keeps the session armed and monitors incoming audio
    for the activation phrase. Without it the client must send a ``start`` message.

    The connection stays open from one turn to the next. Speaking is separate from
    answering: ``hush`` and ``barge`` stop the voice and nothing else, so the answer
    is still finished, shown and kept. A request made while an answer is being written
    is answered after it. Only closing the connection abandons an answer.
    """

    def __init__(self, manager: VoiceManager, user_id: uuid.UUID) -> None:
        self.manager = manager
        self.user_id = user_id
        self.state = self._resting
        self.audio_buffer = bytearray()
        self.current_task: asyncio.Task[None] | None = None
        self.turn = 0
        """Counts recordings. An answer to an older one no longer speaks."""
        # Kept across turns so a spoken follow-up has something to follow.
        self.conversation_id: uuid.UUID | None = None
        self.provider: str | None = None
        """Who the person picked to answer, if anyone."""
        self.voice: str | None = None
        """The voice the owner chose in Settings, if any."""
        self.speak = True
        """False when the person has spoken replies turned off."""
        self._speech: _Speech | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._sending = asyncio.Lock()
        self._warm_task: asyncio.Task[None] | None = None

    @property
    def _resting(self) -> str:
        return "armed" if self.manager.settings.wake_word_enabled else "idle"

    async def run(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._warm_task = asyncio.create_task(self._warm())
        await self._send_state(websocket)

        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break

                if message.get("text") is not None:
                    await self._handle_text(websocket, message["text"])
                elif message.get("bytes") is not None:
                    await self._handle_bytes(websocket, message["bytes"])
        finally:
            self._hush()
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _chosen_voice(self) -> str | None:
        from ray.db.session import get_sessionmaker

        async with get_sessionmaker()() as session:
            user = await user_service.get_user(session, self.user_id)
            chosen = user.preferences.get("tts_voice") if user is not None else None
        return chosen if isinstance(chosen, str) else None

    async def _warm(self) -> None:
        try:
            await self.manager.warm(await self._chosen_voice())
        except Exception as exc:  # warming is only an optimisation
            log.warning("voice.warm_failed", error=str(exc))

    def _hush(self) -> None:
        if self._speech is not None:
            self._speech.stop()

    async def _handle_text(self, websocket: WebSocket, text: str) -> None:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            await self._send_error(websocket, "expected JSON control message")
            return

        msg_type = data.get("type")

        if msg_type in ("start", "barge"):
            self.turn += 1
            self._hush()
            self.audio_buffer.clear()
            # The screen says which conversation this is; none means a new one.
            if "conversation_id" in data:
                self.conversation_id = None
                with contextlib.suppress(ValueError):
                    self.conversation_id = uuid.UUID(str(data["conversation_id"]))
            if msg_type == "start":
                self.provider = str(data["provider"])[:40] if data.get("provider") else None
                self.speak = data.get("speak") is not False
            self.state = "listening"
            await self._send_state(websocket)
        elif msg_type == "stop":
            audio = bytes(self.audio_buffer)
            self.audio_buffer.clear()
            self.state = "thinking"
            await self._send_state(websocket)
            self.current_task = asyncio.create_task(
                self._answer(websocket, audio, self.turn, self.current_task)
            )
            self._tasks.add(self.current_task)
            self.current_task.add_done_callback(self._tasks.discard)
        elif msg_type == "hush":
            self._hush()
        elif msg_type == "cancel":
            # The recording is thrown away; an answer still being written is not.
            self.audio_buffer.clear()
            self.state = self._resting
            await self._send_state(websocket)
        else:
            await self._send_error(websocket, f"unknown type: {msg_type}")

    async def _handle_bytes(self, websocket: WebSocket, audio: bytes) -> None:
        if self.state == "armed":
            if self.manager.settings.wake_word_enabled:
                event = await self.manager.wake.feed(audio)
                if event is not None:
                    await self._send(
                        websocket,
                        "wake",
                        {
                            "phrase": event.phrase,
                            "confidence": event.confidence,
                            "detected_at": event.detected_at.isoformat(),
                        },
                    )
                    self.turn += 1
                    self.audio_buffer.clear()
                    self.state = "listening"
                    await self._send_state(websocket)
            return

        if self.state == "listening":
            self.audio_buffer.extend(audio)
            await self._send(websocket, "partial", {"bytes": len(self.audio_buffer)})

    async def _answer(
        self,
        websocket: WebSocket,
        audio: bytes,
        turn: int,
        previous: "asyncio.Task[None] | None",
    ) -> None:
        """Turn one recording into words, then into an answer."""
        shown = False  # The question is on screen, waiting for its answer.
        try:
            transcript = await self.manager.stt.transcribe(audio)
            text = names.correct(transcript.text, self.manager.settings.voice_names)
            # One answer at a time, so the one before is finished and on screen first.
            if previous is not None and not previous.done():
                await asyncio.wait([previous])
            await self._send(
                websocket, "transcript", {"text": text, "language": transcript.language}
            )
            if text.strip():
                shown = True
                await self._process_request(websocket, text, turn)
                return
        except VoiceError as exc:
            await self._send_error(websocket, str(exc))
        except Exception as exc:
            log.exception("voice.turn_failed")
            await self._send_error(websocket, f"Ray could not answer: {exc}", lost=shown)
        await self._set_state(websocket, self._resting, turn)

    async def _process_request(self, websocket: WebSocket, text: str, turn: int) -> None:
        from ray.db.session import get_sessionmaker

        sessionmaker = get_sessionmaker()
        async with sessionmaker() as session:
            user = await user_service.get_user(session, self.user_id)
            user_name = user.name if user is not None else "Ray User"
            chosen = user.preferences.get("tts_voice") if user is not None else None
            self.voice = chosen if isinstance(chosen, str) else None

            orchestrator = Orchestrator(settings=self.manager.settings)
            request = RayRequest(
                user_id=self.user_id,
                message=text,
                conversation_id=self.conversation_id,
                input_modality=Modality.VOICE,
                output_modality=Modality.VOICE,
                provider=self.provider,
            )

            content_parts: list[str] = []
            speech_text: str = ""
            failure = ""
            aloud = SpokenText()
            speech = self._speech = _Speech(self, websocket, turn)
            try:
                async for event in orchestrator.run(session, request, user_name):
                    if event.event == "token":
                        content_parts.append(event.text)
                        speech.say(aloud.feed(event.text))
                    elif event.event == "done":
                        speech_text = event.speech_text or ""
                        self.conversation_id = event.conversation_id
                    elif event.event == "error":
                        failure = event.message
                    # The same events the typed path streams, so both show the same thing.
                    frame = format_event(event).partition("data: ")[2]
                    await self._send(websocket, "event", {"event": json.loads(frame)})

                if failure:
                    speech.stop()
                    await self._send_error(websocket, failure)
                    await self._set_state(websocket, self._resting, turn)
                    return

                content = "".join(content_parts)
                if not speech_text and content:
                    speech_text = content

                # Kept before speaking, so stopping the voice can never lose the answer.
                await session.commit()

                speech.say(aloud.flush() if content_parts else spoken(speech_text))
                await self._send(
                    websocket,
                    "response_text",
                    {"content": content, "speech_text": speech_text},
                )
                await speech.finish()
                await self._set_state(websocket, self._resting, turn)
            except BaseException:
                speech.stop()
                raise

    async def _set_state(self, websocket: WebSocket, state: str, turn: int) -> None:
        """Report a turn's progress, unless the person has already started the next one."""
        if turn != self.turn:
            return
        self.state = state
        await self._send_state(websocket)

    async def _send_state(self, websocket: WebSocket) -> None:
        await self._send(websocket, "state", {"state": self.state})

    async def _send_error(self, websocket: WebSocket, message: str, lost: bool = False) -> None:
        """``lost`` means the answer on screen will not be finished."""
        await self._send(websocket, "error", {"message": message, "lost": lost})

    async def _send(self, websocket: WebSocket, msg_type: str, payload: dict[str, object]) -> None:
        # The answer and its voice are sent side by side, one message at a time.
        async with self._sending:
            await websocket.send_json({"type": msg_type, **payload})


def get_voice_manager() -> VoiceManager:
    """Process-level voice manager singleton."""
    return _get_voice_manager()
