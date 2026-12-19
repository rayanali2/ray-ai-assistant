"""Google AI Studio adapter — Ray's default (ADR-0001).

The key is read from the environment and never logged. Absence of a key is not an
error here: the provider reports itself unconfigured and the registry picks the
fallback.
"""

import asyncio
import math
import time
from collections.abc import AsyncIterator

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from ray.llm.base import (
    Chunk,
    Completion,
    CompletionRequest,
    LLMError,
    LLMProvider,
    ProviderInfo,
    ProviderRequestError,
    ProviderUnavailableError,
    RateLimitedError,
    ToolCall,
    Usage,
)
from ray.llm.quota import quota_delay

# The alias, not a pinned version: pinned free-tier models get their quota
# retired, and an alias keeps working when that happens.
DEFAULT_MODEL = "gemini-flash-latest"

# Gemini calls the assistant "model"; every other provider we support does not.
_ROLE_MAP = {"user": "user", "assistant": "model"}


def _to_contents(request: CompletionRequest) -> list[types.Content]:
    return [
        types.Content(
            role=_ROLE_MAP.get(message.role, "user"),
            parts=[types.Part.from_text(text=message.content)],
        )
        for message in request.messages
        if message.role != "system"
    ]


def _to_tools(request: CompletionRequest) -> list[types.Tool] | None:
    if not request.tools:
        return None
    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name=tool.name,
                    description=tool.description,
                    # Gemini validates the schema, so a tool with no arguments still
                    # needs a well-formed empty object.
                    parameters=types.Schema(**tool.parameters),
                )
                for tool in request.tools
            ]
        )
    ]


def _to_config(request: CompletionRequest) -> types.GenerateContentConfig:
    return types.GenerateContentConfig(
        system_instruction=request.system or None,
        temperature=request.temperature,
        max_output_tokens=request.max_output_tokens,
        tools=_to_tools(request),
    )


def _text_of(response: types.GenerateContentResponse) -> str:
    """``response.text`` warns and can return None when the model answered with a
    function call instead of prose, which is the normal case for a routing call."""
    parts = response.candidates[0] if response.candidates else None
    if parts is None or parts.content is None:
        return ""
    return "".join(part.text for part in parts.content.parts or [] if part.text)


