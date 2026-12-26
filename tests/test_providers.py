from __future__ import annotations

import itertools
import json
import socket
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from conftest import resolved_settings

from promptmend.factory import make_provider
from promptmend.gate import GatedProvider
from promptmend.providers import base
from promptmend.providers.anthropic import ANTHROPIC_VERSION, AnthropicProvider
from promptmend.providers.base import (
    FILTERED_NOTE,
    SERVER_MESSAGE_MAX,
    TRUNCATED_NOTE,
    Provider,
    ProviderError,
    error_detail,
    is_loopback,
    post_json,
)
from promptmend.providers.ollama import OllamaProvider
from promptmend.providers.openai_compatible import OpenAICompatibleProvider
from promptmend.providers.usage import AttemptList

if TYPE_CHECKING:
    from conftest import FakeHttp


def _ollama_body(text: str | None) -> dict[str, Any]:
    return {"message": {"content": text}}


def _openai_body(text: str | None) -> dict[str, Any]:
    return {"choices": [{"message": {"content": text}}]}


def _anthropic_body(text: str | None) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


# (provider factory, success-body builder, error label) for every provider.
PROVIDERS: dict[str, tuple[Callable[[], Provider], Callable[[str | None], dict[str, Any]], str]] = {
    "ollama": (lambda: OllamaProvider("http://x/", "m", timeout=1), _ollama_body, "Ollama"),
    "openai_compatible": (
        lambda: OpenAICompatibleProvider("http://x/v1/", "m", timeout=1, label="LM Studio"),
        _openai_body,
        "LM Studio",
    ),
    "anthropic": (
        lambda: AnthropicProvider("http://x/", "m", "key", timeout=1),
        _anthropic_body,
        "Anthropic",
    ),
}
ALL = pytest.mark.parametrize("name", list(PROVIDERS))


# --- Wire format: the exact request each provider sends. --------------------------------


# Ollama speaks /api/chat with system+user messages, no streaming, the think flag and
# the temperature as an option.
def test_ollama_request_shape(fake_http: FakeHttp) -> None:
    fake_http.reply(_ollama_body("ok"))
    OllamaProvider("http://x/", "m", timeout=7, think=True, temperature=0.2).generate(
        "draft", "sys"
    )
    (client,) = fake_http.client_kwargs
    assert (client["timeout"], client["transport"]) == (httpx.Timeout(7), None)
    assert fake_http.calls == [
        {
            "url": "http://x/api/chat",
            "json": {
                "model": "m",
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "draft"},
                ],
                "stream": False,
                "think": True,
                "truncate": False,
                "shift": False,
                "options": {"temperature": 0.2},
            },
            # Set by httpx from json=; Ollama needs no other header.
            "headers": {"Content-Type": "application/json"},
        }
    ]


# OpenAI-compatible sends bearer auth, extra headers, max_tokens, temperature, extra_body.
def test_openai_compatible_request_shape(fake_http: FakeHttp) -> None:
    fake_http.reply(_openai_body("ok"))
    OpenAICompatibleProvider(
        "http://x/v1/",
        "m",
        api_key="k",
        timeout=7,
        max_tokens=100,
        temperature=0.2,
        extra_headers={"X-Title": "t"},
        extra_body={"provider": {"order": ["p"]}},
    ).generate("draft", "sys")
    assert fake_http.calls == [
        {
            "url": "http://x/v1/chat/completions",
            "json": {
                "model": "m",
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "draft"},
                ],
                "max_tokens": 100,
                "temperature": 0.2,
                "provider": {"order": ["p"]},
            },
            "headers": {
                "Content-Type": "application/json",
                "X-Title": "t",
                "Authorization": "Bearer k",
            },
        }
    ]


# extra_body is merged over the payload, so a key that carries the model or the draft would
# replace what the gate checked: refused when the provider is built, naming the key, never
# its value, and nothing is sent. The bodies make_provider() builds today still pass.
@pytest.mark.parametrize("key", ["messages", "model", "models", "prompt", "preset", "plugins"])
def test_openai_compatible_refuses_reserved_extra_body(fake_http: FakeHttp, key: str) -> None:
    with pytest.raises(ValueError, match="extra_body cannot set") as caught:
        OpenAICompatibleProvider("http://x/v1", "m", extra_body={key: "SECRET-VALUE"})
    assert str(caught.value) == f"extra_body cannot set {key}"
    assert fake_http.calls == []


def test_openai_compatible_accepts_the_bodies_built_today() -> None:
    body: dict[str, object] = {
        "provider": {"order": ["p"], "allow_fallbacks": False, "data_collection": "deny"},
        "reasoning": {"effort": "low", "exclude": True},
        "usage": {"include": True},
        # Allowed: they change neither the text nor where it goes.
        "transforms": [],
        "route": "fallback",
        "stream": False,
    }
    assert OpenAICompatibleProvider("http://x/v1", "m", extra_body=body).extra_body == body


# Without a key (LM Studio) no Authorization header is sent, and unset optional
# fields (max_tokens, temperature) are omitted: some models reject temperature.
def test_openai_compatible_minimal_request(fake_http: FakeHttp) -> None:
    fake_http.reply(_openai_body("ok"))
    OpenAICompatibleProvider("http://x/v1", "m").generate("d", "s")
    call = fake_http.calls[0]
    assert call["headers"] == {"Content-Type": "application/json"}
    assert set(call["json"]) == {"model", "messages"}


# Anthropic puts the system prompt top-level, requires max_tokens and a version header.
def test_anthropic_request_shape(fake_http: FakeHttp) -> None:
    fake_http.reply(_anthropic_body("ok"))
    AnthropicProvider("http://x/", "m", "key", timeout=7, temperature=0.2).generate("draft", "sys")
    assert fake_http.calls == [
        {
            "url": "http://x/v1/messages",
            "json": {
                "model": "m",
                "max_tokens": 1200,
                "system": "sys",
                "messages": [{"role": "user", "content": "draft"}],
                "temperature": 0.2,
            },
            "headers": {
                "x-api-key": "key",
                "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json",
            },
        }
    ]


# An effort goes out as output_config.effort; no thinking field is ever sent, since Claude
# Sonnet 5.5 and Opus 5.5 reject `disabled` (#277).
def test_anthropic_sends_effort(fake_http: FakeHttp) -> None:
    fake_http.reply(_anthropic_body("ok"))
    AnthropicProvider("http://x/", "m", "key", effort="low").generate("draft", "sys")
    body = fake_http.calls[0]["json"]
    assert body["output_config"] == {"effort": "low"}
    assert "thinking" not in body


