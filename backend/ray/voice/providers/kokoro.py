"""Kokoro local text-to-speech (Apache-2.0 model, runs on the CPU through onnxruntime).

Much more natural than Piper's small voices. The answer is cut into sentences and each
one is sent as soon as it is rendered, so speech starts after the first sentence
instead of after the whole answer.

Needs ``kokoro-onnx`` (``uv sync --group voice``) and two files in ``voice_models_dir``:
``kokoro-v1.0.onnx`` and ``voices-v1.0.bin``. Without them the provider says it is not
ready and Ray falls back to Piper.
"""

import asyncio
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ray.voice.base import AudioChunk, SpeechRequest, VoiceError, VoiceProviderInfo

KokoroEngine: Any = None
try:
    from kokoro_onnx import Kokoro as _Kokoro

    KokoroEngine = _Kokoro
except Exception:  # pragma: no cover - optional install
    pass

np: Any = None
try:
    import numpy as _np

    np = _np
except Exception:  # pragma: no cover
    pass

PREFIX = "kokoro:"
SAMPLE_RATE = 24_000


@dataclass(frozen=True)
class VoiceChoice:
    id: str
    label: str
    description: str
    language: str


# A short list on purpose: the ones that sound calm and clear, not all fifty.
VOICES: tuple[VoiceChoice, ...] = (
    VoiceChoice("kokoro:bf_emma", "Emma", "British, calm and crisp", "en-gb"),
    VoiceChoice("kokoro:bf_isabella", "Isabella", "British, warm and measured", "en-gb"),
    VoiceChoice("kokoro:af_heart", "Heart", "American, natural and warm", "en-us"),
    VoiceChoice("kokoro:bm_george", "George", "British, composed and clear", "en-gb"),
    VoiceChoice("kokoro:am_michael", "Michael", "American, even and friendly", "en-us"),
)
DEFAULT_VOICE = VOICES[0].id

_BY_ID = {voice.id: voice for voice in VOICES}
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"')\]]*\s+|\n+")
_MARKUP = re.compile(r"[*_`#>~|]+")
_MIN_CHARS = 24
_MAX_CHARS = 280
# The first piece is kept short so speech starts quickly; later ones can be longer.
_FIRST_MIN_CHARS = 8
_FIRST_MAX_CHARS = 90


def voice_choice(voice_id: str) -> VoiceChoice | None:
    return _BY_ID.get(voice_id)


def split_sentences(text: str) -> list[str]:
    """Cut text into pieces to speak one after the other.

    Tiny pieces ("Sure.") are joined to the next one so the voice does not stutter,
    and a very long run with no full stop is cut at a comma.
    """
    cleaned = _MARKUP.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return []
    pieces: list[str] = []
    for raw in _SENTENCE_END.split(cleaned):
        raw = raw.strip()
        while len(raw) > _MAX_CHARS:
            cut = max(raw.rfind(", ", 0, _MAX_CHARS), raw.rfind("; ", 0, _MAX_CHARS))
            if cut < _MIN_CHARS:
                cut = raw.rfind(" ", 0, _MAX_CHARS)
            if cut < _MIN_CHARS:
                cut = _MAX_CHARS
            pieces.append(raw[: cut + 1].strip())
            raw = raw[cut + 1 :].strip()
        if raw:
            pieces.append(raw)
    if pieces and len(pieces[0]) > _FIRST_MAX_CHARS:
        head = pieces[0]
        cut = max(head.rfind(", ", 0, _FIRST_MAX_CHARS), head.rfind("; ", 0, _FIRST_MAX_CHARS))
        if cut >= _MIN_CHARS:
            pieces[0:1] = [head[: cut + 1].strip(), head[cut + 1 :].strip()]
    merged: list[str] = []
    carry = ""
    for piece in pieces:
        piece = f"{carry} {piece}".strip() if carry else piece
        floor = _FIRST_MIN_CHARS if not merged else _MIN_CHARS
        if len(piece) < floor:
            carry = piece
            continue
        carry = ""
        merged.append(piece)
    if carry:
        if merged and len(merged[-1]) + len(carry) < _MAX_CHARS:
            merged[-1] = f"{merged[-1]} {carry}"
        else:
            merged.append(carry)
    return merged


class KokoroTextToSpeech:
    """Kokoro-82M speech, sentence by sentence."""

    name = "kokoro"

    def __init__(self, models_dir: str = "", model_file: str = "kokoro-v1.0.onnx") -> None:
        self.models_dir = models_dir
        self.model_file = model_file
        self.voices_file = "voices-v1.0.bin"
        self._engine: Any = None
        self._lock = asyncio.Lock()

    @property
    def model_path(self) -> Path:
        return Path(os.path.expanduser(self.models_dir)) / self.model_file

    @property
    def voices_path(self) -> Path:
        return Path(os.path.expanduser(self.models_dir)) / self.voices_file

    def _problem(self) -> str:
        if KokoroEngine is None or np is None:
            return "kokoro-onnx is not installed"
        if not self.model_path.exists():
            return f"Kokoro model not found: {self.model_path}"
        if not self.voices_path.exists():
            return f"Kokoro voices file not found: {self.voices_path}"
        return ""

    def info(self) -> VoiceProviderInfo:
        problem = self._problem()
        if problem:
            return VoiceProviderInfo("kokoro_tts", False, problem)
        return VoiceProviderInfo("kokoro_tts", True, f"model={self.model_file}")

    def _load(self) -> Any:
        problem = self._problem()
        if problem:
            raise VoiceError(problem)
        if self._engine is None:
            self._engine = KokoroEngine(str(self.model_path), str(self.voices_path))
        return self._engine

    async def warm(self) -> None:
        """Load the model and render one word, so the first real sentence is quick."""
        if self._problem():
            return
        await self._render("Ready.", DEFAULT_VOICE, 1.0)

    async def _render(self, text: str, voice_id: str, speed: float) -> tuple[bytes, int]:
        choice = voice_choice(voice_id) or VOICES[0]
        name = choice.id.removeprefix(PREFIX)

        def work() -> tuple[bytes, int]:
            engine = self._load()
            samples, rate = engine.create(text, voice=name, speed=speed, lang=choice.language)
            pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
            return pcm.tobytes(), int(rate)

        # One render at a time: onnxruntime already uses every core.
        async with self._lock:
            return await asyncio.to_thread(work)

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        voice_id = request.voice if request.voice in _BY_ID else DEFAULT_VOICE
        speed = min(max(request.speed, 0.6), 1.6)
        for sentence in split_sentences(request.text):
            data, rate = await self._render(sentence, voice_id, speed)
            yield AudioChunk(data=data, sample_rate=rate, is_final=False)
        yield AudioChunk(data=b"", sample_rate=SAMPLE_RATE, is_final=True)

    async def available_voices(self) -> list[str]:
        return [voice.id for voice in VOICES] if not self._problem() else []
