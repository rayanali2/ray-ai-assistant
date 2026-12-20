"""Voice WebSocket endpoint (ADR-0009).

The local voice pipeline is the one place in Ray where audio bytes move. Everything
before activation is either handled by the browser (with browser backends) or by the
local backend; in either case no audio reaches a cloud provider.
"""

import io
import uuid
import wave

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


class VoiceOption(BaseModel):
    id: str
    label: str
    description: str
    ready: bool


class PreviewRequest(BaseModel):
    voice: str


@router.get("/voice/voices", response_model=list[VoiceOption])
async def list_voices(_: uuid.UUID = Depends(get_current_user_id)) -> list[VoiceOption]:
    """The voices the owner can pick from in Settings."""
    return [VoiceOption(**voice) for voice in get_voice_manager().voices()]


@router.post("/voice/preview")
async def preview_voice(
    body: PreviewRequest, _: uuid.UUID = Depends(get_current_user_id)
) -> Response:
    """A few seconds of the chosen voice as one WAV file."""
    manager = get_voice_manager()
    if body.voice not in {voice["id"] for voice in manager.voices()}:
        raise HTTPException(404, "There is no such voice.")
    if not manager.info().local_ready and not manager.kokoro.info().ready:
        raise HTTPException(503, "Local speech is not set up on this computer.")
    pcm = bytearray()
    rate = 24_000
    try:
        async for chunk in manager.synthesize(SpeechRequest(text=PREVIEW_TEXT, voice=body.voice)):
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
