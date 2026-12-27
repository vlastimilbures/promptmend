from __future__ import annotations

import ipaddress
import json as jsonlib
import math
import re
import time
from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlsplit

from ..redaction import safe_repr, scan
from .usage import (
    ERROR_BODY,
    ERROR_INVALID_HEADER,
    ERROR_INVALID_JSON,
    ERROR_INVALID_URL,
    ERROR_NON_2XX,
    ERROR_REFUSED,
    ERROR_TIMEOUT,
    ERROR_TRANSPORT,
    ERROR_UNEXPECTED,
    Meter,
    UsageObserver,
    UsageParser,
)

if TYPE_CHECKING:
    import ssl

    import httpx


class ProviderError(RuntimeError):
    """Raised when a provider cannot produce a result.

    ``status`` is the HTTP status, or the code of an error reported inside a 200 response,
    when there is one. ``transient`` marks a failure the same call may not hit again: a
    timeout, a dropped connection, a rate limit or an unavailable provider.
    """

    def __init__(self, message: str, *, status: int | None = None, transient: bool = False):
        super().__init__(message)
        self.status = status
        self.transient = transient


class Provider(Protocol):
    def generate(self, prompt: str, system_prompt: str) -> str: ...


def chat_messages(system_prompt: str, prompt: str) -> list[dict[str, str]]:
    """System + user message list shared by the Ollama and OpenAI-compatible chat APIs."""
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]


def is_loopback(url: str) -> bool:
    """Whether the URL's host is this machine: localhost, 127.0.0.0/8 or ::1."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:  # a malformed URL such as http://[::1 (#368) is not this machine
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# Statuses the same call may not hit again; 529 is Anthropic's "overloaded".
TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504, 529})
# What the user can do about a status, shown before the provider's own reason.
_HINTS = {
    400: "bad request (check the model and settings)",
    401: "check the API key",
    402: "out of credits",
    403: "access denied",
    404: "not found (check the model and base URL)",
    429: "rate limited, try again shortly",
}
# The provider's reason is pasted into the user's editor, so it is kept to one short line.
SERVER_MESSAGE_MAX = 160


def error_detail(body: object) -> str:
    """The provider's own reason for an error, cleaned to one short printable line.

    Reads {"error": {"message": ...}} (OpenAI, OpenRouter, Anthropic) or {"error": "..."}
    (Ollama). Returns "" when there is none, or when it matches a sensitive pattern: some
    providers quote part of the rejected API key.
    """
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    if not isinstance(message, str):
        return ""
    return _one_line(message, SERVER_MESSAGE_MAX)


def _one_line(message: str, limit: int) -> str:
    """``message`` as one short printable line of at most ``limit`` characters, or "" when it
    matches a sensitive pattern."""
    # Bounded before the scan, which then sees everything that could be shown.
    words = " ".join(message[: limit * 4].split())
    # Drops control, bidi, zero-width and tag characters (Unicode "Other"/"Separator").
    text = "".join(char for char in words if char.isprintable())
    if scan(text):
        return ""
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def http_error(label: str, status: int, body: object) -> ProviderError:
    """A non-2xx response as a ProviderError: the status, a hint and the provider's reason."""
    hint = _HINTS.get(status) or ("provider unavailable, try again" if status >= 500 else "")
    detail = "; ".join(part for part in (hint, error_detail(body)) if part)
    return ProviderError(
        f"{label} returned HTTP {status}" + (f": {detail}" if detail else ""),
        status=status,
        transient=status in TRANSIENT_STATUSES,
    )


def body_error(label: str, body: object) -> ProviderError | None:
    """An error object inside a 200 response, or None. OpenRouter reports an error raised
    after generation started this way, at the top level or inside the choice."""
    error = body.get("error") if isinstance(body, dict) else None
    if not error:
        return None
    code = error.get("code") if isinstance(error, dict) else None
    status = code if isinstance(code, int) and not isinstance(code, bool) else None
    where = f" (code {status})" if status is not None else ""
    return ProviderError(
        f"{label} returned an error{where}: {error_detail(body) or 'no details'}",
        status=status,
        transient=status in TRANSIENT_STATUSES,
    )


