"""try_run.run(), the Try tab's run without the interface (#408): a stub run (placeholder key,
gated as the real settings would be, nothing recorded) and a real run answered by fake_http
(recorded as a direct improve call from -try-, after the outcome was shown). No Textual app,
no network, no clipboard."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Iterator
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from promptmend import pipeline, smoke, try_run
from promptmend.config import ConfigLayers, Settings
from promptmend.providers.usage import AttemptUsage
from promptmend.try_run import Outcome, usage_line

if TYPE_CHECKING:
    from conftest import FakeHttp, HistoryRows

pytestmark = pytest.mark.usefixtures("clipboard_untouched")

# Built at runtime, so no key-shaped literal lands in the repo (gitleaks).
KEY = "sk-or-v1-" + "cd34" * 16
REAL_KEY = "-".join(("test", "key"))
DRAFT = "Write a short plan for the quarterly report review."
KEY_DRAFT = f"Use the key {KEY} to call the API."
REPLY = {
    "id": "gen-abc123",
    "model": "google/gemini-3.5-flash-lite",
    "choices": [{"message": {"content": "A better prompt."}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 120, "completion_tokens": 30, "cost": 0.0012},
}


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """For stub runs: any request to a host other than 127.0.0.1 fails the test."""
    requests: list[httpx.Request] = []
    real_send = httpx.Client.send

    def send(client: httpx.Client, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        assert request.url.host == "127.0.0.1", f"a stub run reached {request.url}"
        requests.append(request)
        return real_send(client, request, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", send)
    return requests


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", REAL_KEY)


def settings(provider: str = "openrouter") -> Settings:
    return ConfigLayers.resolve().settings().for_call("standard", provider=provider)


def test_stub_run_uses_the_placeholder_key_and_records_nothing(
    cloud: None, template_check: None, sent: list[httpx.Request], history_rows: HistoryRows
) -> None:
    shown: list[Outcome] = []
    outcome = try_run.run(DRAFT, "openrouter", None, settings(), stub=True, show=shown.append)
    assert shown == [outcome]
    assert (outcome.text, outcome.error, outcome.requests) == (smoke.REPLY, False, 1)
    assert outcome.recorded is False
    assert "cost not applicable (dry run)" in outcome.usage
    (request,) = sent
    assert request.headers["authorization"] == f"Bearer {smoke.PLACEHOLDER_KEY}"
    assert REAL_KEY not in request.headers["authorization"]
    assert history_rows("operations") == []


def test_stub_run_gate_blocks_before_the_stub_is_called(
    cloud: None, sent: list[httpx.Request]
) -> None:
    outcome = try_run.run(KEY_DRAFT, "openrouter", None, settings(), stub=True)
    assert outcome.error
    assert outcome.text.startswith("[promptmend: ")
    assert outcome.requests == 0
    assert "no request was sent" in outcome.usage
    assert sent == []


def test_stub_run_is_refused_under_local_only(
    monkeypatch: pytest.MonkeyPatch, sent: list[httpx.Request]
) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")
    outcome = try_run.run(DRAFT, "openrouter", None, settings(), stub=True)
    assert outcome.error
    assert outcome.text.startswith("[promptmend: PROMPT_LOCAL_ONLY=true")
    assert outcome.requests == 0
    assert sent == []


@pytest.mark.parametrize("provider", ["ollama", "anthropic", "lmstudio"])
def test_stub_run_with_each_provider_shape(provider: str, sent: list[httpx.Request]) -> None:
    outcome = try_run.run(DRAFT, provider, "general", settings(provider), stub=True)
    assert (outcome.text, outcome.requests, len(sent)) == (smoke.REPLY, 1, 1)


@pytest.mark.parametrize(
    ("name", "value", "model"),
    [
        ("OLLAMA_BASE_URL", "https://ollama.example.com", "qwen3:8b"),
        ("OLLAMA_BASE_URL", "http://localhost:11434", "gpt-oss:120b-cloud"),
    ],
)
def test_a_stub_run_is_gated_as_the_real_call_would_be(
    name: str,
    value: str,
    model: str,
    sent: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A remote Ollama (or a cloud model) is gated for real; the stub run is too, though the
    stub settings point it at 127.0.0.1."""
    monkeypatch.setenv(name, value)
    monkeypatch.setenv("OLLAMA_MODEL", model)
    outcome = try_run.run(KEY_DRAFT, "ollama", None, settings("ollama"), stub=True)
    assert outcome.text.startswith("[promptmend: ")
    assert outcome.requests == 0
    assert sent == []


def test_a_local_stub_run_stays_ungated(sent: list[httpx.Request]) -> None:
    """A loopback Ollama is not gated for real (without PROMPT_GATE_LOCAL), nor for the stub:
    even a draft with a key goes through."""
    outcome = try_run.run(KEY_DRAFT, "ollama", None, settings("ollama"), stub=True)
    assert outcome.text == smoke.REPLY
    assert len(sent) == 1


