"""Voice WebSocket endpoint (ADR-0009).

The local voice pipeline is the one place in Ray where audio bytes move. Everything
before activation is either handled by the browser (with browser backends) or by the
local backend; in either case no audio reaches a cloud provider.
"""

import io
import uuid
import wave
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from ray.config import get_settings
from ray.security.auth import get_current_user_id
from ray.voice.base import SpeechRequest
from ray.voice.manager import get_voice_manager

router = APIRouter(tags=["voice"])

# Starlette WebSocket close codes; fastapi.status does not re-export all of them.
WS_CLOSE_POLICY = 1008
WS_CLOSE_SERVER_ERROR = 1011


def _token_from_query(websocket: WebSocket) -> str | None:
    return websocket.query_params.get("token")


def _verify_token(token: str | None) -> bool:
    if token is None:
        return False
    return token == get_settings().api_token


PREVIEW_TEXT = "Good morning. I'm Ray. Your plan is ready whenever you are."
# How a real answer sounds: a few sentences, a question, a time and a date.
LONG_PREVIEW_TEXT = (
    "Okay, here is where things stand. You have three things on today, and the first one "
    "matters most. The design review moved to Thursday, so your afternoon is now free. I'd "
    "use it for the essay outline, because that is due on Friday and you haven't started it "
    "yet. If you'd rather rest, that's fine too. Just tell me, and I'll shift the outline to "
    "tomorrow morning. One more thing: your dentist appointment is at four, so leave by "
    "twenty past three. Do you want a reminder?"
)


class VoiceOption(BaseModel):
    id: str
    label: str
    description: str
    ready: bool
    default: bool
    """Whether Ray speaks with this one until the owner chooses."""


class PreviewRequest(BaseModel):
    voice: str
    passage: Literal["short", "long"] = "short"


@router.get("/voice/voices", response_model=list[VoiceOption])
async def list_voices(_: uuid.UUID = Depends(get_current_user_id)) -> list[VoiceOption]:
    """The voices the owner can pick from in Settings."""
    return [VoiceOption(**voice) for voice in get_voice_manager().voices()]


@router.post("/voice/preview")
async def preview_voice(
    body: PreviewRequest, _: uuid.UUID = Depends(get_current_user_id)
) -> Response:
    """A short or longer passage in the chosen voice, as one WAV file."""
    manager = get_voice_manager()
    ready = {voice["id"]: voice["ready"] for voice in manager.voices()}
    if body.voice not in ready:
        raise HTTPException(404, "There is no such voice.")
    if not ready[body.voice]:
        raise HTTPException(503, "That voice is not set up on this computer.")
    pcm = bytearray()
    rate = 24_000
    text = LONG_PREVIEW_TEXT if body.passage == "long" else PREVIEW_TEXT
    try:
        # Exactly this voice or an error: a stand-in would mislead someone choosing.
        async for chunk in manager.speak_as(body.voice, SpeechRequest(text=text)):
            pcm += chunk.data
            rate = chunk.sample_rate if chunk.data else rate
    except Exception as exc:
        raise HTTPException(503, f"The voice could not speak: {exc}") from exc
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(pcm))
    return Response(content=buffer.getvalue(), media_type="audio/wav")


@router.websocket("/voice/stream")
async def voice_stream(websocket: WebSocket) -> None:
    token = _token_from_query(websocket)
    if not _verify_token(token):
        await websocket.close(code=WS_CLOSE_POLICY)
        return

    manager = get_voice_manager()
    caps = manager.info()
    if not caps.local_ready and manager.settings.stt_backend == "local":
        await websocket.close(
            code=WS_CLOSE_SERVER_ERROR,
            reason=caps.local_detail or "local voice is not ready",
        )
        return

    # One user per local install; resolve to the seeded user.
    from ray.db.session import get_sessionmaker
    from ray.services import user_service

    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        first_user = await user_service.get_first_user(session)

    if first_user is None:
        await websocket.close(
            code=WS_CLOSE_SERVER_ERROR,
            reason="No user has been seeded. Run: uv run python scripts/seed.py",
        )
        return

    session_obj = await manager.session(first_user.id)
    try:
        await session_obj.run(websocket)
    except WebSocketDisconnect:
        pass
