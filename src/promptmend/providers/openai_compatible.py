from __future__ import annotations

from collections.abc import Callable
from dataclasses import KW_ONLY, dataclass, field

from .base import HttpProvider, ProviderError, body_error, chat_messages, finalize_content
from .usage import UsageParser, openai_usage

# Refused in extra_body: keys that would send different text, or send it to a different model
# or service. extra_body is merged over the payload, past what the data-protection gate checked.
# OpenRouter's: ``models`` (fallback models), ``prompt`` (instead of messages), ``preset`` (can
# set the model and a system prompt), ``plugins`` (web search sends the draft to a provider).
_RESERVED_BODY_KEYS = frozenset({"model", "messages", "models", "prompt", "preset", "plugins"})


@dataclass
class OpenAICompatibleProvider(HttpProvider):
    """Chat provider for any OpenAI-compatible /chat/completions endpoint.

    Covers OpenAI, OpenRouter, LM Studio, and other compatible servers. The API key is
    optional so local servers (LM Studio) work without one.
    """

    _: KW_ONLY
    name: str = "openai-compatible"
    label: str = "OpenAI-compatible endpoint"
    api_key: str | None = field(default=None, repr=False)
    max_tokens: int | None = None
    # The field that carries max_tokens: OpenAI's reasoning models want max_completion_tokens.
    cap_field: str = "max_tokens"
    # A top-level `reasoning_effort` (OpenAI), omitted when empty. OpenRouter's nested
    # `reasoning` arrives in extra_body instead.
    reasoning_effort: str = ""
    extra_headers: dict[str, str] = field(default_factory=dict)
    # Both default to inert; used by scripts/bench_models.py to add request fields and read
    # the raw body of a successful reply.
    extra_body: dict[str, object] = field(default_factory=dict)
    on_response: Callable[[dict[str, object]], None] | None = None
    # Reads the reply's usage; openrouter_usage also reads the cost and the serving provider.
    usage: UsageParser = field(default=openai_usage, repr=False, compare=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        # A programming error (extra_body is built in code, never from a setting's name):
        # refused here, so no provider is ever built that would send another model or text.
        # Names the key only, never its value.
        if reserved := sorted(_RESERVED_BODY_KEYS.intersection(self.extra_body)):
            raise ValueError(f"extra_body cannot set {', '.join(reserved)}")

    def generate(self, prompt: str, system_prompt: str) -> str:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, object] = {
            "model": self.model,
            "messages": chat_messages(system_prompt, prompt),
        }
        if self.max_tokens:
            payload[self.cap_field] = self.max_tokens
        # Omitted when None: some models (e.g. openai/gpt-5-nano) reject the field.
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        payload.update(self.extra_body)

        data = self._post("/chat/completions", payload, self.usage, headers)
        if self.on_response is not None:
            self.on_response(data)

        try:
            choice = data["choices"][0]  # type: ignore[index]
            # OpenRouter puts an error raised mid-generation in the choice it cut short.
            if error := body_error(self.label, choice):
                raise error
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.label} response was malformed") from exc

        return finalize_content(
            content,
            self.label,
            stop_reason=choice.get("finish_reason"),
            cap_hint=self.cap_hint,
        )