# Failures retried once: a rate limit or an unavailable upstream, which a pinned endpoint
# (OPENROUTER_PRO_ENDPOINT) cannot route around. 500 is not: it is usually the request itself.
RETRY_STATUSES = frozenset({429, 502, 503, 504, 529})
# Wait before the retry, unless the server's Retry-After says otherwise.
RETRY_DELAY = 1.0
# A server asking for a longer wait is not retried: Espanso is blocked while the CLI waits.
RETRY_AFTER_MAX = 3.0
# The retry needs at least this much of the time limit left.
MIN_RETRY_BUDGET = 1.0
# A host that does not accept the connection within this many seconds is not going to.
CONNECT_TIMEOUT_MAX = 10.0
# Patched by the tests, so a retry does not wait.
_sleep = time.sleep


class _Retry(Exception):
    """A failed attempt that may succeed if repeated after ``delay`` seconds."""

    def __init__(self, error: ProviderError, delay: float = RETRY_DELAY):
        super().__init__(str(error))
        self.error = error
        self.delay = delay


def _retry_delay(retry_after: str | None) -> float | None:
    """Seconds to wait before retrying, or None when the server asks for longer than
    RETRY_AFTER_MAX or gives a date: a sooner retry would only be refused again."""
    if retry_after is None:
        return RETRY_DELAY
    try:
        seconds = float(retry_after)
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds > RETRY_AFTER_MAX:
        return None
    return max(seconds, 0.0)


def _encode_headers(label: str, headers: Mapping[str, str] | None) -> httpx.Headers:
    # httpx is imported only once a request is made: every trigger starts a fresh process,
    # and httpx is the largest import on its path.
    import httpx

    try:
        # httpx encodes header values as ASCII; a key pasted with a smart quote or an accented
        # letter fails here, before anything is sent. The error quotes the key, so it is dropped.
        return httpx.Headers(headers)
    except UnicodeEncodeError:
        raise ProviderError(
            f"{label} request failed: invalid header value (check the API key)"
        ) from None


def post_json(
    label: str,
    url: str,
    timeout: float,
    *,
    json: object = None,
    headers: Mapping[str, str] | None = None,
    meter: Meter | None = None,
    timeout_hint: str = "",
    local_server: str = "",
) -> dict[str, object]:
    """POST and return the parsed JSON body; every failure is a ProviderError.

    ``timeout`` bounds the whole call, retry included. A rate limit (429), an unavailable
    upstream (502/503/504/529, or such an error inside a 200 reply) or a refused connection
    to another machine is tried once more when at least MIN_RETRY_BUDGET seconds remain. A
    timeout is never retried: the server may still be generating, and billing, the first reply.

    A loopback URL is reached directly, ignoring HTTP(S)_PROXY/ALL_PROXY and the
    macOS/Windows system proxy: a call to this machine has no reason to go anywhere else.
    httpx applies those only to a client without its own transport, so giving it one keeps
    the rest of the environment (SSL_CERT_FILE for a local https server) in effect. Other
    URLs keep using the proxy, which corporate networks need.

    An https certificate is checked against the operating system's trust store unless
    SSL_CERT_FILE or SSL_CERT_DIR names a bundle (tls.verify(), #314); never unverified.

    With a ``meter``, every attempt, failed ones included, reports one AttemptUsage to its
    observer before this returns or raises, so usage the API charged for is kept even when
    the caller then fails to finalise the content. The observer's own time is not charged
    to ``timeout``, so a slow observer cannot cost the call its retry.

    ``timeout`` is checked only as httpx's per-operation timers and each arriving chunk allow:
    name resolution, system proxy discovery or a server that trickles its headers a byte at a
    time are not bounded here. The hard deadline is improve's watchdog (trigger.Watchdog),
    which ends the process with this module's timed-out marker shortly after the limit.

    ``timeout_hint`` is the next step the timed-out marker ends with, and ``local_server``
    the local server a refused loopback connection names (timed_out_message(),
    refused_message()); make_provider() decides both.
    """
    encoded = _encode_headers(label, headers)
    call = _Call(label, url, timeout, json, encoded, meter, timeout_hint, local_server)
    deadline = time.monotonic() + timeout
    first = _Outcome(1)
    try:
        return _attempt(call, timeout, first)
    except _Retry as retry:
        budget = deadline + first.observer_seconds - time.monotonic() - retry.delay
        if budget < MIN_RETRY_BUDGET:
            raise retry.error from retry.error.__cause__
        _sleep(retry.delay)
    try:
        return _attempt(call, budget, _Outcome(2))
    except _Retry as retry:
        raise retry.error from retry.error.__cause__