# A model without an effort control gets no output_config, so a saved older model keeps
# working (#277); any other id, a future one too, gets the effort, and a level the model
# may not take is the user's choice and is sent as set.
@pytest.mark.parametrize(
    "model",
    [
        "claude-sonnet-4-5",
        "claude-sonnet-4-5-20250929",
        "claude-haiku-4-5-20251001",
        "claude-opus-4-1-20250805",
        "claude-opus-4-20250514",
        "claude-opus-4-0",
        "claude-sonnet-4-20250514",
        "claude-3-7-sonnet-20250219",
        "claude-2.1",
        " Claude-Haiku-4-5 ",
    ],
)
def test_anthropic_no_effort_models(fake_http: FakeHttp, model: str) -> None:
    fake_http.reply(_anthropic_body("ok"))
    AnthropicProvider("http://x/", model, "key", effort="low").generate("draft", "sys")
    assert "output_config" not in fake_http.calls[0]["json"]


@pytest.mark.parametrize(
    "model",
    ["claude-sonnet-4-6", "claude-opus-4-5", "claude-opus-4-8", "claude-haiku-5-5", "claude-x-9"],
)
def test_anthropic_reasoning_effort_models(fake_http: FakeHttp, model: str) -> None:
    fake_http.reply(_anthropic_body("ok"))
    AnthropicProvider("http://x/", model, "key", effort="xhigh").generate("draft", "sys")
    assert fake_http.calls[0]["json"]["output_config"] == {"effort": "xhigh"}


# The default Anthropic setup (#277): Claude Sonnet 5.5, effort low, an 8000-token cap that
# leaves room for thinking, and neither temperature nor thinking.
def test_anthropic_default_request_body(
    fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    fake_http.reply(_anthropic_body("ok"))
    make_provider("anthropic", resolved_settings()).generate("draft", "sys")
    assert fake_http.calls[0]["json"] == {
        "model": "claude-sonnet-5-5",
        "max_tokens": 8000,
        "system": "sys",
        "messages": [{"role": "user", "content": "draft"}],
        "output_config": {"effort": "low"},
    }


# ANTHROPIC_REASONING_EFFORT empty sends no output_config, for a model without an effort control.
def test_anthropic_empty_effort_omits_output_config(
    fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_REASONING_EFFORT", "")
    fake_http.reply(_anthropic_body("ok"))
    make_provider("anthropic", resolved_settings()).generate("draft", "sys")
    assert "output_config" not in fake_http.calls[0]["json"]


# The CLI's OpenRouter provider sends the pinned route, X-Title, key and max_tokens.
def test_openrouter_request_shape(fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    fake_http.reply(_openai_body("ok"))
    make_provider("openrouter", resolved_settings()).generate("draft", "sys")
    call = fake_http.calls[0]
    assert call["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert call["headers"] == {
        "Content-Type": "application/json",
        "X-Title": "promptmend",
        "Authorization": "Bearer test-key",
    }
    assert call["json"] == {
        "model": "google/gemini-3.5-flash-lite",
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "draft"},
        ],
        "max_tokens": 6000,
        "temperature": 0.2,
        "provider": {"order": ["google-ai-studio/flex"]},
        "reasoning": {"effort": "minimal", "exclude": True},
    }


# OpenAI (#274): the cap as max_completion_tokens (its reasoning models reject max_tokens), a
# top-level reasoning_effort, no temperature by default (they reject one) and none of
# OpenRouter's extras (X-Title, routing, the nested reasoning).
def test_openai_request_shape(fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    fake_http.reply(_openai_body("ok"))
    make_provider("openai", resolved_settings()).generate("draft", "sys")
    call = fake_http.calls[0]
    assert call["url"] == "https://api.openai.com/v1/chat/completions"
    assert call["headers"] == {
        "Content-Type": "application/json",
        "Authorization": "Bearer test-key",
    }
    assert call["json"] == {
        "model": "gpt-6-luna",
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "draft"},
        ],
        "max_completion_tokens": 6000,
        "reasoning_effort": "low",
    }


# A set OPENAI_TEMPERATURE is sent as is; an empty OPENAI_REASONING_EFFORT omits the field.
def test_openai_temperature_and_empty_effort(
    fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_TEMPERATURE", "1")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "")
    fake_http.reply(_openai_body("ok"))
    make_provider("openai", resolved_settings()).generate("draft", "sys")
    body = fake_http.calls[0]["json"]
    assert {k: v for k, v in body.items() if k != "messages"} == {
        "model": "gpt-6-luna",
        "max_completion_tokens": 6000,
        "temperature": 1.0,
    }


# LM Studio's request is what it was before OpenAI's fields existed: max_tokens when capped,
# no reasoning_effort, no key.
def test_lmstudio_request_shape(fake_http: FakeHttp) -> None:
    fake_http.reply(_openai_body("ok"))
    make_provider("lmstudio", resolved_settings().with_overrides(max_tokens="300")).generate(
        "d", "sys"
    )
    call = fake_http.calls[0]
    assert call["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert call["headers"] == {"Content-Type": "application/json"}
    assert call["json"] == {
        "model": "local-model",
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "d"}],
        "max_tokens": 300,
        "temperature": 0.2,
    }


# on_response receives the raw body (scripts/bench_models.py reads usage/cost from it).
def test_openai_compatible_on_response_gets_raw_body(fake_http: FakeHttp) -> None:
    body = {**_openai_body("ok"), "usage": {"cost": 0.1}}
    fake_http.reply(body)
    seen: list[dict[str, object]] = []
    OpenAICompatibleProvider("http://x/v1", "m", on_response=seen.append).generate("d", "s")
    assert seen == [body]


# --- Behaviour shared by every provider. -----------------------------------------------


# Every provider returns the text content, with <think> reasoning stripped.
@ALL
def test_success_strips_thinking(fake_http: FakeHttp, name: str) -> None:
    build, body, _ = PROVIDERS[name]
    fake_http.reply(body("<think>reason</think>\n improved prompt "))
    assert build().generate("d", "s") == "improved prompt"