def _usage_of(usage: types.GenerateContentResponseUsageMetadata | None, model: str) -> Usage | None:
    if usage is None:
        return None
    return Usage(
        input_tokens=usage.prompt_token_count or 0,
        cached_tokens=usage.cached_content_token_count or 0,
        output_tokens=(usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
        model=model,
    )


def _translate(exc: genai_errors.APIError) -> LLMError:
    """Map vendor errors onto Ray's retryable/not-retryable distinction."""
    status = exc.code or 0
    if status == 429:
        return RateLimitedError(str(exc), provider="gemini")
    # 404 means the configured model does not exist for this key. That is a
    # configuration problem, and the useful response is the same as for an outage:
    # answer from the fallback instead of failing the turn.
    message = exc.message or str(exc)
    if status in (404, 503) or status >= 500 or status == 0:
        return ProviderUnavailableError(message, provider="gemini")
    return ProviderRequestError(message, provider="gemini")


# The SDK reports an HTTP error as its own type but lets a timeout or a dropped
# connection through as whatever its transport raised.
_TRANSPORT_ERRORS = (httpx.HTTPError, TimeoutError, OSError)


def _unreachable(exc: Exception) -> ProviderUnavailableError:
    timed_out = isinstance(exc, TimeoutError | httpx.TimeoutException)
    reason = "did not answer in time" if timed_out else "could not be reached"
    return ProviderUnavailableError(reason, provider="gemini")


OVERLOAD_SECONDS = (300.0, 900.0, 3600.0)
"""How long an overloaded model is left alone, for each time in a row it fails."""
PATIENCE_SECONDS = 5.0
"""How long someone in conversation waits for one model while another is free."""
_OVERLOADED = "overloaded"

# Default request deadline. 15 seconds is enough for a healthy Gemini response
# while preventing a hung/overloaded model from blocking the fallback chain.
DEFAULT_TIMEOUT_MS = 15_000


async def _chain(
    first: types.GenerateContentResponse | None,
    rest: AsyncIterator[types.GenerateContentResponse],
) -> AsyncIterator[types.GenerateContentResponse]:
    if first is not None:
        yield first
        async for event in rest:
            yield event


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_MODEL,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        retry_attempts: int = 1,
        fallback_models: str = "gemini-flash-lite-latest",
    ) -> None:
        self._model = model
        self._models = tuple(
            dict.fromkeys([model, *(m.strip() for m in fallback_models.split(",") if m.strip())])
        )
        self._cooldowns: dict[str, tuple[float, str]] = {}
        self._overloads: dict[str, int] = {}
        # Disable SDK-level retries on 5xx/timeout: the registry already handles
        # fallback across providers. Retrying the same overloaded endpoint is what
        # produces the 60-90 second hangs for a simple greeting.
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=retry_attempts),
                # The SDK sets X-Server-Timeout from the timeout above; raise the
                # server-side ceiling so streaming responses are not truncated at 15s.
                headers={"X-Server-Timeout": "120"},
            ),
        )

    def _rest(self, model: str, error: LLMError) -> LLMError:
        """Leave an overloaded model alone for a while. Google's free tier often has
        one model down and another answering at once."""
        if len(self._models) > 1:
            times = self._overloads.get(model, 0)
            self._overloads[model] = times + 1
            rest = OVERLOAD_SECONDS[min(times, len(OVERLOAD_SECONDS) - 1)]
            self._cooldowns[model] = (time.monotonic() + rest, _OVERLOADED)
        return error

    def _quota_error(self, model: str, exc: genai_errors.APIError) -> LLMError:
        if exc.code == 429:
            delay, scope = quota_delay(exc.details)
            self._cooldowns[model] = (time.monotonic() + delay, scope)
            return RateLimitedError(self._quota_detail(model), provider=self.name)
        error = _translate(exc)
        return self._rest(model, error) if error.is_retryable else error

    def _quota_detail(self, model: str) -> str:
        until, scope = self._cooldowns[model]
        if scope == _OVERLOADED:
            return f"Gemini is overloaded ({model})"
        seconds = max(0, until - time.monotonic())
        remaining = f"{math.ceil(seconds / 3600)}h" if seconds >= 3600 else f"{math.ceil(seconds)}s"
        return f"Gemini {scope} quota used up ({model}) — resets in {remaining}"

    def _available_models(self) -> list[str]:
        now = time.monotonic()
        self._cooldowns = {m: state for m, state in self._cooldowns.items() if state[0] > now}
        return [model for model in self._models if model not in self._cooldowns]

    def cooldown_detail(self) -> str:
        return self.info().detail if not self._available_models() else ""

    async def complete(self, request: CompletionRequest) -> Completion:
        last: LLMError = RateLimitedError(self.cooldown_detail(), provider=self.name)
        for model in self._available_models():
            try:
                return await self._complete_model(request, model)
            except genai_errors.APIError as exc:
                last = self._quota_error(model, exc)
                if not last.is_retryable:
                    raise last from exc
            except _TRANSPORT_ERRORS as exc:
                last = self._rest(model, _unreachable(exc))
        raise last

    async def _complete_model(self, request: CompletionRequest, model: str) -> Completion:
        # Use the streaming endpoint even for "non-streaming" tool-calling.
        # generate_content (non-stream) waits for the full response and, under
        # load, hangs for 30-90s before returning a 503. generate_content_stream
        # returns the first token/error quickly and lets us collect tool calls
        # and prose as they arrive, so the fallback chain activates in seconds.
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        usage = None
        stream = await self._client.aio.models.generate_content_stream(
            model=model,
            contents=_to_contents(request),
            config=_to_config(request),
        )
        async for event in stream:
            if event.usage_metadata:
                usage = event.usage_metadata
            text_parts.append(_text_of(event))
            if event.function_calls:
                tool_calls.extend(
                    ToolCall(name=call.name or "", arguments=dict(call.args or {}))
                    for call in event.function_calls
                )

        return Completion(
            text="".join(text_parts),
            tool_calls=tuple(tool_calls),
            provider=self.name,
            model=model,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
            cached_tokens=usage.cached_content_token_count if usage else None,
        )

    async def _open(
        self, request: CompletionRequest, model: str, patience: float | None
    ) -> tuple[types.GenerateContentResponse | None, AsyncIterator[types.GenerateContentResponse]]:
        """Start a reply and wait for its first piece, which is what an overloaded
        model never sends."""
        async with asyncio.timeout(patience):
            stream = await self._client.aio.models.generate_content_stream(
                model=model, contents=_to_contents(request), config=_to_config(request)
            )
            events = aiter(stream)
            return await anext(events, None), events

    async def stream(self, request: CompletionRequest) -> AsyncIterator[Chunk]:
        last: LLMError = RateLimitedError(self.cooldown_detail(), provider=self.name)
        models = self._available_models()
        for model in models:
            started = False
            hurry = request.effort == "quick" and model != models[-1]
            try:
                first, rest = await self._open(request, model, PATIENCE_SECONDS if hurry else None)
                self._overloads.pop(model, None)
                usage = None
                async for event in _chain(first, rest):
                    usage = event.usage_metadata or usage
                    text = _text_of(event)
                    calls = tuple(
                        ToolCall(name=call.name or "", arguments=dict(call.args or {}))
                        for call in event.function_calls or ()
                    )
                    if text or calls:
                        started = True
                        yield Chunk(text=text, tool_calls=calls)
                yield Chunk(is_final=True, usage=_usage_of(usage, model))
                return
            except genai_errors.APIError as exc:
                last = self._quota_error(model, exc)
                if started or not last.is_retryable:
                    raise last from exc
            except _TRANSPORT_ERRORS as exc:
                last = self._rest(model, _unreachable(exc))
                if started:
                    raise last from exc
        raise last

    def info(self) -> ProviderInfo:
        available = self._available_models()
        detail = "; ".join(
            self._quota_detail(model) for model in self._models if model in self._cooldowns
        )
        return ProviderInfo(
            name=self.name, model=self._model, configured=bool(available), detail=detail
        )

    def supports_tools(self) -> bool:
        return True
