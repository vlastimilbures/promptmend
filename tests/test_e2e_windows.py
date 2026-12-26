"""scripts/e2e_windows.py off Windows: its pure parts, and how one expansion is judged, with a
fake window in Espanso's place. The real run is .github/workflows/e2e-windows.yml."""

import ctypes
import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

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


@pytest.mark.parametrize(
    ("text", "requests", "expected"),
    [("-i-", 0, False), ("-i", 0, False), ("", 0, False), ("", 1, True), ("[prompt", 0, True)],
)
def test_reacted(text: str, requests: int, expected: bool) -> None:
    assert e2e.reacted("-i-", text, requests) is expected


def test_verdict() -> None:
    typed, fallback = e2e.Result("a", e2e.TYPED), e2e.Result("b", e2e.MATCH_EXEC)
    failed = e2e.Result("c", e2e.FAILED)
    form = e2e.Result("form", e2e.FAILED, informational=True)
    assert e2e.verdict([typed, form], True) == ("PASSED: every trigger was typed", 0)
    headline, code = e2e.verdict([fallback], False)
    assert (headline.startswith("PARTIAL"), code) == (True, 0)
    assert "cannot type" in headline
    assert e2e.verdict([typed, failed], True) == ("FAILED: c", 1)
    assert e2e.verdict([], True)[1] == 1


def test_summary_rows_stay_one_table_row() -> None:
    result = e2e.Result("-i-", e2e.FAILED, "a|b\n`c`", 1.25)
    text = e2e.summary([result], True, "windows-2025")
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
    """The desktop and the window at once: ``typed`` and ``executed`` say what a trigger turns
    into, or None when Espanso does not react."""

    form = box = 1

    def __init__(self, typed: Callable[[str], str | None], executed: str | None) -> None:
        self._typed, self._executed = typed, executed
        self.shown = ""

    def bring_front(self, form: int, box: int) -> bool:
        return True

    def tap(self, vk: int) -> None:
        return

    def text(self) -> str:
        return self.shown

    def set_text(self, text: str) -> None:
        self.shown = text

    def type_text(self, text: str) -> None:
        pasted = self._typed(text)
        self.shown = text if pasted is None else pasted

    def execute(self, *args: str) -> int:
        if self._executed is not None:
            self.shown = self._executed
        return 0


def _driver(monkeypatch: pytest.MonkeyPatch, fake: _Fake, tmp_path: Path) -> "e2e.Driver":
    monkeypatch.setattr(e2e, "time", _Clock())
    stub: Any = type("Stub", (), {"requests": []})()
    desktop: Any = fake
    window: Any = fake
    driver = e2e.Driver(tmp_path, tmp_path, stub, {}, desktop, window, tmp_path)
    monkeypatch.setattr(driver, "espanso", fake.execute)
    return driver


def test_expand_typed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    driver = _driver(monkeypatch, _Fake(lambda _: "done", None), tmp_path)
    assert driver.expand("-p-", lambda text: text == "done") == (e2e.TYPED, "")


# The control match decides that the runner cannot type; the rest then never types.
def test_expand_falls_back_when_the_control_does_not_react(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    driver = _driver(monkeypatch, _Fake(lambda _: None, "done"), tmp_path)
    assert driver.expand(e2e.CONTROL, lambda text: text == "done") == (e2e.MATCH_EXEC, "")
    assert driver.can_type is False


# Typing works, so a trigger that does not react is a failure although match exec expands it.
def test_expand_never_hides_a_dead_trigger(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    driver = _driver(monkeypatch, _Fake(lambda _: None, "done"), tmp_path)
    mode, detail = driver.expand("-p-", lambda text: text == "done")
    assert mode == e2e.FAILED
    assert "match exec works" in detail
    assert driver.can_type is True


# Only the first control match decides: a runner that typed before the restart can type.
def test_restart_that_ends_key_detection_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _Fake(lambda _: None, e2e.CONTROL_REPLY)
    monkeypatch.setattr(fake, "set_clipboard", lambda text: None, raising=False)
    driver = _driver(monkeypatch, fake, tmp_path)
    monkeypatch.setattr(driver, "processes", set)
    monkeypatch.setattr(driver, "wait_ready", lambda: None)
    monkeypatch.setattr(driver, "espanso", lambda *args, timeout=0: fake.execute(*args))
    mode, detail = driver.case_restart()
    assert (mode, driver.can_type) == (e2e.FAILED, True)
    assert "no longer reacts" in detail


def test_expand_reports_a_wrong_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    driver = _driver(monkeypatch, _Fake(lambda _: "[Espanso]: error", "done"), tmp_path)
    mode, detail = driver.expand("-p-", lambda text: text == "done")
    assert (mode, detail) == (e2e.FAILED, "typed -p- gave '[Espanso]: error'")


def test_refuses_to_run_outside_the_workflow(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(sys, "argv", ["e2e", "--exe", "x", "--evidence", str(tmp_path / "e")])
    assert e2e.main() == 2
    assert "Only for a Windows runner" in capsys.readouterr().out
    assert not (tmp_path / "e").exists()