@pytest.mark.parametrize(
    ("provider", "name", "value"),
    [
        ("openrouter", "OPENROUTER_BASE_URL", "http://relay.example/api/v1"),
        ("anthropic", "ANTHROPIC_BASE_URL", "http://relay.example"),
    ],
)
def test_a_stub_run_checks_the_real_base_url(
    provider: str,
    name: str,
    value: str,
    sent: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real call would be refused (plain http to a cloud URL), so the stub run is too."""
    monkeypatch.setenv(name, value)
    outcome = try_run.run(DRAFT, provider, None, settings(provider), stub=True)
    assert outcome.text == f"[promptmend: {name} must be an https:// URL]"
    assert outcome.requests == 0
    assert sent == []


def test_stub_latency_times_the_call_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stub's shutdown is not in the usage line's time.

    Timed against the stub's own block, not a fixed bound: the call runs inside it, so its
    time is at most the block's (a slow runner makes both longer alike, #355). Counting the
    0.6 s stop would put it at least 600 ms over."""
    real_server = smoke.stub_server
    block: list[float] = []

    @contextlib.contextmanager
    def slow_stop() -> Iterator[Any]:
        with real_server() as stub:
            block.append(time.monotonic())  # before the call starts
            try:
                yield stub
            finally:
                block.append(time.monotonic())  # the stop starts
            time.sleep(0.6)

    monkeypatch.setattr(smoke, "stub_server", slow_stop)
    usage = try_run.run(DRAFT, "openrouter", None, settings(), stub=True).usage
    entered, stopping = block
    # Both clocks are monotonic, so the reading order holds; +1 for the usage line's rounding.
    assert usage.startswith(f"{try_run.DRY_RUN_NOTE} · ")
    latency = usage.removeprefix(f"{try_run.DRY_RUN_NOTE} · ").split(" ms")[0]
    assert int(latency) <= (stopping - entered) * 1000 + 1


@pytest.mark.parametrize(
    ("draft", "words"),
    [
        ("", "Input is empty"),
        ("  \n ", "Input is empty"),
        (
            "x" * (pipeline.MAX_DRAFT_CHARS + 1),
            f"Input is too long (over {pipeline.MAX_DRAFT_CHARS} chars)",
        ),
    ],
    # Short ids: pytest puts the test id in PYTEST_CURRENT_TEST, and Windows caps an
    # environment variable at 32767 characters.
    ids=["empty", "blank", "too-long"],
)
def test_empty_or_too_long_draft(draft: str, words: str, sent: list[httpx.Request]) -> None:
    outcome = try_run.run(draft, "ollama", None, settings("ollama"), stub=True)
    assert (outcome.text, outcome.requests) == (f"[promptmend: {words}]", 0)
    assert sent == []


def test_real_run_is_shown_then_recorded(
    cloud: None, fake_http: FakeHttp, history_rows: HistoryRows
) -> None:
    fake_http.reply(REPLY)
    rows_when_shown: list[int] = []
    outcome = try_run.run(
        DRAFT,
        "openrouter",
        "general",
        settings(),
        stub=False,
        show=lambda _: rows_when_shown.append(len(history_rows("operations"))),
    )
    assert rows_when_shown == [0]
    assert (outcome.text, outcome.error, outcome.requests, outcome.recorded) == (
        "A better prompt.",
        False,
        1,
        True,
    )
    assert "tokens in 120, out 30 · cost 0.0012 credits reported" in outcome.usage
    (op,) = history_rows("operations")
    assert (op["origin"], op["trigger_id"], op["kind"], op["outcome"], op["profile_id"]) == (
        "direct",
        "-try-",
        "improve",
        "ok",
        "general",
    )


def test_a_failing_real_run_is_still_recorded(
    cloud: None, fake_http: FakeHttp, history_rows: HistoryRows
) -> None:
    fake_http.reply({"error": {"message": "no credit"}}, status_code=402)
    outcome = try_run.run(DRAFT, "openrouter", None, settings(), stub=False)
    assert outcome.error
    assert outcome.text.startswith("[promptmend: ")
    assert outcome.recorded
    assert "cost unknown" in outcome.usage
    (op,) = history_rows("operations")
    assert (op["origin"], op["outcome"]) == ("direct", "error_marker")


def test_a_real_run_is_recorded_when_showing_it_fails(
    cloud: None, fake_http: FakeHttp, history_rows: HistoryRows
) -> None:
    fake_http.reply(REPLY)

    def lost(_: Outcome) -> None:
        raise RuntimeError("the app went away")

    with pytest.raises(RuntimeError, match="the app went away"):
        try_run.run(DRAFT, "openrouter", None, settings(), stub=False, show=lost)
    (op,) = history_rows("operations")
    assert (op["outcome"], op["profile_id"]) == ("ok", "default")
    assert op["latency_ms"] is not None


def test_real_run_with_history_off_records_nothing(
    cloud: None,
    fake_http: FakeHttp,
    history_rows: HistoryRows,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROMPT_HISTORY", "false")
    fake_http.reply(REPLY)
    outcome = try_run.run(DRAFT, "openrouter", None, settings(), stub=False)
    assert not outcome.recorded
    assert history_rows("operations") == []
    # The usage line comes from the attempts even with the history off.
    assert "tokens in 120, out 30" in outcome.usage


def test_usage_line() -> None:
    def attempt(**fields: Any) -> AttemptUsage:
        return AttemptUsage("openrouter", "m", "remote", 1, 200, None, 10.0, **fields)

    assert usage_line([], 3.2, stub=False) == "3 ms · no request was sent"
    reported = attempt(
        cost_state="reported",
        charged_amount=Decimal("0.5"),
        charged_unit="credits",
        input_uncached=10,
        cache_read=5,
        output=3,
    )
    assert usage_line([reported], 12.4, stub=False) == (
        "12 ms · 1 request · tokens in 15, out 3 · cost 0.5 credits reported"
    )
    unknown = attempt()
    assert usage_line([unknown], 1.0, stub=False).endswith(
        "tokens in unknown, out unknown · cost unknown"
    )
    assert usage_line([unknown, reported], 1.0, stub=False).endswith(
        "2 requests · tokens in 15, out 3 · cost 0.5 credits reported (some unknown)"
    )
    local = attempt(cost_state="not_applicable")
    assert usage_line([local], 1.0, stub=False).endswith(
        "cost not applicable (runs on this machine)"
    )
    # A stub run is named for what it is, before anything else on the line (#391).
    assert usage_line([], 3.2, stub=True) == (
        "Dry run (checks the wiring, no rewrite) · 3 ms · no request was sent"
    )
    assert usage_line([unknown], 1.0, stub=True) == (
        "Dry run (checks the wiring, no rewrite) · 1 ms · 1 request · tokens in unknown, "
        "out unknown · cost not applicable (dry run)"
    )


# --- usable(): where the Try tab's "Run against" starts (#391) ------------------------------


def usable(provider: str, environ: dict[str, str]) -> bool:
    return try_run.usable(provider, ConfigLayers.resolve(environ, strict=False).settings())


@pytest.mark.parametrize(
    ("provider", "environ", "expected"),
    [
        ("openrouter", {"OPENROUTER_API_KEY": REAL_KEY}, True),
        ("openrouter", {}, False),
        ("openrouter", {"OPENROUTER_API_KEY": ""}, False),
        # Judged as the call reads it: a blank key is parsed to "", so not set.
        ("openrouter", {"OPENROUTER_API_KEY": "   "}, False),
        # Another provider's key does not make this one usable.
        ("anthropic", {"OPENROUTER_API_KEY": REAL_KEY}, False),
        ("anthropic", {"ANTHROPIC_API_KEY": REAL_KEY}, True),
        # A local provider takes no key.
        ("ollama", {}, True),
        ("lmstudio", {}, True),
        # PROMPT_LOCAL_ONLY refuses a cloud provider, its key set or not, not a local one...
        ("openrouter", {"OPENROUTER_API_KEY": REAL_KEY, "PROMPT_LOCAL_ONLY": "true"}, False),
        ("ollama", {"PROMPT_LOCAL_ONLY": "true"}, True),
        # ...but an Ollama that leaves the machine (a remote URL) too.
        (
            "ollama",
            {"OLLAMA_BASE_URL": "https://ollama.example", "PROMPT_LOCAL_ONLY": "true"},
            False,
        ),
        # ...and an Ollama cloud model, on a loopback URL.
        ("ollama", {"OLLAMA_MODEL": "gpt-oss:120b-cloud", "PROMPT_LOCAL_ONLY": "true"}, False),
        ("no-such-provider", {}, False),
    ],
)
def test_usable(provider: str, environ: dict[str, str], expected: bool) -> None:
    assert usable(provider, environ) is expected


def test_an_empty_key_in_the_environment_beats_a_saved_one(tmp_path: Any) -> None:
    saved = tmp_path / "saved.env"
    saved.write_text(f"OPENROUTER_API_KEY={REAL_KEY}\n", encoding="utf-8")
    assert usable("openrouter", {"PROMPTMEND_ENV": str(saved)})
    assert not usable("openrouter", {"PROMPTMEND_ENV": str(saved), "OPENROUTER_API_KEY": ""})
