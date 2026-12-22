"""Pocket TTS (Kyutai) local speech, streamed as it is made.

Code is MIT, the model is CC BY 4.0, and each voice below has its own licence (see
``ray/voice/VOICE_LICENSES.md``). Only the weights without voice cloning are used: they
need no sign-in, and they cannot imitate anybody.

Needs ``pocket-tts`` (``uv sync --group voice``) and these files under
``voice_models_dir/pocket``: ``model.safetensors``, ``tokenizer.json`` and
``embeddings/<voice>.safetensors``. Nothing is downloaded while Ray runs. Without the
package or the files the provider says it is not ready and Ray speaks with Kokoro.
"""

import asyncio
import contextlib
import importlib.util
import json
import os
import re
import tempfile
import threading
from collections.abc import AsyncGenerator, AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ray.voice.base import AudioChunk, SpeechRequest, VoiceError, VoiceProviderInfo

np: Any = None
try:
    import numpy as _np

    np = _np
except Exception:  # pragma: no cover
    pass

PREFIX = "pocket:"
SAMPLE_RATE = 24_000


@dataclass(frozen=True)
class VoiceChoice:
    id: str
    label: str
    description: str
    gain: float = 1.0
    """Brings a quietly recorded voice up to the loudness of the others."""


VOICES: tuple[VoiceChoice, ...] = (
    VoiceChoice("pocket:fantine", "Fantine", "Higher voice, lively pace"),
    VoiceChoice("pocket:mary", "Mary", "Mid-range voice, even and clear"),
    VoiceChoice("pocket:charles", "Charles", "Deep voice, relaxed pace"),
    VoiceChoice("pocket:michael", "Michael", "Low voice, relaxed pace"),
    VoiceChoice("pocket:peter_yearsley", "Peter", "Low voice, storyteller pauses", gain=2.0),
)
DEFAULT_VOICE = VOICES[0].id

_BY_ID = {voice.id: voice for voice in VOICES}

# The model speaks in frames of 80 ms. Anything this quiet before the first word is
# dead air that would only delay the answer.
_SILENT = 0.008
# How much sound to gather before handing it on: little at first so speech starts at
# once, more afterwards so there are fewer messages.
_FIRST_SAMPLES = SAMPLE_RATE * 16 // 100
_LATER_SAMPLES = SAMPLE_RATE * 48 // 100


def voice_choice(voice_id: str) -> VoiceChoice | None:
    return _BY_ID.get(voice_id)