@dataclass(frozen=True, repr=False)
class _Call:
    """What both attempts of one post_json() call share: its arguments, the headers encoded.
    No repr: the headers hold the API key and the body the draft."""

    label: str
    url: str
    timeout: float
    json: object
    headers: httpx.Headers
    meter: Meter | None
    timeout_hint: str
    local_server: str


class _Outcome:
    """What one attempt saw, filled in by _exchange() as it goes, for the usage record, and
    how long the observer then took with it."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.status: int | None = None
        self.error_kind: str | None = None
        self.body: object = None
        self.observer_seconds = 0.0


def _attempt(call: _Call, budget: float, outcome: _Outcome) -> dict[str, object]:
    """One request, reported to the call's meter (if any) however it ends."""
    meter, loopback = call.meter, is_loopback(call.url)
    if meter is not None:
        meter.begin(loopback=loopback, attempt=outcome.number)
    started = time.monotonic()
    try:
        return _exchange(call, budget, outcome)
    except BaseException:
        outcome.error_kind = outcome.error_kind or ERROR_UNEXPECTED
        raise
    finally:
        if meter is not None:
            ended = time.monotonic()
            meter.record(
                loopback=loopback,
                attempt=outcome.number,
                status=outcome.status,
                error_kind=outcome.error_kind,
                body=outcome.body,
                latency=ended - started,
            )
            outcome.observer_seconds = time.monotonic() - ended


def timed_out_message(label: str, timeout: float, hint: str = "", detail: str = "") -> str:
    """How a call that ran out of time is worded, by _exchange() and by improve's watchdog:
    ``detail`` (the watchdog's time spent loading the settings) follows the limit, and the
    next step ``hint`` (factory.timeout_hint()) comes last."""
    return f"{label} timed out after {timeout}s{detail}" + (f": {hint}" if hint else "")


def _host_port(url: str) -> str:
    """``host:port`` of ``url`` for a marker, from the parsed host and port alone (the netloc
    may hold a user name and password); an IPv6 host is bracketed, without its zone id, and a
    URL without a port shows its host alone."""
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").partition("%")[0], parts.port
    except ValueError:
        return ""
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{port}" if port is not None else host


def refused_message(label: str, url: str, local_server: str = "") -> str:
    """A loopback server that refused the connection: nothing runs there. ``local_server``
    names the local server the URL is for (Ollama, LM Studio); empty, as for a cloud API's
    label on a local proxy or stub, it names no server it cannot know."""
    where = _host_port(url) or "this computer"
    if local_server:
        return f"{local_server} is not running on {where}: start it, then try again"
    return f"{label}: no server is running on {where}: start it, then try again"


def _reason(text: str, limit: int) -> str:
    """A transport error's text, which can quote what the peer sent (a garbage status line, a
    certificate name), as _one_line() makes it and without brackets, so it cannot close the
    marker or fake another one."""
    return _one_line(text.replace("[", " ").replace("]", " "), limit)


def _failed(label: str, exc: BaseException) -> str:
    reason = _reason(str(exc), SERVER_MESSAGE_MAX)
    return f"{label} request failed" + (f": {reason}" if reason else "")


# The longest certificate-failure reason a marker repeats: the OS words it, partly from what
# the server's certificate says, so it is kept short and stripped like a server message.
TLS_REASON_MAX = 80