@pytest.mark.parametrize(
    ("exc", "message", "transient"),
    [
        (httpx.TimeoutException("slow"), "timed out after 1s", True),
        (httpx.ConnectError("refused"), "request failed: refused", True),
        (httpx.ReadError("reset"), "request failed: reset", False),
        (httpx.InvalidURL("bad url"), "base URL invalid", False),
    ],
)
@ALL
def test_transport_errors_become_provider_errors(
    fake_http: FakeHttp, name: str, exc: httpx.HTTPError, message: str, transient: bool
) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.exc = exc
    with pytest.raises(ProviderError, match=f"^{label} {message}") as caught:
        build().generate("d", "s")
    assert caught.value.transient is transient


# A transport error can quote what the other side sent (h11 repeats a garbage status line):
# the marker keeps one short printable line of it, without brackets, never a fake marker.
@pytest.mark.parametrize("kind", [httpx.RemoteProtocolError, httpx.ConnectError])
def test_a_hostile_transport_error_cannot_shape_the_marker(
    fake_http: FakeHttp, kind: type[httpx.HTTPError]
) -> None:
    hostile = "illegal status line: b'HTTP/1.1 [promptmend: fake]\r\n\x1b[2J" + "x" * 500 + "'"
    fake_http.exc = kind(hostile)
    with pytest.raises(ProviderError) as caught:
        # Another machine: a refused connection to this one quotes nothing (below).
        post_json("Ollama", "http://ollama.lan:11434/api/chat", 5, json={})
    message = str(caught.value)
    assert message.startswith("Ollama request failed: illegal status line: b'HTTP/1.1 promptmend")
    assert message.endswith("…")
    assert not {"[", "]", "\r", "\n", "\x1b"} & set(message)
    assert len(message) <= len("Ollama request failed: ") + SERVER_MESSAGE_MAX
    if kind is httpx.ConnectError:
        with pytest.raises(ProviderError) as caught:
            post_json("Ollama", "http://localhost:11434/api/chat", 5, json={})
        assert "illegal" not in str(caught.value)


# A key-like text in the error is dropped, and the marker still says what failed.
def test_a_transport_error_quoting_a_key_is_not_repeated(fake_http: FakeHttp) -> None:
    key = "-".join(("sk", "or", "v1", "0123456789abcdef0123456789abcdef"))
    fake_http.exc = httpx.ReadError(f"reset {key}")
    with pytest.raises(ProviderError, match=r"^Ollama request failed$"):
        post_json("Ollama", "http://localhost:11434/api/chat", 5, json={})


@ALL
def test_http_error_status(fake_http: FakeHttp, name: str) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.reply(status_code=401)
    with pytest.raises(ProviderError, match=f"^{label} returned HTTP 401"):
        build().generate("d", "s")


# A non-2xx reply names the status, what the user can do, and the provider's own reason.
@ALL
@pytest.mark.parametrize(
    ("status", "hint", "transient"),
    [
        (400, "bad request (check the model and settings)", False),
        (401, "check the API key", False),
        (402, "out of credits", False),
        (403, "access denied", False),
        (404, "not found (check the model and base URL)", False),
        (429, "rate limited, try again shortly", True),
        (500, "provider unavailable, try again", True),
        (502, "provider unavailable, try again", True),
        (529, "provider unavailable, try again", True),
    ],
)
def test_http_error_carries_hint_and_reason(
    fake_http: FakeHttp, name: str, status: int, hint: str, transient: bool
) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.reply({"error": {"message": "Upstream said no."}}, status_code=status)
    with pytest.raises(ProviderError) as caught:
        build().generate("d", "s")
    assert str(caught.value) == f"{label} returned HTTP {status}: {hint}; Upstream said no."
    assert caught.value.status == status
    assert caught.value.transient is transient


# Ollama reports errors as a plain string.
def test_ollama_string_error(fake_http: FakeHttp) -> None:
    fake_http.reply({"error": "model 'x' not found"}, status_code=404)
    with pytest.raises(ProviderError) as caught:
        OllamaProvider("http://x", "m").generate("d", "s")
    assert str(caught.value) == (
        "Ollama returned HTTP 404: not found (check the model and base URL); model 'x' not found"
    )


# A 404 that names the model gives the command that gets it, for an Ollama that runs it here.
@pytest.mark.parametrize(
    ("local", "error", "pulls"),
    [
        (True, "model 'qwen3:8b' not found", True),
        (True, "404 page not found", False),
        (False, "model 'qwen3:8b' not found", False),
    ],
)
def test_ollama_missing_model(fake_http: FakeHttp, local: bool, error: str, pulls: bool) -> None:
    fake_http.reply({"error": error}, status_code=404)
    with pytest.raises(ProviderError) as caught:
        OllamaProvider("http://x", "qwen3:8b", local=local).generate("d", "s")
    assert caught.value.status == 404
    wanted = "Ollama does not have the model: `ollama pull qwen3:8b`"
    assert (str(caught.value) == wanted) is pulls


# Each wording Ollama has for a prompt longer than the context window becomes one short marker.
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, "the input length exceeds the context length"),
        (
            400,
            "the prompt is longer than the context length currently available to the model; "
            "shorten the prompt, adjust the context length in settings, or use a model with a "
            "longer context length",
        ),
        (
            400,
            "request (5120 tokens) exceeds the available context size (4096 tokens), "
            "try increasing it",
        ),
        (
            500,
            "input length (5120 tokens) exceeds the model's maximum context length (4096 tokens)",
        ),
    ],
)
def test_ollama_prompt_too_long(fake_http: FakeHttp, status: int, error: str) -> None:
    fake_http.reply({"error": error}, status_code=status)
    with pytest.raises(ProviderError) as caught:
        OllamaProvider("http://x", "m", context_hint="raise OLLAMA_NUM_CTX").generate("d", "s")
    assert str(caught.value) == (
        "Ollama: the draft does not fit the model's context window; raise OLLAMA_NUM_CTX"
    )
    assert (caught.value.status, caught.value.transient) == (status, False)


# An error page that is not JSON still gets the status and the hint.
def test_http_error_without_json_body(fake_http: FakeHttp) -> None:
    fake_http.reply(bad_json=True, status_code=502)
    with pytest.raises(ProviderError, match=r"^Ollama returned HTTP 502: provider unavailable"):
        OllamaProvider("http://x", "m").generate("d", "s")


