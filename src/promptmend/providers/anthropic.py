from __future__ import annotations

from dataclasses import KW_ONLY, dataclass, field

from .base import HttpProvider, ProviderError, finalize_content
from .usage import anthropic_usage

# The Messages API pins its schema via a required version header.
ANTHROPIC_VERSION = "2023-06-01"

# Model id prefixes of Claude models that reject `output_config.effort` with HTTP 400 (#277):
# Sonnet 4.5, Haiku 4.5, Opus 4.1, Opus 4 and Sonnet 4 (dated ids and -0 aliases), and every
# Claude 3 and 2 model. Any other id, including one released later, gets the effort; a level
# a model does not take (xhigh on a 4.6 model) is the user's explicit choice and is sent.
NO_EFFORT_MODELS = (
    "claude-sonnet-4-5",
    "claude-haiku-4-5",
    "claude-opus-4-1",
    "claude-opus-4-0",
    "claude-opus-4-2025",
    "claude-sonnet-4-0",
    "claude-sonnet-4-2025",
    "claude-3",
    "claude-2",
)


def takes_effort(model: str) -> bool:
    """Whether ``model`` accepts `output_config.effort`: not one of ``NO_EFFORT_MODELS``."""
    return not model.strip().lower().startswith(NO_EFFORT_MODELS)


@dataclass
class AnthropicProvider(HttpProvider):
    """Chat provider for Anthropic's native Messages API.

    This is not OpenAI-compatible: the system prompt is a top-level field,
    max_tokens is required, and the response is a list of content blocks.
    """

    api_key: str = field(repr=False)
    _: KW_ONLY
    name: str = "anthropic"
    label: str = "Anthropic"
    max_tokens: int = 1200
    # `output_config.effort` (parsers.ANTHROPIC_EFFORTS); empty, or a model in
    # NO_EFFORT_MODELS, sends no output_config.
    effort: str = ""

    def generate(self, prompt: str, system_prompt: str) -> str:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        payload: dict[str, object] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system_prompt,
            "messages": [{"role": "user", "content": prompt}],
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        # No `thinking` field: the default (adaptive) is the one setting every current Claude
        # model accepts (Sonnet 5.5 and Opus 5.5 reject `disabled`); effort bounds it.
        if self.effort and takes_effort(self.model):
            payload["output_config"] = {"effort": self.effort}
        data = self._post("/v1/messages", payload, anthropic_usage, headers)

        try:
            # Every text block, in order (a reply may be split into several); thinking and
            # other blocks are skipped. None when there is no text block, e.g. only thinking
            # before the token cap.
            texts = [
                block["text"]
                for block in data["content"]  # type: ignore[attr-defined]
                if block.get("type") == "text"
            ]
            ok = texts and all(isinstance(text, str) for text in texts)
            content = "".join(texts) if ok else None
        except (KeyError, TypeError, AttributeError) as exc:
            raise ProviderError(f"{self.label} response was malformed") from exc

        return finalize_content(
            content, self.label, stop_reason=data.get("stop_reason"), cap_hint=self.cap_hint
        )
