"""scripts/e2e_windows.py off Windows: its pure parts, and how one expansion is judged, with a
fake window in Espanso's place. The real run is .github/workflows/e2e-windows.yml."""

import ctypes
import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
import yaml

from promptmend import assets, smoke
from promptmend.prompt_builder import follows_template, system_prompt
from promptmend.providers.base import is_loopback
from promptmend.providers.registry import PROVIDERS
from promptmend.sanitize import clean

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "e2e_windows.py"
if TYPE_CHECKING:
    import e2e_windows as e2e
else:
    _spec = importlib.util.spec_from_file_location("e2e_windows", _SCRIPT)
    assert _spec
    assert _spec.loader
    e2e = importlib.util.module_from_spec(_spec)
    sys.modules["e2e_windows"] = e2e
    _spec.loader.exec_module(e2e)


def test_template_text_is_what_yaml_reads() -> None:
    match = yaml.safe_load(assets.read_match("prompts-template.yml"))["matches"][0]
    wanted = match["replace"].replace("{{persona}}", e2e.PERSONA).rstrip("\n")
    assert e2e.template_text(e2e.PERSONA) == wanted


# The compared texts must come through the CLI unchanged, or a case would fail for its own data.
def test_case_texts_survive_the_cli() -> None:
    texts = (e2e.DRAFT, e2e.PERSONA, e2e.UNICODE_DRAFT, e2e.UNICODE_REPLY)
    assert [clean(text) for text in texts] == list(texts)
    assert follows_template(e2e.UNICODE_REPLY, system_prompt("default", "", {}))


def test_control_match_file() -> None:
    match = yaml.safe_load(e2e.CONTROL_MATCH)["matches"][0]
    assert (match["trigger"], match["replace"]) == (e2e.CONTROL, e2e.CONTROL_REPLY)


def test_child_env_reaches_only_the_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "not the placeholder")
    env = e2e.child_env(1234)
    assert all(is_loopback(env[spec.url_setting]) for spec in PROVIDERS.values())
    assert {env[s.key] for s in PROVIDERS.values() if s.key} == {smoke.PLACEHOLDER_KEY}
    # Left to config.toml, which the environment would outrank.
    assert not {"PROMPT_PERSONA", "PROMPT_OUTPUT", "PROMPTMEND_ENV"} & env.keys()


@pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8, reason="the 64-bit layout")
def test_input_has_the_win32_size() -> None:
    assert ctypes.sizeof(e2e.Input) == 40


@pytest.mark.parametrize(("raw", "count"), [("a\r\nb\r\n", 0), ("a\nb\r\nc\r", 2), ("a", 0)])
def test_bare_breaks(raw: str, count: int) -> None:
    assert e2e.bare_breaks(raw) == count


def test_verdict() -> None:
    typed, failed = e2e.Result("a", e2e.TYPED), e2e.Result("c", e2e.FAILED)
    assert e2e.verdict([typed]) == ("PASSED: every trigger was typed", 0)
    assert e2e.verdict([typed, failed]) == ("FAILED: c", 1)
    assert e2e.verdict([])[1] == 1


def test_summary_rows_stay_one_table_row() -> None:
    result = e2e.Result("-i-", e2e.FAILED, "a|b\n`c`", 1.25)
    text = e2e.summary([result], "windows-2025")
    assert "| -i- | **failed** | 1.2 | a\\|b 'c' |" in text
    assert "**FAILED: -i-**" in text