class PocketTextToSpeech:
    """One model per process. It is not thread-safe, so one thread does all its work."""

    name = "pocket"

    def __init__(self, models_dir: str = "") -> None:
        self.models_dir = models_dir
        self._model: Any = None
        self._states: dict[str, Any] = {}
        self._broken = ""
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pocket-tts")

    @property
    def folder(self) -> Path:
        return Path(os.path.expanduser(self.models_dir)) / "pocket"

    def _voice_path(self, voice_id: str) -> Path:
        return self.folder / "embeddings" / f"{voice_id.removeprefix(PREFIX)}.safetensors"

    def has_voice(self, voice_id: str) -> bool:
        return voice_id in _BY_ID and self._voice_path(voice_id).exists()

    def _problem(self) -> str:
        if self._broken:
            return self._broken
        if np is None or importlib.util.find_spec("pocket_tts") is None:
            return "pocket-tts is not installed"
        for name in ("model.safetensors", "tokenizer.json"):
            if not (self.folder / name).exists():
                return f"Pocket TTS file not found: {self.folder / name}"
        if not any(self.has_voice(voice.id) for voice in VOICES):
            return f"Pocket TTS has no voices in {self.folder / 'embeddings'}"
        return ""

    def info(self) -> VoiceProviderInfo:
        problem = self._problem()
        if problem:
            return VoiceProviderInfo("pocket_tts", False, problem)
        return VoiceProviderInfo("pocket_tts", True, "model=pocket-tts english")

    # Everything below this line until ``warm`` runs on the model's own thread.

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        problem = self._problem()
        if problem:
            raise VoiceError(problem)
        try:
            import torch

            # pocket_tts sets torch to one thread for the whole process when it is
            # imported, which would slow everything else of Ray's that uses torch.
            threads = torch.get_num_threads()
            try:
                import pocket_tts
            finally:
                torch.set_num_threads(threads)
            self._model = self._from_local_files(pocket_tts)
        except Exception as exc:
            # A model that will not load will not load next time either.
            self._broken = f"Pocket TTS could not be loaded: {exc}"
            raise VoiceError(self._broken) from exc
        return self._model

    def _from_local_files(self, package: Any) -> Any:
        """The packaged English settings, pointed at the files on this computer."""
        source = Path(package.__file__).parent / "config" / "english.yaml"
        text = source.read_text()
        for key, name in (
            ("weights_path", "model.safetensors"),
            ("tokenizer_path", "tokenizer.json"),
        ):
            text = _point_at(text, key, self.folder / name)
        text = re.sub(r"^weights_path_without_voice_cloning: .*\n", "", text, flags=re.MULTILINE)
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "english.yaml"
            config.write_text(text)
            return package.TTSModel.load_model(config=config)

    def _state(self, voice_id: str) -> Any:
        model = self._load_model()
        if voice_id not in self._states:
            self._states[voice_id] = model.get_state_for_audio_prompt(self._voice_path(voice_id))
        return self._states[voice_id]

    async def warm(self, voice_id: str = DEFAULT_VOICE) -> None:
        """Load the model and the voice, so the first real sentence is quick."""
        if self._problem():
            return
        chosen = voice_id if self.has_voice(voice_id) else DEFAULT_VOICE
        await asyncio.get_running_loop().run_in_executor(self._executor, self._state, chosen)

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[AudioChunk]:
        voice = _BY_ID.get(request.voice, VOICES[0])
        if not self.has_voice(voice.id):
            raise VoiceError(f"The voice {voice.label} is not installed.")
        text = request.text.strip()
        if text:
            # Closed with the caller, so an abandoned sentence stops the model at once.
            async with contextlib.aclosing(self._stream(voice, text)) as sound:
                async for data in sound:
                    yield AudioChunk(data=data, sample_rate=SAMPLE_RATE, is_final=False)
        yield AudioChunk(data=b"", sample_rate=SAMPLE_RATE, is_final=True)

    async def _stream(self, voice: VoiceChoice, text: str) -> AsyncGenerator[bytes, None]:
        loop = asyncio.get_running_loop()
        made: asyncio.Queue[Any] = asyncio.Queue()
        stop = threading.Event()

        def put(item: Any) -> None:
            with contextlib.suppress(RuntimeError):  # the server is shutting down
                loop.call_soon_threadsafe(made.put_nowait, item)

        def work() -> None:
            try:
                if stop.is_set():
                    return
                state = self._state(voice.id)
                for frame in self._model.generate_audio_stream(state, text, stop=stop):
                    put(frame.numpy().copy())
            except Exception as exc:
                put(exc)
            finally:
                put(None)

        self._executor.submit(work)
        held: list[Any] = []
        quiet: Any = None
        started = False
        wanted = _FIRST_SAMPLES
        try:
            while (item := await made.get()) is not None:
                if isinstance(item, Exception):
                    raise VoiceError(f"Pocket TTS failed: {item}") from item
                if not started:
                    if float(np.abs(item).max()) < _SILENT:
                        quiet = item
                        continue
                    started = True
                    held = [quiet] if quiet is not None else []
                held.append(item)
                if sum(len(frame) for frame in held) >= wanted:
                    yield _pcm(held, voice.gain)
                    held, wanted = [], _LATER_SAMPLES
            if held:
                yield _pcm(held, voice.gain)
        finally:
            stop.set()

    async def available_voices(self) -> list[str]:
        if self._problem():
            return []
        return [voice.id for voice in VOICES if self.has_voice(voice.id)]


def _point_at(settings: str, key: str, path: Path) -> str:
    """Set one path in the settings text. A JSON string is a valid YAML string."""
    line = re.compile(rf"^(\s*){key}: .*$", re.MULTILINE)
    return line.sub(lambda found: f"{found[1]}{key}: {json.dumps(str(path))}", settings)


def _pcm(frames: list[Any], gain: float) -> bytes:
    samples = np.concatenate(frames) * gain
    return bytes((np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes())