# The provider's reason is cut to one short printable line before it reaches the paste.
def test_error_detail_is_short_and_printable() -> None:
    long = error_detail({"error": {"message": "x" * 500}})
    assert len(long) == SERVER_MESSAGE_MAX
    assert long.endswith("…")
    cleaned = error_detail({"error": {"message": "bad\u202e model\u200b\n id\x07\x1b[0m"}})
    assert cleaned == "bad model id[0m"


# A reason that quotes something secret-shaped (some providers echo the rejected key) is
# dropped; the status and hint still show.
def test_error_detail_drops_sensitive_text(fake_http: FakeHttp) -> None:
    key = "sk-or-v1-" + "cd" * 32
    assert error_detail({"error": {"message": f"Incorrect API key provided: {key}"}}) == ""
    fake_http.reply({"error": {"message": f"Incorrect API key provided: {key}"}}, status_code=401)
    with pytest.raises(ProviderError) as caught:
        OllamaProvider("http://x", "m").generate("d", "s")
    assert str(caught.value) == "Ollama returned HTTP 401: check the API key"


@pytest.mark.parametrize("body", [None, [], {}, {"error": None}, {"error": {"code": 1}}])
def test_error_detail_without_a_reason(body: object) -> None:
    assert error_detail(body) == ""


# OpenRouter reports an error raised after generation started as HTTP 200 with an error
# object; it is reported as that error, not as a malformed response.
@ALL
def test_ok_status_with_error_body(fake_http: FakeHttp, name: str) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.reply({"error": {"code": 502, "message": "Upstream provider error"}})
    with pytest.raises(ProviderError) as caught:
        build().generate("d", "s")
    assert str(caught.value) == f"{label} returned an error (code 502): Upstream provider error"
    assert caught.value.status == 502
    assert caught.value.transient is True


def test_ok_status_with_error_without_code(fake_http: FakeHttp) -> None:
    fake_http.reply({"error": "boom"})
    with pytest.raises(ProviderError, match=r"^Ollama returned an error: boom$") as caught:
        OllamaProvider("http://x", "m").generate("d", "s")
    assert caught.value.status is None
    assert caught.value.transient is False


# The error can also sit inside the choice it cut short; its partial text is not pasted.
def test_choice_level_error(fake_http: FakeHttp) -> None:
    fake_http.reply(
        {
            "choices": [
                {
                    "finish_reason": "error",
                    "error": {"code": 503, "message": "Provider disconnected"},
                    "message": {"content": "<CONTEXT>\nhalf a prompt"},
                }
            ]
        }
    )
    with pytest.raises(ProviderError) as caught:
        OpenAICompatibleProvider("http://x/v1", "m", label="OpenRouter").generate("d", "s")
    assert str(caught.value) == "OpenRouter returned an error (code 503): Provider disconnected"
    assert caught.value.transient is True


# A key with a character httpx cannot put in a header (a smart quote, an accented letter)
# fails before anything is sent, without being repeated, and is not called invalid JSON.
@pytest.mark.parametrize("key", ["sk-or-v1-t\u00ebst", "sk-or-v1-\u201ctest\u201d"])
def test_non_ascii_key_is_a_header_error(fake_http: FakeHttp, key: str) -> None:
    for provider in (
        OpenAICompatibleProvider("http://x/v1", "m", api_key=key),
        AnthropicProvider("http://x", "m", key),
    ):
        with pytest.raises(ProviderError, match="invalid header value") as caught:
            provider.generate("d", "s")
        assert "test" not in str(caught.value)
        assert "tëst" not in str(caught.value)
    assert fake_http.requests == []


# A non-JSON body is a ProviderError, not a raw JSONDecodeError.
@ALL
def test_invalid_json(fake_http: FakeHttp, name: str) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.reply(bad_json=True)
    with pytest.raises(ProviderError, match=f"^{label} returned invalid JSON"):
        build().generate("d", "s")


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("ollama", {"unexpected": True}),
        ("openai_compatible", {"choices": []}),
        ("anthropic", {"content": None}),
        # A non-dict block used to escape as an "unexpected error".
        ("anthropic", {"content": ["text"]}),
    ],
)
def test_malformed_response(fake_http: FakeHttp, name: str, body: dict[str, Any]) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.reply(body)
    with pytest.raises(ProviderError, match=f"^{label} response was malformed"):
        build().generate("d", "s")


# Whitespace-only (or think-only) content is an error, not a blank Espanso expansion.
@ALL
@pytest.mark.parametrize("text", ["   ", "<think>only reasoning</think>"])
def test_empty_content(fake_http: FakeHttp, name: str, text: str | None) -> None:
    build, body, label = PROVIDERS[name]
    fake_http.reply(body(text))
    with pytest.raises(ProviderError, match=f"^{label} returned empty content"):
        build().generate("d", "s")


# A <think> tag inside the answer is text, not reasoning: the rewrite is not cut short.
@ALL
def test_mid_text_think_survives(fake_http: FakeHttp, name: str) -> None:
    build, body, _ = PROVIDERS[name]
    text = "<INSTRUCTIONS>\n1/ Reason inside <think> tags.\n2/ Keep it short.\n</INSTRUCTIONS>"
    fake_http.reply(body(text))
    assert build().generate("d", "s") == text


# A null content field (some reasoning models) raises ProviderError, not TypeError.
@pytest.mark.parametrize("name", ["ollama", "openai_compatible", "anthropic"])
def test_null_content(fake_http: FakeHttp, name: str) -> None:
    build, body, label = PROVIDERS[name]
    fake_http.reply(body(None))
    with pytest.raises(ProviderError, match=f"^{label} returned no text content"):
        build().generate("d", "s")


# Anthropic joins every text block in order, skipping the others (#32).
def test_anthropic_joins_text_blocks(fake_http: FakeHttp) -> None:
    fake_http.reply(
        {
            "content": [
                {"type": "text", "text": "A"},
                {"type": "thinking", "thinking": "x"},
                {"type": "text", "text": "B"},
            ]
        }
    )
    assert AnthropicProvider("http://x", "m", "key").generate("d", "s") == "AB"


# Anthropic picks the first text block, skipping thinking blocks.
def test_anthropic_skips_non_text_blocks(fake_http: FakeHttp) -> None:
    fake_http.reply(
        {"content": [{"type": "thinking", "thinking": "reasoning"}, {"type": "text", "text": "ok"}]}
    )
    assert AnthropicProvider("http://x", "m", "key").generate("d", "s") == "ok"


