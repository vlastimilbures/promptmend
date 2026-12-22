from __future__ import annotations

import re
from dataclasses import KW_ONLY, dataclass

from .base import HttpProvider, ProviderError, chat_messages, finalize_content
from .usage import ollama_usage

# What every Ollama runner's error for a prompt longer than the context window contains: "the
# input length exceeds the context length", "exceeds the available context size", …
_TOO_LONG = re.compile("context (?:length|size)")


@dataclass
class OllamaProvider(HttpProvider):
    """Chat provider for Ollama's native /api/chat endpoint."""

    _: KW_ONLY
    name: str = "ollama"
    label: str = "Ollama"
    # Off by default: disables reasoning for thinking-capable models such as qwen3.
    think: bool = False
    # options.num_predict, sent only when set (--max-tokens): Ollama's own default otherwise.
    max_tokens: int | None = None
    # options.num_ctx, sent only when set (OLLAMA_NUM_CTX): Ollama's own context otherwise.
    num_ctx: int | None = None
    # The next step when the draft does not fit the window (factory.context_hint()).
    context_hint: str = ""

    def generate(self, prompt: str, system_prompt: str) -> str:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": chat_messages(system_prompt, prompt),
            "stream": False,
            "think": self.think,
            # Report a prompt that does not fit the context window, and end the reply when the
            # window is full: by default Ollama drops the start of the text (the instructions)
            # in both cases and says nothing. Servers before 0.12.6 ignore the fields.
            "truncate": False,
            "shift": False,
        }
        options: dict[str, object] = {}
        if self.temperature is not None:
            options["temperature"] = self.temperature
        if self.max_tokens:
            options["num_predict"] = self.max_tokens
        if self.num_ctx:
            options["num_ctx"] = self.num_ctx
        if options:
            payload["options"] = options
        try:
            data = self._post("/api/chat", payload, ollama_usage)
        except ProviderError as exc:
            # The server's reason names the model (a wrong base URL's 404 does not). Pulling it
            # here helps only when the server is this machine's.
            if exc.status == 404 and self.local and self.model and self.model in str(exc):
                raise ProviderError(
                    f"{self.label} does not have the model: `ollama pull {self.model}`",
                    status=exc.status,
                ) from exc
            if not _TOO_LONG.search(str(exc)):
                raise
            hint = f"; {self.context_hint}" if self.context_hint else ""
            raise ProviderError(
                f"{self.label}: the draft does not fit the model's context window{hint}",
                status=exc.status,
            ) from exc

        try:
            content = data["message"]["content"]  # type: ignore[index]
        except (KeyError, TypeError) as exc:
            raise ProviderError(f"{self.label} response was malformed") from exc

        return finalize_content(
            content, self.label, stop_reason=data.get("done_reason"), cap_hint=self.cap_hint
        )