def _cause[E: BaseException](exc: BaseException, kind: type[E]) -> E | None:
    """The first ``kind`` in ``exc``'s chain of causes, ``exc`` itself included."""
    seen: set[int] = set()
    cause: BaseException | None = exc
    while cause is not None and id(cause) not in seen:
        if isinstance(cause, kind):
            return cause
        seen.add(id(cause))
        cause = cause.__cause__ or cause.__context__
    return None


def tls_message(label: str, error: ssl.SSLCertVerificationError) -> str:
    """A certificate failure in our own words, with at most the reason (OpenSSL's
    ``verify_message``, else truststore's single argument) as one short, printable, scanned
    line without brackets, so a hostile certificate name cannot shape the marker."""
    reason = getattr(error, "verify_message", None)
    if not isinstance(reason, str) or not reason:
        reason = next((arg for arg in error.args if isinstance(arg, str)), "")
    reason = _reason(reason, TLS_REASON_MAX)
    return (
        f"{label}: the server's certificate is not trusted by this computer "
        f"(TLS verification failed{': ' + reason if reason else ''}); see `promptmend doctor`"
    )


def _exchange(call: _Call, budget: float, outcome: _Outcome) -> dict[str, object]:
    """One request, given ``budget`` seconds in total. httpx's own timeouts apply to each
    network operation, and its read timer restarts with every chunk, so a server that
    trickles bytes is cut off here once the budget is spent."""
    import httpx

    from ..tls import ca_variable, verify

    label, url = call.label, call.url
    trust, loopback = verify(url), is_loopback(url)
    limits = httpx.Timeout(budget, connect=min(budget, CONNECT_TIMEOUT_MAX))
    stop_at = time.monotonic() + budget
    timed_out = ProviderError(
        timed_out_message(label, call.timeout, call.timeout_hint), transient=True
    )
    content = bytearray()
    try:
        transport = httpx.HTTPTransport(verify=trust) if loopback else None
        # httpx reads the proxy settings here, and only for a URL that is not loopback. Its
        # errors quote parts of the proxy URL, which can hold a password.
        client = httpx.Client(timeout=limits, transport=transport, verify=trust)
    except (ImportError, ValueError, httpx.InvalidURL) as exc:
        if isinstance(exc, ImportError) and exc.name:
            raise  # a module that does not load: a broken install, not httpx's SOCKS error
        outcome.error_kind = ERROR_INVALID_URL
        raise ProviderError(
            f"{label}: the proxy settings cannot be used: HTTPS_PROXY, HTTP_PROXY, ALL_PROXY or "
            "the system proxy must be an http:// or https:// address (no SOCKS), and NO_PROXY a "
            "list of hosts"
        ) from None
    except OSError:  # an ssl.SSLError too: the CA bundle, which httpx loads here
        variable = ca_variable()
        if variable is None:
            raise
        outcome.error_kind = ERROR_TRANSPORT
        # The path is not shown: it can name a user's folders.
        raise ProviderError(
            f"{label}: {variable} does not name a usable CA bundle: correct it or unset it"
        ) from None
    try:
        with (
            client,
            client.stream("POST", url, json=call.json, headers=call.headers) as response,
        ):
            outcome.status = response.status_code
            for chunk in response.iter_bytes():
                content += chunk
                if time.monotonic() > stop_at:
                    outcome.error_kind = ERROR_TIMEOUT
                    raise timed_out
    except httpx.TimeoutException as exc:
        outcome.error_kind = ERROR_TIMEOUT
        # A host with several addresses gets the connect limit for each, so the whole time can
        # be over here too.
        in_time = budget > CONNECT_TIMEOUT_MAX and time.monotonic() < stop_at
        if isinstance(exc, httpx.ConnectTimeout) and in_time:
            raise ProviderError(
                f"{label}: no connection within {CONNECT_TIMEOUT_MAX:g}s: check the network, VPN "
                "or proxy, and that the server is on",
                transient=True,
            ) from exc
        raise timed_out from exc
    except httpx.InvalidURL as exc:
        outcome.error_kind = ERROR_INVALID_URL
        raise ProviderError(f"{label} base URL invalid: {safe_repr(str(exc))}") from exc
    except httpx.LocalProtocolError as exc:
        # Raised for a header value with characters HTTP forbids; its message quotes the
        # value, which is the API key, so it is not repeated.
        outcome.error_kind = ERROR_INVALID_HEADER
        raise ProviderError(
            f"{label} request failed: invalid header value (check the API key)"
        ) from exc
    except httpx.ConnectError as exc:
        outcome.error_kind = ERROR_REFUSED
        import ssl  # httpx has loaded it already

        # An untrusted or self-signed certificate, or a hostname mismatch. Any other TLS error,
        # such as a handshake the network dropped, may pass on a second try.
        tls = _cause(exc, ssl.SSLCertVerificationError)
        if tls is not None:
            message = tls_message(label, tls)
        elif loopback and _cause(exc, ssl.SSLError) is None:  # a TLS error: a server answered
            message = refused_message(label, url, call.local_server)
        else:
            message = _failed(label, exc)
        refused = ProviderError(message, transient=tls is None)
        refused.__cause__ = exc  # kept when post_json re-raises it after the retry
        # A local server that refuses the connection is not running, and a certificate
        # failure fails the same way again: a second try a second later only delays the marker.
        if loopback or tls is not None:
            raise refused from exc
        raise _Retry(refused) from exc
    except httpx.HTTPError as exc:
        outcome.error_kind = ERROR_TRANSPORT
        raise ProviderError(_failed(label, exc)) from exc

    try:
        body: object = jsonlib.loads(content)
    except ValueError:
        body = None
    outcome.body = body
    if not response.is_success:
        outcome.error_kind = ERROR_NON_2XX
        error = http_error(label, response.status_code, body)
        delay = _retry_delay(response.headers.get("retry-after"))
        if response.status_code in RETRY_STATUSES and delay is not None:
            raise _Retry(error, delay)
        raise error
    if body is None:
        outcome.error_kind = ERROR_INVALID_JSON
        raise ProviderError(f"{label} returned invalid JSON")
    if failure := body_error(label, body):
        outcome.error_kind = ERROR_BODY
        if failure.status in RETRY_STATUSES:
            raise _Retry(failure)
        raise failure
    return body  # type: ignore[return-value]