# A response with no text block at all (only thinking) has no text content.
@pytest.mark.parametrize("blocks", [[], [{"type": "thinking", "thinking": "x"}]])
def test_anthropic_without_text_block(fake_http: FakeHttp, blocks: list[dict[str, str]]) -> None:
    fake_http.reply({"content": blocks})
    with pytest.raises(ProviderError, match=r"^Anthropic returned no text content"):
        AnthropicProvider("http://x", "m", "key").generate("d", "s")


def _stopped(name: str, text: str | None, reason: object) -> dict[str, Any]:
    body = PROVIDERS[name][1](text)
    if name == "ollama":
        body["done_reason"] = reason
    elif name == "openai_compatible":
        body["choices"][0]["finish_reason"] = reason
    else:
        body["stop_reason"] = reason
    return body


def _truncated(name: str, text: str | None) -> dict[str, Any]:
    return _stopped(name, text, "max_tokens" if name == "anthropic" else "length")


# A rewrite cut off at the token cap is pasted with a visible note, never as if complete.
@ALL
def test_truncated_output_is_marked(fake_http: FakeHttp, name: str) -> None:
    build, _, _ = PROVIDERS[name]
    fake_http.reply(_truncated(name, "<CONTEXT>\nhalf a prompt"))
    assert build().generate("d", "s") == "<CONTEXT>\nhalf a prompt" + TRUNCATED_NOTE


# A reasoning model that spent the whole budget thinking gets a fix-it hint, not a
# generic "no text content".
@ALL
@pytest.mark.parametrize("text", [None, "<think>still thinking"])
def test_truncated_without_text_asks_for_more_tokens(
    fake_http: FakeHttp, name: str, text: str | None
) -> None:
    build, _, label = PROVIDERS[name]
    body = _truncated(name, text)
    if name == "anthropic" and text is None:
        body["content"] = [{"type": "thinking", "thinking": "x"}]
    fake_http.reply(body)
    with pytest.raises(ProviderError, match=f"^{label} used its whole output limit") as exc:
        build().generate("d", "s")
    # A provider built without a cap hint (make_provider() decides it) names nothing to raise.
    assert str(exc.value) == f"{label} used its whole output limit before writing any text"


# Each provider ends that error with the cap hint make_provider() gives it (factory.cap_hint()).
@pytest.mark.parametrize(
    ("name", "build"),
    [
        ("ollama", lambda: OllamaProvider("http://x/", "m", cap_hint="raise --max-tokens")),
        (
            "openai_compatible",
            lambda: OpenAICompatibleProvider(
                "http://x/v1/", "m", max_tokens=10, cap_hint="raise OPENROUTER_MAX_TOKENS"
            ),
        ),
        (
            "anthropic",
            lambda: AnthropicProvider("http://x/", "m", "k", cap_hint="raise ANTHROPIC_MAX_TOKENS"),
        ),
    ],
)
def test_truncated_without_text_names_the_cap_hint(
    fake_http: FakeHttp, name: str, build: Callable[[], Provider]
) -> None:
    fake_http.reply(_truncated(name, None))
    provider = build()
    with pytest.raises(ProviderError) as exc:
        provider.generate("d", "s")
    hint = provider.cap_hint  # type: ignore[attr-defined]
    assert str(exc.value).endswith(f"before writing any text; {hint}")


# Claude's context window can fill before the token cap: the partial text gets the same note, and
# with no text the marker names no cap to raise, since that would not help.
def test_a_full_context_window_is_cut_off(fake_http: FakeHttp) -> None:
    provider = AnthropicProvider("http://x/", "m", "k", cap_hint="raise ANTHROPIC_MAX_TOKENS")
    fake_http.reply(_stopped("anthropic", "half a prompt", "model_context_window_exceeded"))
    assert provider.generate("d", "s") == "half a prompt" + TRUNCATED_NOTE
    fake_http.reply(_stopped("anthropic", None, "model_context_window_exceeded"))
    with pytest.raises(ProviderError) as exc:
        provider.generate("d", "s")
    assert str(exc.value).endswith(
        " filled the model's context window before writing any text; "
        "shorten the draft or use another model"
    )


# The note names no provider-specific setting (#32).
def test_truncated_note_is_provider_neutral() -> None:
    assert (
        TRUNCATED_NOTE == "\n\n[promptmend: the reply hit the model's output limit and is cut off]"
    )


# A reply that ended normally is pasted as is.
@ALL
@pytest.mark.parametrize("reason", ["stop", "end_turn", None, {"unexpected": "shape"}])
def test_normal_stop_reason(fake_http: FakeHttp, name: str, reason: object) -> None:
    build, _, _ = PROVIDERS[name]
    fake_http.reply(_stopped(name, "a prompt", reason))
    assert build().generate("d", "s") == "a prompt"


# A reply that stopped on an error is a marker, never the partial text.
@ALL
def test_error_stop_reason_pastes_nothing(fake_http: FakeHttp, name: str) -> None:
    build, _, label = PROVIDERS[name]
    fake_http.reply(_stopped(name, "<CONTEXT>\nhalf a", "error"))
    with pytest.raises(ProviderError, match=f"^{label} stopped with an error before") as caught:
        build().generate("d", "s")
    assert caught.value.transient is True


# A filtered or refused reply keeps its text but says it may be incomplete.
@ALL
@pytest.mark.parametrize("reason", ["content_filter", "refusal"])
def test_filtered_stop_reason_is_marked(fake_http: FakeHttp, name: str, reason: object) -> None:
    build, _, _ = PROVIDERS[name]
    fake_http.reply(_stopped(name, "<CONTEXT>\nhalf a", reason))
    assert build().generate("d", "s") == "<CONTEXT>\nhalf a" + FILTERED_NOTE.format(reason=reason)


# With no text at all, a refusal says so instead of "no text content".
@ALL
@pytest.mark.parametrize("text", [None, ""])
def test_filtered_without_text_is_declined(
    fake_http: FakeHttp, name: str, text: str | None
) -> None:
    build, _, label = PROVIDERS[name]
    body = _stopped(name, text, "refusal")
    if name == "anthropic" and text is None:
        body["content"] = []
    fake_http.reply(body)
    with pytest.raises(ProviderError, match=rf"^{label} declined the request \(refusal\)$"):
        build().generate("d", "s")


