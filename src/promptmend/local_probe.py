"""Whether a local model server answers, and which models an Ollama has: one short GET to a
loopback Ollama or LM Studio, for doctor, setup and the interface only, never on the trigger
path (tests/test_trigger_contract.py). Nothing is sent but the request line; any HTTP answer,
an error status included, means the server is there."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .providers.base import is_loopback

if TYPE_CHECKING:
    import httpx

# Seconds per phase. A loopback server answers at once. Where nothing listens, macOS and Linux
# refuse at once, but Windows retries a refused connect for about 2 s, so there a probe of
# 127.0.0.1 waits out this timeout and one of localhost (::1 first) twice (#365).
TIMEOUT = 0.5


def ask(url: str) -> tuple[bool | None, list[str] | None]:
    """Whether something answers at ``url`` (None when it is not on this machine, which is
    never asked: doctor does not reach out to another host), and the names in Ollama's list
    (None for any other answer). A server too slow to answer in time is there."""
    if not is_loopback(url):
        return None, None
    import httpx

    try:
        response = _get(url)
    except Exception as exc:
        return isinstance(exc, httpx.ReadTimeout), None
    try:
        return True, [str(model["name"]) for model in response.json()["models"]]
    except Exception:  # LM Studio's list, an error page, …
        return True, None


def full_name(model: str) -> str:
    """``model`` as Ollama compares names: in lower case, with `latest` for a missing tag and
    without its own registry's prefix, a pinned digest or the `local` source."""
    name = model.strip().lower().partition("@")[0].removesuffix(":local")
    name = name.removeprefix("registry.ollama.ai/").removeprefix("library/")
    return name if ":" in name.rpartition("/")[2] else f"{name}:latest"


def _get(url: str) -> httpx.Response:
    import httpx

    from .tls import verify

    # Its own transport, as post_json gives a loopback URL: no env or system proxy. An https
    # URL is checked against the OS trust store, as post_json checks it (#314).
    transport = httpx.HTTPTransport(verify=verify(url))
    with httpx.Client(transport=transport, timeout=TIMEOUT) as client:
        return client.get(url)