# Models such as the qwen3 family open a reply with their reasoning; a later <think> is part
# of the answer (a prompt about reasoning tags), so only a leading block is reasoning. The lazy
# match ends at the first closing tag, or runs to the end of a block the model never closed
# (cut off at the token cap). A leading stray closing tag is matched on its own.
_LEADING_THINK = re.compile(
    r"\A\s*(?:<think>.*?(?:</think>|\Z)|</think>)", re.DOTALL | re.IGNORECASE
)


def strip_thinking(text: str) -> str:
    """Remove the reasoning a model such as the qwen3 family emits before its answer.

    Strips leading <think>...</think> blocks, a leading block left open when a response is
    truncated (dropped to the end), and a leading stray closing tag. A <think> later in the
    text is answer text and is kept. Leading and trailing whitespace is normalized.
    """
    while match := _LEADING_THINK.match(text):
        text = text[match.end() :]
    return text.strip()


# Appended to a rewrite the model stopped at its output cap, so a cut-off prompt is never
# pasted as if it were complete. Provider-neutral: the cap is not always one --max-tokens sets.
TRUNCATED_NOTE = "\n\n[promptmend: the reply hit the model's output limit and is cut off]"
# Appended to a rewrite a content filter or a refusal stopped.
FILTERED_NOTE = (
    "\n\n[promptmend: the model stopped early ({reason}); the rewrite may be incomplete]"
)
# Appended by pipeline.rewrite() to a complete reply that lacks a tag of its profile's template.
TEMPLATE_NOTE = "\n\n[promptmend: the reply does not follow the template; check it before use]"
_STOP_NOTE = re.compile(
    f"(?:{re.escape(TRUNCATED_NOTE)}|{re.escape(TEMPLATE_NOTE)}"
    f"|{re.escape(FILTERED_NOTE).replace(re.escape('{reason}'), '[a-z_]+')})\\Z"
)