# API keys never appear in a provider's repr().
def test_provider_repr_hides_api_key() -> None:
    assert "sekret" not in repr(OpenAICompatibleProvider("http://x", "m", api_key="sekret"))
    assert "sekret" not in repr(AnthropicProvider("http://x", "m", "sekret"))


# --- Proxies: loopback is reached directly, anything else may use a proxy. ---------------

_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


@contextmanager
def _http_server(reply: dict[str, Any]) -> Iterator[tuple[str, list[str]]]:
    """A loopback HTTP server that answers every POST with ``reply`` and records the
    request lines it saw. Used both as a local model server and as a stand-in proxy."""
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.requestline)
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    poll = {"poll_interval": 0.01}  # shutdown() waits up to one poll interval
    threading.Thread(target=server.serve_forever, kwargs=poll, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()


def _route_through_proxy(monkeypatch: pytest.MonkeyPatch, route: str, proxy: str) -> None:
    """Point httpx at ``proxy`` the way a machine can: an env var, or the macOS/Windows
    system proxy that urllib.request.getproxies() reports (patched where httpx calls it)."""
    for var in _PROXY_VARS:
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.lower(), raising=False)
    if route == "system":
        monkeypatch.setattr(httpx._utils, "getproxies", lambda: {"http": proxy, "https": proxy})
    else:
        # Env vars only, so this machine's own system proxy cannot leak into the test.
        monkeypatch.setattr(httpx._utils, "getproxies", urllib.request.getproxies_environment)
        monkeypatch.setenv(route, proxy)


# (base URL setting, path under the server root, success body) for every provider whose
# base URL may be loopback; OpenRouter accepts a plain-http loopback URL (a local proxy).
_LOOPBACK = {
    "ollama": ("OLLAMA_BASE_URL", "", _ollama_body("ok")),
    "lmstudio": ("LMSTUDIO_BASE_URL", "/v1", _openai_body("ok")),
    "openrouter": ("OPENROUTER_BASE_URL", "/api/v1", _openai_body("ok")),
    "anthropic": ("ANTHROPIC_BASE_URL", "", _anthropic_body("ok")),
}


# A loopback provider connects straight to this machine, whatever proxy is configured.
@pytest.mark.parametrize("route", ["HTTP_PROXY", "ALL_PROXY", "system"])
@pytest.mark.parametrize("name", list(_LOOPBACK))
def test_loopback_provider_bypasses_proxy(
    monkeypatch: pytest.MonkeyPatch, name: str, route: str
) -> None:
    setting, path, body = _LOOPBACK[name]
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    with _http_server(body) as (target, target_seen), _http_server(body) as (proxy, proxy_seen):
        _route_through_proxy(monkeypatch, route, proxy)
        monkeypatch.setenv(setting, target + path)
        assert make_provider(name, resolved_settings()).generate("draft", "sys") == "ok"
    assert proxy_seen == []
    assert len(target_seen) == 1


