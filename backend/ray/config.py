"""Application configuration.

Every setting comes from the environment (ADR-0012). Nothing is hardcoded and no
secret ever lives in source.
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BeforeValidator, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _parse_list(value: Any) -> Any:
    """Support JSON arrays or comma-separated strings for list settings."""
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("["):
            return json.loads(value)
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


def claude_profile_folders(profiles: list[str]) -> dict[str, Path]:
    """Provider name to configuration folder, for each extra Claude account."""
    folders: dict[str, Path] = {}
    for profile in profiles:
        name, _, folder = profile.partition("=")
        key = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
        if not key or not folder.strip() or len(key) > 24:
            raise ValueError("Write each Claude profile as name=folder")
        path = Path(folder.strip()).expanduser()
        if path == Path("~/.claude").expanduser():
            raise ValueError("A Claude profile needs a folder of its own, not ~/.claude")
        folders[f"claude_{key}_cli"] = path
    return folders


def machine_timezone(link: Path = Path("/etc/localtime")) -> str:
    """The name this computer uses, e.g. America/Toronto. UTC if it does not say."""
    name = str(link.resolve()).partition("zoneinfo/")[2]
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return "UTC"
    return name


ProviderName = Literal[
    "gemini",
    "ollama",
    "mock",
    "claude_cli",
    "codex_cli",
    "grok_cli",
    "devin_cli",
    "antigravity_cli",
]
PROVIDER_NAMES: tuple[str, ...] = get_args(ProviderName)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAY_",
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = 8000

    # Single-user bearer token (ADR-0006).
    api_token: str = "change-me"

    database_url: str = "postgresql+asyncpg://ray:ray@localhost:5433/ray"

    user_name: str = "Ray User"
    user_email: str | None = None
    # This computer's own, unless set. It decides which day a request or event falls on.
    user_timezone: str = Field(default_factory=machine_timezone)
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".local/share/ray")
    google_client_id: str = ""
    google_client_secret: str = Field(default="", repr=False)
    notion_token: str = Field(default="", repr=False)

    # LLM provider selection (ADR-0001, ADR-0015, ADR-0023).
    # "auto" lets Ray converse through any connected provider, starting with
    # llm_provider and skipping one that has just failed or is out of allowance.
    # "fixed" uses exactly llm_provider and then llm_fallback_provider.
    # The mock provider answers only when it is llm_provider: a canned reply is never
    # substituted for a model that failed.
    orchestration: Literal["auto", "fixed"] = "auto"
    llm_provider: ProviderName = "gemini"
    llm_router_provider: ProviderName | None = None
    llm_fallback_provider: str | None = "ollama"

    @field_validator("llm_fallback_provider")
    @classmethod
    def validate_fallbacks(cls, value: str | None) -> str | None:
        if value is not None:
            names = [name.strip() for name in value.split(",") if name.strip()]
            if any(name not in PROVIDER_NAMES for name in names):
                raise ValueError("Unknown LLM fallback provider")
            return ",".join(names)
        return None

    claude_cli_binary: str = "claude"
    codex_cli_binary: str = "codex"
    grok_cli_binary: str = "grok"
    devin_cli_binary: str = "devin"
    antigravity_cli_binary: str = "agy"
    # Empty means the CLI's own default model, used for delegated work.
    claude_cli_model: str = ""
    codex_cli_model: str = ""
    grok_cli_model: str = ""
    # Devin's free model. A paid model is only used if you name one.
    devin_cli_model: str = "swe-2-1-low"
    # Gemini Neon. `agy models` lists the others, and an unknown one is refused.
    antigravity_cli_model: str = "gemini-4-neon"
    # Conversation uses a small model so a "good morning" does not spend the
    # allowance that real work needs. Set it empty to use the default model.
    claude_cli_quick_model: str = "haiku"
    # More Claude accounts, as name=config folder, e.g. waterloo=~/.claude-waterloo.
    # Each has its own sign-in: CLAUDE_CONFIG_DIR=<folder> claude auth login
    claude_profiles: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        default_factory=list
    )
    cli_timeout_seconds: float = Field(default=120.0, gt=0)
    # A provider working through a delegated task takes minutes, not seconds.
    delegation_timeout_seconds: float = Field(default=600.0, gt=0)

    # The FirstMate to hand engineering work to: its folder, and its FM_HOME if that is
    # somewhere else. Empty turns the hand-off off.
    firstmate_dir: str = ""
    firstmate_home: str = ""

    # Where a message to Instinct is addressed, a phone number. Kept here, not in code.
    # Empty opens the message without a recipient.
    instinct_contact: str = ""

    # One attempt at a piece of work in a project.
    job_timeout_seconds: float = Field(default=2_400.0, gt=0)

    # Folders whose git repositories Ray may hand to a coding provider. Empty turns
    # project delegation off. Reading needs nothing more; changing files always asks.
    project_roots: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        default_factory=list
    )

    # Project folders that use the Founder Agent Mesh, besides those under project_roots.
    mesh_projects: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        default_factory=list
    )

    # SleepyToken, which carries out approved work unattended. Empty means the one that
    # scripts/build-sleepytoken installed. The checksum, if set, must match it.
    sleepytoken_binary: str = ""
    sleepytoken_sha256: str = ""
    night_check_seconds: float = Field(default=600.0, gt=0)

    # The second brain: an Obsidian vault read from disk. Only excerpts that match
    # the question are ever sent to a provider.
    obsidian_vault: str = ""
    obsidian_exclude: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        # Drafts, templates, and the instruction files written for coding agents.
        default_factory=lambda: [
            "00-System",
            "06-Inbox",
            "07-Templates",
            "Templates",
            "Tools",
            "AGENTS.md",
            "CLAUDE.md",
            "GEMINI.md",
        ]
    )
    # Characters of notes a single turn may carry (about 400 tokens). 0 turns it off.
    obsidian_context_chars: int = Field(default=1_600, ge=0)

    # Provider credentials and models. The key is a secret: it is read from the
    # environment, never logged, and never written to the database.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.6-flash"
    gemini_fallback_models: str = "gemini-flash-lite-latest"
    # Bounds on a single Gemini request. The registry fallback chain handles
    # retries across providers; long SDK retries against an overloaded endpoint
    # are what cause 60-90 second chat hangs.
    gemini_timeout_ms: int = 15_000
    gemini_retry_attempts: int = 1
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"
    # Slows the mock stream so streaming is visible during development.
    mock_stream_delay_seconds: float = 0.0

    # Conversation shaping.
    llm_temperature: float = 0.7
    history_window: int = 20

    # Local embeddings (ADR-0003). The dimension must match the vector column, so
    # changing it means a migration, not just a restart.
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384
    # "hashing" needs no torch install and no download (ADR-0016). The
    # sentence-transformer backend falls back to it rather than failing.
    embedding_backend: Literal["sentence-transformers", "hashing"] = "sentence-transformers"

    # Agent tool execution (ADR-0010, ADR-0014).
    tool_timeout_seconds: float = 30.0

    # Memory (ADR-0013).
    memory_enabled: bool = True
    # Extraction costs one cheap model call per exchange, off the response path.
    memory_extraction_enabled: bool = True
    memory_top_k: int = 5
    # A weak match is worse than no match: it spends context and invites the model
    # to use an irrelevant fact.
    memory_min_score: float = 0.35
    # Roughly 25% of a small context window, in characters (ADR-0013).
    memory_context_chars: int = 2_000

    # Voice (ADR-0009). Browser backends work with zero setup; local backends
    # (faster-whisper, Piper) land in Phase 6.
    stt_backend: Literal["browser", "local"] = "browser"
    tts_backend: Literal["browser", "local"] = "browser"
    wake_word_enabled: bool = False
    # faster-whisper model size ("tiny", "base", "small" ...) or path to a converted model.
    stt_model: str = "tiny"
    # Empty means guess from the sound, which a short question easily gets wrong.
    stt_language: str | None = "en"
    # Names of your own that the recogniser should know, such as projects (CSV).
    voice_names: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        default_factory=list
    )
    # Directory where downloaded Piper/openWakeWord models live. TTS resolves a
    # relative tts_voice against this directory.
    voice_models_dir: str = "~/.local/share/ray/voices"
    # Which voice speaks. "pocket:<name>" is a Pocket TTS voice (see
    # ray.voice.providers.pocket) and "kokoro:<name>" a Kokoro one; anything else is the
    # path to a Piper .onnx model, and a bare filename is resolved inside voice_models_dir.
    # The owner's choice in Settings wins over this. Without the Pocket TTS files Ray
    # speaks with Kokoro.
    tts_voice: str = "pocket:fantine"
    # Spoken instead when neither Pocket TTS nor Kokoro is installed.
    tts_fallback_voice: str = "en_US-lessac-medium.onnx"
    kokoro_model: str = "kokoro-v1.0.onnx"
    tts_length_scale: float = 1.0
    # Path to an openWakeWord .tflite model. Empty disables server-side wake word.
    wake_word_model: str = ""
    wake_words: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        default_factory=lambda: ["ray", "jarvis"]
    )

    cors_origins: Annotated[list[str], NoDecode, BeforeValidator(_parse_list)] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    @property
    def is_development(self) -> bool:
        return self.env == "development"


@lru_cache
def get_settings() -> Settings:
    """Cached so configuration is read once per process."""
    return Settings()