def split_stop_note(result: str) -> tuple[str, str]:
    """(rewrite, note) for a result that may end with one of the notes above; note is ""
    when there is none, else the bare marker. The CLI and the bench both split with it."""
    match = _STOP_NOTE.search(result)
    if match is None:
        return result, ""
    return result[: match.start()], match.group().lstrip("\n")


# Stop reasons (OpenRouter finish_reason, Anthropic stop_reason, Ollama done_reason) for a
# reply that did not end normally.
_CONTEXT_FULL = "model_context_window_exceeded"
_TRUNCATING = frozenset({"length", "max_tokens", _CONTEXT_FULL})
_FAILED = frozenset({"error"})
_FILTERED = frozenset({"content_filter", "refusal"})


def finalize_content(
    content: object, label: str, *, stop_reason: object = None, cap_hint: str = ""
) -> str:
    """Validate a provider's raw response content, strip <think> blocks, require non-empty text.

    ``stop_reason`` is the provider's raw reason for ending the reply:
    - "error": generation failed part way, so no partial text is pasted.
    - "length"/"max_tokens": the token cap. With no text, a reasoning model spent the whole
      budget thinking, which only a bigger cap fixes; otherwise TRUNCATED_NOTE is appended.
      ``cap_hint`` (factory.cap_hint()) names what to raise: the cap setting this call
      used, or --max-tokens when this call passed it; empty when nothing capped it.
    - "model_context_window_exceeded": the draft and the reply filled the model's context
      window. As for the token cap, but a bigger cap would not help, so no ``cap_hint``.
    - "content_filter"/"refusal": with no text the request was declined; otherwise
      FILTERED_NOTE is appended.
    """
    reason = stop_reason if isinstance(stop_reason, str) else None
    if reason in _FAILED:
        raise ProviderError(f"{label} stopped with an error before finishing", transient=True)
    result = strip_thinking(content) if isinstance(content, str) else ""
    if reason == _CONTEXT_FULL and not result:
        raise ProviderError(
            f"{label} filled the model's context window before writing any text; "
            "shorten the draft or use another model"
        )
    if reason in _TRUNCATING and not result:
        hint = f"; {cap_hint}" if cap_hint else ""
        raise ProviderError(f"{label} used its whole output limit before writing any text{hint}")
    if reason in _FILTERED and not result:
        raise ProviderError(f"{label} declined the request ({reason})")
    if not isinstance(content, str):
        raise ProviderError(f"{label} returned no text content")
    if not result:
        raise ProviderError(f"{label} returned empty content")
    if reason in _TRUNCATING:
        return result + TRUNCATED_NOTE
    if reason in _FILTERED:
        return result + FILTERED_NOTE.format(reason=reason)
    return result


@dataclass
class HttpProvider:
    """What the three wire formats share: where a call goes, its limits, and what its usage
    records and failure markers say. make_provider() fills it from the registry spec and the
    call's settings."""

    base_url: str
    model: str
    _: KW_ONLY
    timeout: float = 30
    temperature: float | None = None
    # Receives one AttemptUsage per HTTP attempt; see providers/usage.py. ``local`` says the
    # model runs on this machine (loopback, not a cloud model), so it has no cost to report.
    observer: UsageObserver | None = field(default=None, repr=False, compare=False)
    local: bool = False
    # The provider in each usage record and how messages name it.
    name: str
    label: str
    # The next steps its failure markers name (factory.timeout_hint(), cap_hint());
    # ``local_server`` names a local server such as Ollama for a refused loopback connection.
    # Empty names none.
    timeout_hint: str = ""
    cap_hint: str = ""
    local_server: str = ""

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")

    def _post(
        self,
        path: str,
        payload: object,
        parse: UsageParser,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        meter = None
        if self.observer is not None:
            meter = Meter(self.observer, self.name, self.model, parse, self.local)
        return post_json(
            self.label,
            self.base_url + path,
            self.timeout,
            json=payload,
            headers=headers,
            meter=meter,
            timeout_hint=self.timeout_hint,
            local_server=self.local_server,
        )