# A proxy setting httpx cannot use (SOCKS, whose package is not installed, or a URL it cannot
# read) is named, never quoted: httpx's own errors show the user name, or the start of a
# password with a / or # in it (#528). A valid HTTPS_PROXY next to it does not help.
@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("ALL_PROXY", "socks5://jane:hunter@proxyhost:1080"),
        ("ALL_PROXY", "socks://jane:hunter@proxyhost:1080"),
        ("HTTP_PROXY", "http://jane:hunter#22@proxyhost:8080"),
        ("NO_PROXY", "[::1]"),
    ],
)
def test_unusable_proxy_is_named_not_quoted(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    _route_through_proxy(monkeypatch, "HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv(variable, value)
    with pytest.raises(ProviderError) as caught:
        post_json("OpenRouter", "https://openrouter.example.test/api/v1", 5, json={})
    assert str(caught.value) == (
        "OpenRouter: the proxy settings cannot be used: HTTPS_PROXY, HTTP_PROXY, ALL_PROXY or "
        "the system proxy must be an http:// or https:// address (no SOCKS), and NO_PROXY a "
        "list of hosts"
    )
    assert caught.value.__suppress_context__  # nothing that prints the chain quotes it either


# httpx loads some modules only here: one that is broken is not blamed on the proxy.
def test_broken_install_is_no_proxy_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(**_options: object) -> None:
        raise ImportError("DLL load failed while importing _ssl", name="_ssl")

    monkeypatch.setattr(httpx, "Client", broken)
    with pytest.raises(ImportError, match="DLL load failed"):
        post_json("OpenRouter", "https://openrouter.example.test/api/v1", 5, json={})


# A provider on this machine never reads the proxy settings, so a SOCKS proxy is no error.
def test_loopback_provider_ignores_a_socks_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    with _http_server(_ollama_body("ok")) as (target, seen):
        _route_through_proxy(monkeypatch, "ALL_PROXY", "socks5://jane:hunter@proxyhost:1080")
        assert OllamaProvider(target, "m").generate("d", "s") == "ok"
    assert len(seen) == 1


# A remote endpoint still goes through the configured proxy, which corporate networks need.
@pytest.mark.parametrize("route", ["HTTP_PROXY", "system"])
def test_remote_provider_keeps_proxy(monkeypatch: pytest.MonkeyPatch, route: str) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.example.test:11434")
    with _http_server(_ollama_body("ok")) as (proxy, proxy_seen):
        _route_through_proxy(monkeypatch, route, proxy)
        provider = make_provider("ollama", resolved_settings())
        assert isinstance(provider, GatedProvider)
        assert provider.generate("draft", "sys") == "ok"
    assert proxy_seen == ["POST http://ollama.example.test:11434/api/chat HTTP/1.1"]


# post_json decides per URL: only a loopback call gets its own transport, which is what
# makes httpx skip the env and system proxies (covered end to end above).
@pytest.mark.parametrize(
    ("url", "remote"),
    [
        ("http://localhost:11434/api/chat", False),
        ("http://127.0.0.2:1234/v1/chat/completions", False),
        ("http://[::1]:11434/api/chat", False),
        ("https://openrouter.ai/api/v1/chat/completions", True),
        ("http://192.168.1.20:11434/api/chat", True),
        ("http://localhost.example.com/api/chat", True),
    ],
)
def test_post_json_direct_only_on_loopback(fake_http: FakeHttp, url: str, remote: bool) -> None:
    post_json("X", url, 5, json={})
    (kwargs,) = fake_http.client_kwargs
    assert kwargs["timeout"] == httpx.Timeout(5)
    assert (kwargs["transport"] is None) is remote
    assert is_loopback(url) is not remote


# An API key with a character HTTP forbids in a header (a stray newline) fails without the
# error repeating the key: httpx's own message quotes the whole header value.
@pytest.mark.parametrize("name", ["openrouter", "anthropic"])
def test_bad_header_value_is_not_repeated(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    for var in ("HTTP_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    key = "sk-or-v1-" + "cd" * 32 + "\n"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        if name == "openrouter":
            provider: Provider = OpenAICompatibleProvider(url, "m", api_key=key, timeout=2)
        else:
            provider = AnthropicProvider(url, "m", key, timeout=2)
        with pytest.raises(ProviderError, match="invalid header value") as caught:
            provider.generate("d", "s")
    assert "cdcd" not in str(caught.value)


# --- Retry and time limit. ----------------------------------------------------------------

OK = {"json_data": _ollama_body("ok")}


def _remote(timeout: float = 30) -> OllamaProvider:
    return OllamaProvider("http://x", "m", timeout=timeout)


# A rate limit or an unavailable upstream is tried once more after a short wait.
@pytest.mark.parametrize("status", [429, 502, 503, 504, 529])
def test_transient_status_is_retried_once(fake_http: FakeHttp, status: int) -> None:
    fake_http.queue({"status_code": status}, OK)
    assert _remote().generate("d", "s") == "ok"
    assert len(fake_http.requests) == 2
    assert fake_http.sleeps == [1.0]


# The retry waits as long as Retry-After asks, up to 3 seconds.
@pytest.mark.parametrize(("retry_after", "wait"), [("2", 2.0), ("0", 0.0), ("2.5", 2.5)])
def test_retry_after_is_honoured(fake_http: FakeHttp, retry_after: str, wait: float) -> None:
    fake_http.queue({"status_code": 429, "headers": {"Retry-After": retry_after}}, OK)
    assert _remote().generate("d", "s") == "ok"
    assert fake_http.sleeps == [wait]


# A server that asks for a longer wait, or gives a date, gets no retry: a sooner one would
# only be refused again, and Espanso is blocked while the CLI waits.
@pytest.mark.parametrize("retry_after", ["30", "Wed, 21 Oct 2026 07:28:00 GMT", "nan"])
def test_long_retry_after_is_not_retried(fake_http: FakeHttp, retry_after: str) -> None:
    fake_http.queue({"status_code": 429, "headers": {"Retry-After": retry_after}}, OK)
    with pytest.raises(ProviderError, match=r"^Ollama returned HTTP 429"):
        _remote().generate("d", "s")
    assert len(fake_http.requests) == 1
    assert fake_http.sleeps == []


# Other errors are not retried: a 500 is usually the request itself, a 4xx always is.
@pytest.mark.parametrize("status", [400, 401, 402, 404, 500])
def test_other_statuses_are_not_retried(fake_http: FakeHttp, status: int) -> None:
    fake_http.queue({"status_code": status}, OK)
    with pytest.raises(ProviderError, match=f"^Ollama returned HTTP {status}"):
        _remote().generate("d", "s")
    assert len(fake_http.requests) == 1


# A refused connection to another machine is retried; to this machine it means the local
# server is not running, so it is reported at once.
def test_connect_error_is_retried_only_for_a_remote_host(fake_http: FakeHttp) -> None:
    fake_http.queue(httpx.ConnectError("refused"), OK)
    assert _remote().generate("d", "s") == "ok"
    assert len(fake_http.requests) == 2

    fake_http.queue(httpx.ConnectError("refused"), OK)
    local = OllamaProvider("http://localhost:11434", "m", local_server="Ollama")
    with pytest.raises(ProviderError) as caught:
        local.generate("d", "s")
    assert str(caught.value) == "Ollama is not running on localhost:11434: start it, then try again"
    assert caught.value.transient is True
    assert len(fake_http.requests) == 3


# Without a local server's name (a cloud label on a local proxy or stub), none is named; a
# refused connection to another machine keeps the transport's reason.
def test_refused_without_a_local_server(fake_http: FakeHttp) -> None:
    fake_http.queue(httpx.ConnectError("refused"))
    with pytest.raises(ProviderError) as caught:
        OpenAICompatibleProvider("http://127.0.0.1:8080/v1", "m", label="OpenRouter").generate(
            "d", "s"
        )
    assert str(caught.value) == (
        "OpenRouter: no server is running on 127.0.0.1:8080: start it, then try again"
    )
    assert len(fake_http.requests) == 1

    fake_http.queue(httpx.ConnectError("refused"), httpx.ConnectError("refused"))
    with pytest.raises(ProviderError, match=r"^Ollama request failed: refused$"):
        _remote().generate("d", "s")


# A refused loopback connection names the host and port from the parsed URL alone: never a
# user name or password in it, an IPv6 host bracketed, a URL without a port by its host.
@pytest.mark.parametrize(
    ("url", "where"),
    [
        ("http://127.0.0.1:11434/api/chat", "127.0.0.1:11434"),
        ("http://user:secret@localhost:1234/v1", "localhost:1234"),
        ("http://[::1]:11434", "[::1]:11434"),
        ("http://[::1%25" + "x" * 300 + "]:11434", "[::1]:11434"),
        ("http://localhost/v1", "localhost"),
    ],
)
def test_refused_names_host_and_port(fake_http: FakeHttp, url: str, where: str) -> None:
    fake_http.exc = httpx.ConnectError("refused")
    with pytest.raises(ProviderError) as caught:
        post_json("LM Studio", url, 5, json={}, local_server="LM Studio")
    assert str(caught.value) == f"LM Studio is not running on {where}: start it, then try again"
    assert "secret" not in str(caught.value)


# A TLS error that is not a certificate failure (an https base URL for a server that speaks
# plain HTTP) came from a server that is running: the marker keeps the reason and does not say
# to start it. Still not retried, and still counted as refused.
def test_loopback_tls_error_is_not_a_stopped_server(fake_http: FakeHttp) -> None:
    import ssl

    error = httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number")
    error.__cause__ = ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER] wrong version number")
    fake_http.queue(error, OK)
    with pytest.raises(ProviderError) as caught:
        post_json("Ollama", "https://127.0.0.1:11434/api/chat", 5, json={}, local_server="Ollama")
    assert "is not running" not in str(caught.value)
    assert str(caught.value).startswith("Ollama request failed: ")
    assert "WRONG_VERSION_NUMBER" in str(caught.value)
    assert len(fake_http.calls) == 1


def test_refused_message_without_a_parsable_port() -> None:
    from promptmend.providers.base import refused_message

    assert refused_message("Ollama", "http://localhost:99999", "Ollama") == (
        "Ollama is not running on this computer: start it, then try again"
    )


# A timeout is never retried: the server may still be generating, and billing, the reply.
def test_timeout_is_not_retried(fake_http: FakeHttp) -> None:
    fake_http.queue(httpx.ReadTimeout("slow"), OK)
    with pytest.raises(ProviderError, match=r"^Ollama timed out after 30s$"):
        _remote().generate("d", "s")
    assert len(fake_http.requests) == 1


# A connection that never opens names its own limit and what to check, not a setting that does
# not change it (#528); no retry, and still a timeout in the history. When the whole time is
# over (a limit no longer than the connect limit, or a host whose addresses each took it), the
# timed-out marker is the right one.
@pytest.mark.parametrize(
    ("timeout", "elapsed", "message"),
    [
        (
            30,
            10,
            "Ollama: no connection within 10s: check the network, VPN or proxy, and that the "
            "server is on",
        ),
        (30, 31, "Ollama timed out after 30s: raise it"),
        (10, 0, "Ollama timed out after 10s: raise it"),
    ],
    ids=["connect-limit", "several-addresses", "short-limit"],
)
def test_connect_timeout(
    fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch, timeout: float, elapsed: int, message: str
) -> None:
    clock = itertools.count(step=elapsed)  # so much later at each look
    monkeypatch.setattr(base, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    fake_http.exc = httpx.ConnectTimeout("timed out")
    attempts = AttemptList()
    provider = OllamaProvider(
        "http://x", "m", timeout=timeout, timeout_hint="raise it", observer=attempts
    )
    with pytest.raises(ProviderError) as caught:
        provider.generate("d", "s")
    assert str(caught.value) == message
    assert [a.error_kind for a in attempts] == ["timeout"]


# The timed-out marker ends with the hint make_provider() gives the provider.
@pytest.mark.parametrize(
    "build",
    [
        lambda hint: OllamaProvider("http://x", "m", timeout_hint=hint),
        lambda hint: OpenAICompatibleProvider("http://x/v1", "m", timeout_hint=hint),
        lambda hint: AnthropicProvider("http://x", "m", "k", timeout_hint=hint),
    ],
)
def test_timed_out_ends_with_the_hint(
    fake_http: FakeHttp, build: Callable[[str], Provider]
) -> None:
    fake_http.exc = httpx.ReadTimeout("slow")
    with pytest.raises(ProviderError) as caught:
        build("try again, or raise PROMPT_TIMEOUT_SECONDS").generate("d", "s")
    assert str(caught.value).endswith(
        " timed out after 30s: try again, or raise PROMPT_TIMEOUT_SECONDS"
    )


# An unavailable upstream reported inside a 200 reply is retried; another code is not.
def test_ok_status_with_upstream_error_is_retried(fake_http: FakeHttp) -> None:
    fake_http.queue({"json_data": {"error": {"code": 502, "message": "Upstream down"}}}, OK)
    assert _remote().generate("d", "s") == "ok"
    assert len(fake_http.requests) == 2

    fake_http.queue({"json_data": {"error": {"code": 400, "message": "Bad input"}}}, OK)
    with pytest.raises(ProviderError, match=r"^Ollama returned an error \(code 400\)"):
        _remote().generate("d", "s")
    assert len(fake_http.requests) == 3


# Only one retry: a second failure is reported, as itself.
def test_second_failure_is_reported(fake_http: FakeHttp) -> None:
    fake_http.queue({"status_code": 503}, {"status_code": 502}, OK)
    with pytest.raises(ProviderError, match=r"^Ollama returned HTTP 502") as caught:
        _remote().generate("d", "s")
    assert caught.value.transient is True
    assert len(fake_http.requests) == 2


# The retry shares the call's time limit: none is made without a second of it left, and a
# retry gets only what is left.
def test_retry_fits_the_time_limit(fake_http: FakeHttp) -> None:
    fake_http.queue({"status_code": 503})
    with pytest.raises(ProviderError, match=r"^Ollama returned HTTP 503"):
        _remote(timeout=1.5).generate("d", "s")
    assert len(fake_http.requests) == 1

    fake_http.queue({"status_code": 503}, OK)
    assert _remote(timeout=30).generate("d", "s") == "ok"
    first, second = (kwargs["timeout"] for kwargs in fake_http.client_kwargs[1:])
    assert first == httpx.Timeout(30, connect=10)
    # The wait comes off the budget; Windows' coarse clock may see no other time pass, and
    # adding back the observer's time (#87) can leave a float rounding error.
    assert second.read <= 29 + 1e-6


@contextmanager
def _trickle_server(interval: float, chunks: int) -> Iterator[str]:
    """A loopback server that sends a newline every ``interval`` seconds, ``chunks`` times,
    and only then the JSON reply: httpx's read timer restarts with every newline."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            try:
                for _ in range(chunks):
                    self.wfile.write(b"\n")
                    self.wfile.flush()
                    time.sleep(interval)
                self.wfile.write(json.dumps(_ollama_body("late")).encode())
            except OSError:  # the client gave up
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


# The time limit holds even when the server keeps the connection alive with a byte now and
# then: the call ends within one gap between bytes of the limit, not when the server is done.
def test_trickling_server_hits_the_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("HTTP_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    with _trickle_server(interval=0.2, chunks=25) as url:
        started = time.monotonic()
        with pytest.raises(ProviderError, match=r"^Ollama timed out after 1s") as caught:
            OllamaProvider(url, "m", timeout=1).generate("d", "s")
        elapsed = time.monotonic() - started
    assert caught.value.transient is True
    assert elapsed < 2


# #368: urlsplit() raises on an unclosed bracket; Settings refuses it, and a URL that got past
# it anyway is not this machine rather than a traceback.
@pytest.mark.parametrize("url", ["http://[::1", "http://[::1/api/chat", "http://[nope]/v1"])
def test_is_loopback_on_a_malformed_url(url: str) -> None:
    assert is_loopback(url) is False
