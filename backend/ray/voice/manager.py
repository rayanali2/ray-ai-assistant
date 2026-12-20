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
from collections.abc import AsyncIterator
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
from ray.voice.base import AudioChunk, SpeechRequest, VoiceError
from ray.voice.providers import kokoro
from ray.voice.providers.kokoro import KokoroTextToSpeech
from ray.voice.providers.local import LocalSpeechToText, LocalTextToSpeech, LocalWakeWord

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
        self.wake = self._build_wake()

    def _build_stt(self) -> LocalSpeechToText:
        return LocalSpeechToText(
            model_name=self.settings.stt_model,
            language=self.settings.stt_language,
            names=[
                *(word.capitalize() for word in self.settings.wake_words),
                *(entry.label for entry in CATALOG),
                "Codex",
                "Neon",
                *workspace_service.projects(self.settings),
            ],
        )

    def _build_tts(self) -> LocalTextToSpeech:
        """Piper: the fallback voice, and the one used when Kokoro is not installed."""
        configured = self.settings.tts_voice
        return LocalTextToSpeech(
            voice_path=(
                self.settings.tts_fallback_voice
                if configured.startswith(kokoro.PREFIX)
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
        return voice

    def voices(self) -> list[dict[str, object]]:
        ready = self.kokoro.info().ready
        return [
            {"id": v.id, "label": v.label, "description": v.description, "ready": ready}
            for v in kokoro.VOICES
        ]

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        """Speak with Kokoro when it is installed and chosen, otherwise with Piper."""
        voice = self.pick_voice(request.voice)
        if voice.startswith(kokoro.PREFIX) and self.kokoro.info().ready:
            request = SpeechRequest(
                text=request.text, voice=voice, speed=request.speed, metadata=request.metadata
            )
            async for chunk in self.kokoro.synthesize(request):
                yield chunk
            return
        async for chunk in self.tts.synthesize(request):
            yield chunk

    async def warm(self) -> None:
        """Get the voice ready before the first answer, so it does not wait for model loading."""
        try:
            if self.pick_voice().startswith(kokoro.PREFIX):
                await self.kokoro.warm()
        except Exception as exc:  # warming is only an optimisation
            log.warning("voice.warm_failed", error=str(exc))

    async def session(self, user_id: uuid.UUID) -> "VoiceSession":
        return VoiceSession(self, user_id)


class VoiceSession:
    """One WebSocket connection's state machine.

    States: armed -> listening -> thinking -> speaking -> armed
    The wake word, if enabled, keeps the session armed and monitors incoming audio
    for the activation phrase. Without it the client must send a ``start`` message.
    """

    def __init__(self, manager: VoiceManager, user_id: uuid.UUID) -> None:
        self.manager = manager
        self.user_id = user_id
        self.state = "armed" if manager.settings.wake_word_enabled else "idle"
        self.audio_buffer = bytearray()
        self.current_task: asyncio.Task[None] | None = None
        # Kept across turns so a spoken follow-up has something to follow.
        self.conversation_id: uuid.UUID | None = None
        self.provider: str | None = None
        """Who the person picked to answer, if anyone."""
        self.voice: str | None = None
        """The voice the owner chose in Settings, if any."""
        self._warm_task: asyncio.Task[None] | None = None

    async def run(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._warm_task = asyncio.create_task(self.manager.warm())
        await self._send_state(websocket)

        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break

                if "text" in message:
                    await self._handle_text(websocket, message["text"])
                elif "bytes" in message:
                    await self._handle_bytes(websocket, message["bytes"])
        finally:
            if self.current_task is not None:
                self.current_task.cancel()
                try:
                    await self.current_task
                except asyncio.CancelledError:
                    pass

    async def _handle_text(self, websocket: WebSocket, text: str) -> None:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            await self._send_error(websocket, "expected JSON control message")
            return

        msg_type = data.get("type")

        if msg_type == "start":
            self.audio_buffer.clear()
            if data.get("conversation_id"):
                with contextlib.suppress(ValueError):
                    self.conversation_id = uuid.UUID(str(data["conversation_id"]))
            self.provider = str(data["provider"])[:40] if data.get("provider") else None
            self.state = "listening"
            await self._send_state(websocket)
        elif msg_type == "stop":
            await self._transcribe_and_respond(websocket)
        elif msg_type == "barge":
            if self.current_task is not None:
                self.current_task.cancel()
                self.current_task = None
            self.audio_buffer.clear()
            self.state = "listening"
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
                    self.audio_buffer.clear()
                    self.state = "listening"
                    await self._send_state(websocket)
            return

        if self.state == "listening":
            self.audio_buffer.extend(audio)
            await self._send(websocket, "partial", {"bytes": len(self.audio_buffer)})

    async def _transcribe_and_respond(self, websocket: WebSocket) -> None:
        self.state = "thinking"
        await self._send_state(websocket)

        try:
            transcript = await self.manager.stt.transcribe(bytes(self.audio_buffer))
        except VoiceError as exc:
            await self._send_error(websocket, str(exc))
            self.state = "armed" if self.manager.settings.wake_word_enabled else "idle"
            await self._send_state(websocket)
            return
        await self._send(
            websocket,
            "transcript",
            {"text": transcript.text, "language": transcript.language},
        )

        if not transcript.text.strip():
            self.state = "armed" if self.manager.settings.wake_word_enabled else "idle"
            await self._send_state(websocket)
            return

        self.current_task = asyncio.create_task(self._process_request(websocket, transcript.text))

    async def _process_request(self, websocket: WebSocket, text: str) -> None:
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
            async for event in orchestrator.run(session, request, user_name):
                if event.event == "token":
                    content_parts.append(event.text)
                elif event.event == "done":
                    speech_text = event.speech_text or ""
                    self.conversation_id = event.conversation_id
                elif event.event == "error":
                    failure = event.message
                # The same events the typed path streams, so both show the same thing.
                frame = format_event(event).partition("data: ")[2]
                await self._send(websocket, "event", {"event": json.loads(frame)})

            if failure:
                await self._send_error(websocket, failure)
                self.state = "armed" if self.manager.settings.wake_word_enabled else "idle"
                await self._send_state(websocket)
                return

            content = "".join(content_parts)
            if not speech_text and content:
                speech_text = content

            await session.commit()

            await self._send(
                websocket,
                "response_text",
                {"content": content, "speech_text": speech_text},
            )

            self.state = "speaking"
            await self._send_state(websocket)

            await self._stream_tts(websocket, speech_text)

            self.state = "armed" if self.manager.settings.wake_word_enabled else "idle"
            await self._send_state(websocket)

    async def _stream_tts(self, websocket: WebSocket, text: str) -> None:
        request = SpeechRequest(text=text, voice=self.voice or "default")
        try:
            async for chunk in self.manager.synthesize(request):
                if chunk.data:
                    await self._send(
                        websocket,
                        "audio",
                        {
                            "data": base64.b64encode(chunk.data).decode("ascii"),
                            "sample_rate": chunk.sample_rate,
                            "is_final": chunk.is_final,
                        },
                    )
                elif chunk.is_final:
                    await self._send(websocket, "audio", {"is_final": True})
        except Exception as exc:
            log.warning("voice.tts_failed", error=str(exc))
            await self._send(websocket, "audio", {"is_final": True, "error": str(exc)})

    async def _send_state(self, websocket: WebSocket) -> None:
        await self._send(websocket, "state", {"state": self.state})

    async def _send_error(self, websocket: WebSocket, message: str) -> None:
        await self._send(websocket, "error", {"message": message})

    async def _send(self, websocket: WebSocket, msg_type: str, payload: dict[str, object]) -> None:
        await websocket.send_json({"type": msg_type, **payload})


def get_voice_manager() -> VoiceManager:
    """Process-level voice manager singleton."""
    return _get_voice_manager()