class _Clock:
    """time, where a sleep only moves the clock."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Fake:
    """The desktop and the window at once. ``pastes`` is what the window holds after a trigger
    is typed, the last entry from half a second later on; ``in_front`` is the front window."""

    form = 1

    def __init__(self, clock: _Clock, *pastes: str, in_front: int = 1) -> None:
        self._clock, self._pastes, self._typed = clock, pastes, 0.0
        self._front = e2e.Front(in_front, "Other", "OtherClass", 7)
        self.keys: list[str] = []

    front = property(lambda self: lambda: self._front)
    SetForegroundWindow = staticmethod(lambda form: 1)

    def bring_front(self, form: int) -> None:
        self._u = self
        e2e.Desktop.bring_front(self, form)  # type: ignore[arg-type]

    def tap(self, vk: int) -> None:
        return

    def set_text(self, text: str) -> None:
        return

    def set_clipboard(self, text: str | None, *, concealed: bool = False) -> None:
        return

    def clipboard(self) -> str | None:
        return None

    def type_text(self, text: str) -> None:
        self.keys.append(text)
        self._typed = self._clock.now

    def text(self) -> str:
        return self._pastes[-1 if self._clock.now - self._typed > 0.5 else 0]


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., "e2e.Driver"]:
    clock = _Clock()
    monkeypatch.setattr(e2e, "time", clock)

    def make(*pastes: str, in_front: int = 1) -> "e2e.Driver":
        stub: Any = type("Stub", (), {"requests": []})()
        fake: Any = _Fake(clock, *pastes, in_front=in_front)
        made = e2e.Driver(tmp_path, tmp_path, stub, {}, fake, fake, tmp_path)
        monkeypatch.setattr(made, "screenshot", lambda name: None)
        return made

    return make


def _done(text: str) -> bool:
    return text == "a\nb"


def test_expand(driver: Callable[..., "e2e.Driver"]) -> None:
    assert driver("a\nb").expand("-p-", _done) == "a\nb"


# What the CLI prints must arrive with Windows line breaks; Espanso's own snippets do not.
def test_rewrite_checks_the_line_breaks(driver: Callable[..., "e2e.Driver"]) -> None:
    driver("a\r\nb").rewrite("-i-", "x", _done, requests=0, clipboard=None)
    with pytest.raises(e2e.CaseFailed, match=r"1 line break\(s\) are not CRLF"):
        driver("a\nb").rewrite("-i-", "x", _done, requests=0, clipboard=None)


@pytest.mark.parametrize(
    ("pastes", "reason"),
    [
        (["a\r\nb", "a\r\nba\r\nb"], "the text was right, then became"),
        (["-p-"], "Espanso did not react"),
        (["[Espanso]: error"], "gave '[Espanso]: error'"),
        ([""], "gave ''"),
    ],
    ids=["pasted-twice", "no-reaction", "wrong-text", "nothing"],
)
def test_expand_fails(driver: Callable[..., "e2e.Driver"], pastes: list[str], reason: str) -> None:
    with pytest.raises(e2e.CaseFailed) as failed:
        driver(*pastes).expand("-p-", _done)
    assert reason in str(failed.value)


def test_nothing_is_typed_into_another_window(driver: Callable[..., "e2e.Driver"]) -> None:
    made = driver("a\r\nb", in_front=2)
    with pytest.raises(e2e.CaseFailed, match="title='Other', kind='OtherClass'"):
        made.expand("-p-", _done)
    assert cast(Any, made.desktop).keys == []


def test_only_espansos_form_is_submitted(driver: Callable[..., "e2e.Driver"]) -> None:
    with pytest.raises(e2e.CaseFailed, match=r"form is not in front, but .*Other"):
        driver("").submit_form()


def test_run_stops_when_the_control_does_not_expand(
    driver: Callable[..., "e2e.Driver"], monkeypatch: pytest.MonkeyPatch
) -> None:
    made = driver(e2e.CONTROL)
    monkeypatch.setattr(made, "case_deploy", lambda: "")
    made.run_all()
    assert [r.mode for r in made.results] == [e2e.COMMAND, e2e.FAILED]
    assert "Espanso did not react; the other cases were not run" in made.results[-1].detail


@pytest.mark.parametrize(
    "environ", [{}, {"GITHUB_ACTIONS": "true"}, {"RUNNER_ENVIRONMENT": "github-hosted"}]
)
def test_refuses_to_run_outside_the_workflow(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    environ: dict[str, str],
) -> None:
    for name in ("GITHUB_ACTIONS", "RUNNER_ENVIRONMENT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["e2e", "--exe", "x", "--evidence", str(tmp_path / "e")])
    assert e2e.main() == 2
    assert "Only for a GitHub-hosted Windows runner" in capsys.readouterr().out
    assert not (tmp_path / "e").exists()
