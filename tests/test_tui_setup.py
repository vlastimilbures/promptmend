"""The setup wizard (tui/setup_wizard.py): driven with Pilot over a real State, saving through
the real services into per-test folders; Espanso is a fake runner and the smoke test a fake."""

from __future__ import annotations

import dataclasses
import os
import threading
from pathlib import Path

import pytest
from conftest import FakeRunner
from textual import events
from textual.containers import VerticalScroll
from textual.pilot import Pilot
from textual.widgets import Button, Input, OptionList, Static
from tui_module import KEY, BlockedLoad, double_click, drive, on_screen, press, settle, until

from promptmend import (
    config,
    config_store,
    deploy,
    doctor,
    paths,
    prompt_builder,
    settings_service,
    setup_flow,
    setup_guide,
    smoke,
)
from promptmend.commands import common
from promptmend.commands import setup as setup_cmd
from promptmend.commands import ui as ui_cmd
from promptmend.tui import setup_wizard, teach
from promptmend.tui.app import ManageApp
from promptmend.tui.setup_wizard import SetupOptions, SetupScreen
from promptmend.tui.state import needs_setup


@pytest.fixture
def espanso(running_espanso: FakeRunner) -> FakeRunner:
    """Found and running here, where the other files' ``espanso`` is only its folder."""
    return running_espanso


@pytest.fixture
def smoke_ok(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def fake(provider: str) -> smoke.SmokeResult:
        calls.append(provider)
        return smoke.SmokeResult(True, smoke.REPLY, 1, "improve reached the stub")

    monkeypatch.setattr(smoke, "run", fake)
    return calls


def _wizard(app: ManageApp) -> SetupScreen:
    screen = app.screen
    assert isinstance(screen, SetupScreen)
    return screen


def _text(app: ManageApp, selector: str) -> str:
    return str(app.screen.query_one(selector, Static).render())


async def _pick(app: ManageApp, pilot: Pilot[int], selector: str, value: str) -> None:
    options = app.screen.query_one(selector, OptionList)
    options.highlighted = options.get_option_index(value)
    await press(app, pilot, "#setup-next-step")


def _highlighted(app: ManageApp, selector: str) -> str | None:
    option = app.screen.query_one(selector, OptionList).highlighted_option
    return option.id if option else None


def _marked(app: ManageApp, selector: str) -> list[str]:
    """The choices shown as (current)."""
    options = app.screen.query_one(selector, OptionList)
    return [
        str(o.id)
        for o in (options.get_option_at_index(i) for i in range(options.option_count))
        if "(current)" in str(o.prompt)
    ]


def _rail(app: ManageApp) -> dict[str, str]:
    """The rail as shown: each step's name -> its mark ("" for none)."""
    marks = {}
    for line in _text(app, "#setup-rail").splitlines():
        marks[line[2:]] = line[:1].strip()
    return marks


def _agrees(app: ManageApp) -> list[setup_guide.DoneRow]:
    """On Done, the rail says what the checklist says (#393): each row is listed with its
    mark, and its step carries that mark on the rail (the worst of them for a step that can
    have several rows)."""
    wizard = _wizard(app)
    assert wizard.at == "done"
    rows = wizard._rows()
    assert rows is not None
    summary = _text(app, "#setup-summary").splitlines()
    rail = _rail(app)
    assert rail["Done"] == "▶"
    assert rail["Welcome"] == "✓"
    for row, line in zip(rows, summary, strict=True):
        assert line.startswith(f"{row.mark} {row.label}: "), (row, line)
        name = setup_guide.STEPS[row.step]
        assert rail[name] == setup_guide.MARKS[setup_guide.step_status(row.step, rows)]
        if row.step not in ("use", "keys", "espanso"):
            assert rail[name] == row.mark, (row, rail)
    return rows


def _options(espanso: FakeRunner, **kw: object) -> SetupOptions:
    return SetupOptions(espanso_dir=str(espanso.root), standalone=True, **kw)  # type: ignore[arg-type]


def test_wizard_walks_every_step_and_saves(
    saved: Path, espanso: FakeRunner, smoke_ok: list[str], ollama_models: list[str]
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        assert wizard.order == [
            "welcome",
            "use",
            "keys",
            "profile",
            "output",
            "espanso",
            "test",
            "done",
        ]
        assert "Step 1 of 8" in _text(app, "#setup-title")
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "use"
        assert "Step 2 of 8 · Cloud or local" in _text(app, "#setup-title")
        # What local does is said before Next, with the triggers from the match files.
        intro = _text(app, "#setup-use-note")
        assert "-i-, -iok-, -ip- and -if- then paste a refusal instead of sending" in intro
        assert "Use -il- (Ollama) or -ilm- (LM Studio)." in intro
        # Cloud and both are not stored: nothing is current, the highlight starts on cloud.
        assert _marked(app, "#setup-uses") == []
        assert _highlighted(app, "#setup-uses") == "cloud"
        await _pick(app, pilot, "#setup-uses", "local")
        assert wizard.at == "keys"
        assert settings_service.load_layers()[1].local_only
        # The refused triggers need no key, and the line says why.
        assert "not needed: PROMPT_LOCAL_ONLY=true refuses -i-" in _text(
            app, "#setup-line-OPENROUTER_API_KEY"
        )
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        # After local the step sets PROMPT_LOCAL_PROFILE, for the local triggers (#404).
        assert _text(app, "#setup-profile-intro") == (
            "The profile is how a draft is rewritten. This step sets PROMPT_LOCAL_PROFILE, for "
            "-il- and -ilm-; -i-, -iok-, -ip- and -if- keep PROMPT_PROFILE."
        )
        assert _marked(app, "#setup-profiles") == ["general"]
        assert _highlighted(app, "#setup-profiles") == "general"
        await _pick(app, pilot, "#setup-profiles", "default")
        assert wizard.at == "output"
        assert "Espanso shows nothing while a rewrite runs" in _text(app, "#setup-output-intro")
        assert _marked(app, "#setup-outputs") == ["paste"]
        await _pick(app, pilot, "#setup-outputs", "clipboard")
        assert wizard.at == "espanso"
        assert "not deployed yet" in _text(app, "#setup-files")
        await press(app, pilot, "#setup-deploy")
        assert sorted(p.name for p in (espanso.root / "match").iterdir()) == [
            "prompts-core.yml",
            "prompts-llm.yml",
            "prompts-template.yml",
        ]
        assert ["espanso", "restart"] in espanso.calls
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "test"
        # The test takes the path of the answer's triggers, never PROMPT_PROVIDER's.
        assert "`promptmend improve --provider ollama` (the path -il- takes)" in _text(
            app, "#setup-test-intro"
        )
        await press(app, pilot, "#setup-run-test")
        assert smoke_ok == ["ollama"]
        assert "-il- (ollama): passed" in str(wizard.query_one(".result", Static).render())
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "done"
        summary = _text(app, "#setup-summary")
        assert "✓ Triggers: local (PROMPT_LOCAL_ONLY=true: the cloud triggers refuse)" in summary
        assert "✓ Local model: Ollama answers (-il-)" in summary
        assert "✓ Profile: default (PROMPT_LOCAL_PROFILE, for the local triggers)" in summary
        assert "✓ Output: clipboard" in summary
        assert "OPENROUTER_API_KEY" not in summary
        assert "✓ Match files: deployed" in summary
        assert "✓ Test: passed" in summary
        _agrees(app)
        assert set(_rail(app).values()) == {"✓", "▶"}
        await press(app, pilot, "#setup-quit")

    app = drive(scenario, setup=_options(espanso))
    assert app.return_code == 0
    settings = settings_service.load_layers()[1]
    assert (settings.local_only, settings.local_profile, settings.output) == (
        True,
        "default",
        "clipboard",
    )
    assert settings.profile == "default"  # PROMPT_PROFILE is not this answer's
    assert "PROMPT_PROFILE" not in config_store.read_settings().values
    assert settings.provider == "openrouter"  # never asked
    commands = [entry.command for entry in app.session]
    assert commands[:3] == [
        "promptmend config set PROMPT_LOCAL_ONLY true",
        "promptmend config set PROMPT_LOCAL_PROFILE default",
        "promptmend config set PROMPT_OUTPUT clipboard",
    ]
    assert teach.equivalent("espanso", "deploy", "--espanso-dir", str(espanso.root)) in commands


# The Profile step follows the answer (#404): cloud lists PROMPT_PROFILE's value as current, local
# PROMPT_LOCAL_PROFILE's, and a changed answer starts the list on the new setting's value.
def test_wizard_profile_step_follows_the_answer(saved: Path, espanso: FakeRunner) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text(
        'PROMPT_PROFILE = "general"\nPROMPT_LOCAL_PROFILE = "default"\n', "utf-8"
    )

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "cloud")
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        assert "This step sets PROMPT_PROFILE" in _text(app, "#setup-profile-intro")
        assert _marked(app, "#setup-profiles") == ["general"]
        assert _highlighted(app, "#setup-profiles") == "general"
        await press(app, pilot, "#setup-back")
        await press(app, pilot, "#setup-back")
        assert wizard.at == "use"
        await _pick(app, pilot, "#setup-uses", "local")
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        assert "This step sets PROMPT_LOCAL_PROFILE" in _text(app, "#setup-profile-intro")
        assert _marked(app, "#setup-profiles") == ["default"]
        assert _highlighted(app, "#setup-profiles") == "default"
        # A plain Next keeps both as they are.
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "output"
        held = config_store.read_settings().values
        assert (held["PROMPT_PROFILE"], held["PROMPT_LOCAL_PROFILE"]) == ("general", "default")

    drive(scenario, setup=_options(espanso))


# An empty PROMPT_LOCAL_PROFILE (PROMPT_PROFILE then applies) survives a plain Next: the choice
# marked current is PROMPT_PROFILE's value, and picking it writes nothing; another pick is
# saved as for any other value (#404 review).
@pytest.mark.parametrize(("pick", "held"), [(None, ""), ("general", None)])
def test_wizard_keeps_an_empty_local_profile(
    saved: Path, espanso: FakeRunner, pick: str | None, held: str | None
) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text(
        'PROMPT_LOCAL_ONLY = true\nPROMPT_LOCAL_PROFILE = ""\n', "utf-8"
    )

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        while wizard.at != "profile":
            await press(app, pilot, "#setup-next-step")
        assert _marked(app, "#setup-profiles") == ["default"]
        if pick is None:
            await press(app, pilot, "#setup-next-step")
        else:
            await _pick(app, pilot, "#setup-profiles", pick)
        assert wizard.at == "output"

    app = drive(scenario, setup=_options(espanso))
    assert config_store.read_settings().values.get("PROMPT_LOCAL_PROFILE") == held
    commands = [entry.command for entry in app.session]
    assert not any("PROMPT_LOCAL_PROFILE default" in c for c in commands)
    if pick is not None:
        assert "promptmend config unset PROMPT_LOCAL_PROFILE" in commands


# `setup --use cloud --profile X` prefills PROMPT_PROFILE's list only: a switch to local starts
# PROMPT_LOCAL_PROFILE's list on its own value, not X (#404 review).
@pytest.mark.parametrize("answer", ["cloud", "local"])
def test_wizard_profile_prefill_stays_with_its_answer(
    saved: Path, espanso: FakeRunner, answer: str
) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text('PROMPT_LOCAL_PROFILE = "default"\n', "utf-8")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", answer)
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        expected = "general" if answer == "cloud" else "default"
        assert _highlighted(app, "#setup-profiles") == expected

    drive(scenario, setup=_options(espanso, use="cloud", profile="general"))


def test_wizard_both_asks_for_the_key_and_tests_both_paths(
    saved: Path, espanso: FakeRunner, smoke_ok: list[str]
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "both")
        assert wizard.at == "keys"
        assert "needed by -i-" in _text(app, "#setup-line-OPENROUTER_API_KEY")
        app.screen.query_one("#setup-key-OPENROUTER_API_KEY", Input).value = KEY
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        assert _text(app, "#setup-profile-intro") == (
            "The profile is how a draft is rewritten. This step sets PROMPT_PROFILE, for -i-, "
            "-iok-, -ip- and -if-; -il- and -ilm- follow PROMPT_LOCAL_PROFILE."
        )
        assert app.screen.query_one("#setup-key-OPENROUTER_API_KEY", Input).value == ""
        wizard.go("test")
        await settle(pilot)
        intro = _text(app, "#setup-test-intro")
        assert "(the path -i- takes) and `promptmend improve --provider ollama`" in intro
        await press(app, pilot, "#setup-run-test")
        assert smoke_ok == ["openrouter", "ollama"]
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "✓ Triggers: both" in summary
        assert "✓ OPENROUTER_API_KEY: set" in summary

    app = drive(scenario, setup=_options(espanso))
    assert settings_service.load_layers()[0].entries["OPENROUTER_API_KEY"].value == KEY
    assert not settings_service.load_layers()[1].local_only
    assert not any(KEY in entry.command or KEY in entry.message for entry in app.session)


@pytest.mark.parametrize("over_saved", [False, True])
def test_wizard_calls_a_blank_key_not_set(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch, over_saved: bool
) -> None:
    if over_saved:
        config_store.save_secret("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        state = app.state
        assert state is not None
        line = _text(app, "#setup-line-OPENROUTER_API_KEY")
        _wizard(app).go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        if over_saved:
            assert "empty in the environment, over the saved key; needed by -i-" in line
            assert "Unset OPENROUTER_API_KEY in the environment" in line
            assert "✗ OPENROUTER_API_KEY: OPENROUTER_API_KEY is set and empty" in summary
        else:
            assert needs_setup(state)  # a blank key is no sign of an earlier setup
            assert "OPENROUTER_API_KEY: not set; needed by -i-" in line
            assert "✗ OPENROUTER_API_KEY: not set: `promptmend secrets set" in summary

    drive(scenario, setup=_options(espanso))


def test_wizard_test_failure_names_the_path(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(provider: str) -> smoke.SmokeResult:
        if provider == "ollama":
            raise OSError("no python")
        return smoke.SmokeResult(True, smoke.REPLY, 1, "fine")

    monkeypatch.setattr(smoke, "run", fake)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "both")
        wizard.go("test")
        await settle(pilot)
        await press(app, pilot, "#setup-run-test")
        result = str(wizard.query_one(".result", Static).render())
        assert "-i- (openrouter): passed: fine" in result
        assert "-il- (ollama): failed: error: no python" in result
        assert wizard.tested is False

    drive(scenario, setup=_options(espanso))


def test_wizard_local_saves_although_the_shell_says_true_and_says_so(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Espanso does not start from the shell, so config.toml must hold the answer; the
    save's warning stays on screen on the next step."""
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        assert wizard.at == "keys"
        result = str(wizard.query_one(".result", Static).render())
        # Only the warning is carried; what was saved, and where, is in the log.
        assert "saved in" not in result
        assert "the environment variable PROMPT_LOCAL_ONLY is set and overrides" in result
        assert "PROMPT_LOCAL_ONLY=true saved in " in app.session[-1].message

    app = drive(scenario, setup=_options(espanso))
    assert config_store.read_settings().table.get("PROMPT_LOCAL_ONLY") is True
    assert [entry.command for entry in app.session] == [
        "promptmend config set PROMPT_LOCAL_ONLY true"
    ]


def test_wizard_says_config_toml_was_created_again(
    saved: Path, espanso: FakeRunner, tmp_path: Path
) -> None:
    """#527: a save behind a link without its file; the warning is carried to the next step."""
    saved.mkdir(parents=True)
    try:
        (saved / "config.toml").symlink_to(tmp_path / "gone.toml")
    except OSError:
        pytest.skip("no symlinks here")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        again = "config.toml was missing and was created again"
        assert _text(app, ".result").startswith(again)
        assert again in app.session[-1].message

    drive(scenario, setup=_options(espanso))


def test_wizard_done_names_an_environment_variable_that_disagrees(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "false")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        # The keys follow the answer: no cloud key is asked for after local.
        assert "not needed: PROMPT_LOCAL_ONLY=true refuses -i-" in _text(
            app, "#setup-line-OPENROUTER_API_KEY"
        )
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "✗ Triggers: local, but the environment variable PROMPT_LOCAL_ONLY overrides" in (
            summary
        )
        assert "remove it from the environment" in summary
        assert "config set PROMPT_LOCAL_ONLY" not in summary
        assert "OPENROUTER_API_KEY" not in summary
        assert "type -il- " in _text(app, "#setup-next")

    drive(scenario, setup=_options(espanso))
    assert config_store.read_settings().table.get("PROMPT_LOCAL_ONLY") is True


def test_wizard_test_result_goes_with_its_answer(
    saved: Path, espanso: FakeRunner, smoke_ok: list[str]
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "cloud")
        wizard.go("test")
        await settle(pilot)
        await press(app, pilot, "#setup-run-test")
        assert wizard.tested is True
        wizard.go("use")
        await settle(pilot)
        await _pick(app, pilot, "#setup-uses", "local")
        assert wizard.tested is None
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        # Not run is not a failure: the rail and the checklist both say a dash (#393).
        assert "\u2013 Test: not run" in summary
        assert "✓ Test" not in summary
        assert _rail(app)["Test"] == "\u2013"
        _agrees(app)

    drive(scenario, setup=_options(espanso))
    assert smoke_ok == ["openrouter"]


def test_wizard_local_tests_the_trigger_that_stays_local(
    saved: Path, espanso: FakeRunner, smoke_ok: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.example.com")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        wizard.go("test")
        await settle(pilot)
        assert "(the path -ilm- takes)" in _text(app, "#setup-test-intro")
        await press(app, pilot, "#setup-run-test")
        monkeypatch.setenv("LMSTUDIO_BASE_URL", "https://lm.example.com/v1")
        app.reload()
        await settle(pilot)
        assert "Nothing runs on the local path" in _text(app, "#setup-test-intro")
        await press(app, pilot, "#setup-run-test")
        # Nothing to run is not a failure, as `setup --non-interactive` lists it as left to
        # do (#456): the Done step and the rail say not run, with the dash, never ✗.
        assert wizard.tested is None
        assert "local: not run: no trigger stays on this computer" in str(
            wizard.query_one(".result", Static).render()
        )
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "\u2013 Test: not run" in summary
        assert "Test: failed" not in summary
        assert _rail(app)["Test"] == "\u2013"
        _agrees(app)

    drive(scenario, setup=_options(espanso))
    assert smoke_ok == ["lmstudio"]


def test_wizard_names_the_deprecated_provider_and_saves_it_not(
    saved: Path, espanso: FakeRunner
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        notes = _text(app, "#setup-welcome-notes")
        assert "--provider is deprecated and 0.30.0 removes it" in notes
        assert "this setup has no step for it, so PROMPT_PROVIDER was not saved" in notes
        assert "no trigger reads it" in notes
        assert "`promptmend config set PROMPT_PROVIDER ollama` saves it" in notes
        await press(app, pilot, "#setup-next-step")
        assert _highlighted(app, "#setup-uses") == "local"
        assert wizard.at == "use"

    drive(scenario, setup=_options(espanso, provider="ollama", use="local"))
    assert not paths.settings_file().exists()


def _row_visible(app: ManageApp, step: str, selector: str) -> bool:
    """Whether the list's highlighted choice shows: inside the list's own scroll view and the
    step's. (Textual's line map is private; a test may read it, the wizard does not.)"""
    options = app.screen.query_one(selector, OptionList)
    scroller = app.screen.query_one(f"#setup-{step}", VerticalScroll)
    index = options.highlighted
    assert index is not None
    in_list = options._index_to_line[index] - options.scroll_y
    height = options._heights[index]
    if in_list < 0 or in_list + height > options.scrollable_content_region.height:
        return False
    top = options.virtual_region.y + in_list
    return scroller.scroll_y <= top and top + height <= scroller.scroll_y + scroller.size.height


def test_wizard_shows_what_config_toml_holds_and_a_plain_next_writes_nothing(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The current value of each choice is config.toml's (or the default), whatever the shell
    says: a re-run with a plain Next on every step writes nothing."""
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text('PROMPT_OUTPUT = "clipboard"\n', "utf-8")
    monkeypatch.setenv("PROMPT_OUTPUT", "paste")
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        assert _marked(app, "#setup-uses") == []
        assert _highlighted(app, "#setup-uses") == "cloud"
        assert _marked(app, "#setup-profiles") == ["default"]
        assert _marked(app, "#setup-outputs") == ["clipboard"]
        assert _highlighted(app, "#setup-outputs") == "clipboard"
        while wizard.at != "espanso":
            await press(app, pilot, "#setup-next-step")
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "✓ Profile: default (the environment variable PROMPT_PROFILE overrides it" in (
            summary
        )
        assert (
            "✓ Output: clipboard (the environment variable PROMPT_OUTPUT overrides it wherever "
            "it is set: paste)" in summary
        )
        # Read back as cloud (config.toml holds no PROMPT_LOCAL_ONLY): the shell's true is a
        # mismatch, not the answer.
        assert "✗ Triggers: cloud, but the environment variable PROMPT_LOCAL_ONLY" in summary
        assert "waits on the clipboard" in _text(app, "#setup-next")

    app = drive(scenario, setup=_options(espanso))
    assert app.session == []
    assert (saved / "config.toml").read_text("utf-8") == 'PROMPT_OUTPUT = "clipboard"\n'


def test_wizard_local_note_says_is_set_only_when_config_toml_holds_it(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        assert _text(app, "#setup-use-note").startswith("Local saves PROMPT_LOCAL_ONLY=true:")

    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")  # the shell alone: not set for Espanso
    drive(scenario, setup=_options(espanso))
    monkeypatch.delenv("PROMPT_LOCAL_ONLY")
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text("PROMPT_LOCAL_ONLY = true\n", "utf-8")

    async def again(app: ManageApp, pilot: Pilot[int]) -> None:
        note = _text(app, "#setup-use-note")
        assert note.startswith("PROMPT_LOCAL_ONLY=true is set: -i-")
        assert note.endswith("Cloud or Both turns it off again.")
        assert _marked(app, "#setup-uses") == ["local"]

    drive(again, setup=_options(espanso))


def test_wizard_legacy_local_only_says_to_remove_it_from_the_file(
    espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = Path(os.environ["PROMPTMEND_ENV"])
    legacy.write_text("PROMPT_LOCAL_ONLY=true\n", "utf-8")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        note = _text(app, "#setup-use-note")
        assert note.startswith("PROMPT_LOCAL_ONLY=true is set: ")
        assert note.endswith(f"Remove it from {legacy} to turn it off.")
        assert "turns it off again" not in note

    drive(scenario, setup=_options(espanso))


def test_wizard_clipboard_output_passes_the_test_and_leaves_the_clipboard(
    saved: Path, espanso: FakeRunner, smoke_in_process: list[str]
) -> None:
    """The stub run prints its reply (paste output) whatever PROMPT_OUTPUT says, so it
    passes and never copies the stub's reply."""

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("output")
        await settle(pilot)
        await _pick(app, pilot, "#setup-outputs", "clipboard")
        wizard.go("test")
        await settle(pilot)
        await press(app, pilot, "#setup-run-test")
        assert "-i- (openrouter): passed" in str(wizard.query_one(".result", Static).render())
        assert wizard.tested is True

    drive(scenario, setup=_options(espanso))
    assert config_store.read_settings().table.get("PROMPT_OUTPUT") == "clipboard"
    assert smoke_in_process == []


@pytest.mark.parametrize("size", [(80, 24), (70, 24)])
def test_wizard_a_carried_warning_never_hides_the_choice_enter_picks(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    # After local the step saves PROMPT_LOCAL_PROFILE (#404): its variable is the one that warns.
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "general")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        while wizard.at != "profile":
            await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-profiles", "default")
        assert wizard.at == "output"
        result = str(wizard.query_one(".result", Static).render())
        assert "the environment variable PROMPT_LOCAL_PROFILE is set and overrides" in result
        assert "saved in" not in result
        assert app.screen.focused is wizard.query_one("#setup-outputs", OptionList)
        assert _row_visible(app, "output", "#setup-outputs")

    drive(scenario, setup=_options(espanso), size=size)


@pytest.mark.parametrize("step", ["use", "profile", "output"])
def test_wizard_a_tall_message_still_shows_the_highlighted_choice(
    saved: Path, espanso: FakeRunner, step: str
) -> None:
    """However many rows a carried message takes, the step scrolls (no further than needed)
    to the choice the focused list has highlighted."""
    lists = {"use": "#setup-uses", "profile": "#setup-profiles", "output": "#setup-outputs"}

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        options = wizard.query_one(lists[step], OptionList)
        options.highlighted = options.option_count - 1
        wizard.report("", shown="\n".join(f"a warning line {n}" for n in range(9)))
        wizard.go(step)
        await settle(pilot)
        assert app.screen.focused is options
        assert _row_visible(app, step, lists[step])

    drive(scenario, setup=_options(espanso), size=(80, 24))


@pytest.mark.parametrize("pick", ["first", "last"])
def test_wizard_a_profile_list_taller_than_the_screen_shows_the_highlighted_choice(
    saved: Path, espanso: FakeRunner, pick: str
) -> None:
    """Many added profiles: the list is capped to the step's visible height and scrolls
    inside itself to the highlighted choice."""
    folder = prompt_builder.user_profiles_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(20):
        (folder / f"mine{n:02}.md").write_text("Rewrite the draft.", encoding="utf-8")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        options = wizard.query_one("#setup-profiles", OptionList)
        assert options.option_count == 22
        options.highlighted = 0 if pick == "first" else options.option_count - 1
        wizard.go("profile")
        await settle(pilot)
        assert app.screen.focused is options
        step = wizard.query_one("#setup-profile", VerticalScroll)
        assert options.virtual_size.height > step.scrollable_content_region.height
        assert _row_visible(app, "profile", "#setup-profiles")

    drive(scenario, setup=_options(espanso), size=(80, 24))


@pytest.mark.parametrize("size", [(80, 24), (70, 24)])
@pytest.mark.parametrize("step", ["use", "profile", "output"])
def test_wizard_a_list_step_that_fits_opens_on_its_question(
    saved: Path, espanso: FakeRunner, size: tuple[int, int], step: str
) -> None:
    lists = {"use": "#setup-uses", "profile": "#setup-profiles", "output": "#setup-outputs"}

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go(step)
        await settle(pilot)
        assert app.screen.focused is wizard.query_one(lists[step], OptionList)
        assert wizard.query_one(f"#setup-{step}", VerticalScroll).scroll_y == 0
        assert _row_visible(app, step, lists[step])

    drive(scenario, setup=_options(espanso), size=size)


def test_wizard_shows_the_deploy_and_test_buttons_at_80x24(
    saved: Path, espanso: FakeRunner
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("espanso")
        await settle(pilot)
        assert on_screen(app, "#setup-deploy")
        for use in setup_guide.USES:
            wizard.go("use")
            await _pick(app, pilot, "#setup-uses", use)
            wizard.go("test")
            await settle(pilot)
            assert on_screen(app, "#setup-run-test"), use
            # Whether a local server answers is no matter of the cloud triggers.
            servers = wizard.query_one("#setup-servers", Static)
            assert servers.display is (use != setup_guide.CLOUD)

    drive(scenario, setup=_options(espanso), size=(80, 24))


@pytest.mark.parametrize("size", [(80, 24), (70, 24)])
def test_wizard_done_opens_at_the_top(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "false")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        wizard.go("done")
        await settle(pilot)
        done = wizard.query_one("#setup-done", VerticalScroll)
        assert done.max_scroll_y > 0  # taller than the screen, so opening at the top matters
        assert done.scroll_y == 0
        assert app.screen.focused is wizard.query_one("#setup-quit", Button)

    drive(scenario, setup=_options(espanso), size=size)


def test_wizard_unchanged_choice_writes_nothing(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "cloud")
        await press(app, pilot, "#setup-next-step")  # keys: none typed
        await _pick(app, pilot, "#setup-profiles", "default")
        await _pick(app, pilot, "#setup-outputs", "paste")
        assert _wizard(app).at == "espanso"

    app = drive(scenario, setup=_options(espanso))
    assert not paths.settings_file().exists()
    assert app.session == []


def test_wizard_default_choice_is_removed_not_pinned(saved: Path, espanso: FakeRunner) -> None:
    config_store.save_settings(
        config_store.read_settings(), {"PROMPT_LOCAL_ONLY": "true", "PROMPT_OUTPUT": "clipboard"}
    )

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        # A re-run reads the answer back: local is current while PROMPT_LOCAL_ONLY is true.
        assert _marked(app, "#setup-uses") == ["local"]
        assert _highlighted(app, "#setup-uses") == "local"
        await _pick(app, pilot, "#setup-uses", "cloud")
        assert wizard.at == "keys"
        wizard.go("output")
        await settle(pilot)
        assert _highlighted(app, "#setup-outputs") == "clipboard"
        await _pick(app, pilot, "#setup-outputs", "paste")
        # Back from the next step returns to it, the new value now current.
        await press(app, pilot, "#setup-back")
        assert wizard.at == "output"
        assert _marked(app, "#setup-outputs") == ["paste"]

    app = drive(scenario, setup=_options(espanso))
    assert config_store.read_settings().values == {}
    assert not settings_service.load_layers()[1].local_only
    # The log names the command that ran, not a `config set` (#237).
    assert [entry.command for entry in app.session] == [
        "promptmend config unset PROMPT_LOCAL_ONLY",
        "promptmend config unset PROMPT_OUTPUT",
    ]


def _refuse(*_: object, **__: object) -> None:
    raise config_store.ConfigStoreError("read-only")


def test_wizard_goes_on_after_a_refused_save(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every step that saves shows why it could not and goes on; Done lists what is left."""
    monkeypatch.setattr(config_store, "save_settings", _refuse)
    monkeypatch.setattr(config_store, "save_secret", _refuse)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "both")
        assert wizard.at == "keys"
        assert _text(app, ".result") == ""  # nothing to change, so nothing failed
        field = wizard.query_one("#setup-key-OPENROUTER_API_KEY", Input)
        field.value = KEY
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        assert "read-only" in _text(app, ".result")
        assert field.value == KEY  # still there on the way back
        await _pick(app, pilot, "#setup-profiles", "general")
        assert wizard.at == "output"
        why = f"read-only; PROMPT_PROFILE was not saved in {saved / 'config.toml'}"
        assert why in _text(app, ".result")
        await _pick(app, pilot, "#setup-outputs", "clipboard")
        assert wizard.at == "espanso"
        wizard.go("use")
        await _pick(app, pilot, "#setup-uses", "local")
        assert wizard.at == "keys"
        wizard.go("done")
        await settle(pilot)
        rows = {row.label: (row.mark, row.text) for row in _agrees(app)}
        assert "Settings" not in rows  # the file itself is fine
        assert rows["Triggers"][0] == "✗"
        assert rows["Profile"][0] == "✗"
        assert rows["Profile"][1].startswith("not saved; in use: ")
        assert rows["Output"] == ("✗", "not saved; in use: paste")

    app = drive(scenario, setup=_options(espanso))
    assert [entry.command for entry in app.session] == [
        "promptmend secrets set OPENROUTER_API_KEY",
        "promptmend config set PROMPT_PROFILE general",
        "promptmend config set PROMPT_OUTPUT clipboard",
        "promptmend config set PROMPT_LOCAL_ONLY true",
    ]


def test_wizard_a_key_that_was_not_saved(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A value that is no key keeps the step, to be corrected; a failed write goes on, and
    Done does not pass the older key off as the new one."""
    config_store.save_secret("OPENROUTER_API_KEY", KEY)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("keys")
        field = wizard.query_one("#setup-key-OPENROUTER_API_KEY", Input)
        field.value = "two words"
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "keys"
        assert "one line of visible characters" in _text(app, ".result")
        field.value = f"{KEY}ab"
        monkeypatch.setattr(config_store, "save_secret", _refuse)
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        assert "read-only" in _text(app, ".result")
        wizard.go("done")
        await settle(pilot)
        row = next(row for row in _agrees(app) if row.label == "OPENROUTER_API_KEY")
        assert (row.mark, row.text) == ("✗", "not saved; in use: set")

    drive(scenario, setup=_options(espanso))


@pytest.mark.parametrize("broken", ["link", "toml", "env"])
def test_wizard_done_starts_with_settings_that_cannot_be_read(
    saved: Path,
    espanso: FakeRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    broken: str,
) -> None:
    """A plain Next on every step: Done says that every trigger stops, with the file's path,
    and does not offer one to try."""
    saved.mkdir(parents=True)
    file, problem = saved / "config.toml", "config.toml is "
    if broken == "env":
        file, problem = tmp_path / "gone.env", "the settings file named by"
        monkeypatch.setenv("PROMPTMEND_ENV", str(file))
    elif broken == "toml":
        file.write_text("PROMPT_OUTPUT = \n", encoding="utf-8")
    else:
        try:
            file.symlink_to(tmp_path / "gone.toml")
        except OSError:
            pytest.skip("no symlinks here")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        for _ in wizard.order[1:]:
            await press(app, pilot, "#setup-next-step")
        assert wizard.at == "done"
        first = _agrees(app)[0]
        assert (first.label, first.mark) == ("Settings", "✗")
        assert first.text.startswith(f"{file}: {problem}")
        assert setup_guide.SETTINGS_FIRST in _text(app, "#setup-next")
        assert "Try it" not in _text(app, "#setup-next")

    drive(scenario, setup=_options(espanso))


def test_wizard_done_ends_with_the_persona_while_none_is_set(
    saved: Path, espanso: FakeRunner
) -> None:
    """In sight below the next step after a scroll to the end at 80x24."""

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("done")
        await settle(pilot)
        text = _text(app, "#setup-next")
        assert text.endswith('`promptmend config set PROMPT_PERSONA "I am working as [role]"`.')
        assert "try it: " in text
        step = wizard.query_one("#setup-done", VerticalScroll)
        step.scroll_end(animate=False)
        await settle(pilot)
        closing = wizard.query_one("#setup-next", Static)
        assert step.region.contains_region(closing.region)

    drive(scenario, setup=_options(espanso), size=(80, 24))


def test_wizard_done_leaves_harmless_findings_out(saved: Path, espanso: FakeRunner) -> None:
    """An unknown name in config.toml stops no trigger."""
    saved.mkdir(parents=True)
    (saved / "config.toml").write_text('NO_SETTING = "x"\n', encoding="utf-8")

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        assert app.state is not None
        assert app.state.layers.findings
        _wizard(app).go("done")
        await settle(pilot)
        assert _agrees(app)[0].label == "Triggers"
        assert "try it: " in _text(app, "#setup-next")

    drive(scenario, setup=_options(espanso))


def test_wizard_moves_on_in_legacy_env_mode(espanso: FakeRunner) -> None:
    """PROMPTMEND_ENV set (conftest's default): nothing can be saved, so Next says why and
    moves on instead of refusing on every step (#237)."""
    notes: list[str] = []

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        app.notify = lambda message, **kw: notes.append(message)  # type: ignore[method-assign]
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        assert wizard.at == "keys"
        # Keys go in that file too: no fields to type into, and Next moves on.
        assert "add each one there" in _text(app, "#setup-keys-intro")
        field = app.screen.query_one("#setup-key-OPENROUTER_API_KEY", Input)
        assert not field.display
        assert not app.screen.query_one("#setup-save-keys", Button).display
        field.value = KEY
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        # After local, PROMPT_LOCAL_PROFILE, whose default is general: unchanged, no note.
        await _pick(app, pilot, "#setup-profiles", "general")
        await _pick(app, pilot, "#setup-outputs", "clipboard")
        assert wizard.at == "espanso"
        # The answer was not saved: Done says so, with what to add to that file.
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "✗ Triggers: local, but PROMPT_LOCAL_ONLY is off" in summary
        assert f"add PROMPT_LOCAL_ONLY=true to {settings_service.legacy_env()}" in summary

    app = drive(scenario, setup=_options(espanso))
    legacy = settings_service.legacy_env()
    assert notes == [
        f"{name} not saved: PROMPTMEND_ENV is set, so settings stay in {legacy}; edit that "
        "file instead."
        for name in ("PROMPT_LOCAL_ONLY", "PROMPT_OUTPUT")
    ]
    assert app.session == []
    layers, settings = settings_service.load_layers()
    assert (settings.local_only, settings.output) == (False, "paste")
    assert layers.entries["OPENROUTER_API_KEY"].value != KEY


def test_wizard_back_and_escape(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "use"
        await pilot.press("escape")
        await settle(pilot)
        assert wizard.at == "welcome"
        # Standalone (`setup`): Escape on the first step leaves, as Quit does.
        await pilot.press("escape")
        await settle(pilot)

    app = drive(scenario, setup=_options(espanso))
    assert app.return_code == 0


def test_wizard_deploy_option_focuses_deploy_refused_when_the_plan_changed(
    saved: Path, espanso: FakeRunner
) -> None:
    target = espanso.root / "match" / "prompts-core.yml"

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        assert wizard.plan is not None
        wizard.go("espanso")
        await settle(pilot)
        assert app.focused is app.screen.query_one("#setup-deploy", Button)
        assert list((espanso.root / "match").iterdir()) == []  # focused, not pressed
        target.write_text("matches: []\n", "utf-8")
        await pilot.press("enter")
        await settle(pilot)
        assert "changed since the preview" in str(wizard.query_one(".result", Static).render())

    drive(scenario, setup=_options(espanso, deploy=True))
    assert target.read_text("utf-8") == "matches: []\n"
    assert not (espanso.root / "match" / "prompts-llm.yml").exists()


def test_wizard_without_espanso_says_so(saved: Path, espanso: FakeRunner, tmp_path: Path) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        assert "Cannot read the match folder" in _text(app, "#setup-files")
        assert app.screen.query_one("#setup-deploy").disabled

    drive(scenario, setup=SetupOptions(launcher='/a"b/promptmend', standalone=True))


def test_first_run_opens_the_wizard_once(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        assert app.state is not None
        assert needs_setup(app.state)
        wizard.dismiss()
        app.reload()
        await settle(pilot)
        assert not isinstance(app.screen, SetupScreen)

    drive(scenario, first_run=True)


def test_first_run_skips_the_wizard_once_a_key_is_saved(saved: Path, espanso: FakeRunner) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", KEY)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        assert app.screen is app.main

    drive(scenario, first_run=True)


def test_setup_on_a_terminal_opens_the_wizard(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from promptmend.cli import app

    opened: list[SetupOptions] = []
    monkeypatch.setattr(common, "stdin_is_tty", lambda: True)
    monkeypatch.setattr(common, "stdout_is_tty", lambda: True)
    monkeypatch.setattr(ui_cmd, "open_setup", opened.append)
    result = CliRunner().invoke(app, ["setup", "--espanso-dir", "/x", "--no-restart"])
    assert result.exit_code == 0, result.output
    assert opened == [SetupOptions("/x", None, True, standalone=True)]
    # The other options prefill the wizard rather than switch to another mode (#244).
    args = ["--use", "local", "--profile", "general", "--output", "clipboard"]
    result = CliRunner().invoke(app, ["setup", *args, "--deploy", "--no-smoke-test"])
    assert result.exit_code == 0, result.output
    assert opened[1] == SetupOptions(
        standalone=True,
        use="local",
        profile="general",
        output="clipboard",
        deploy=True,
        smoke_test=False,
    )
    # --plain is --non-interactive: it prints the steps and opens nothing.
    monkeypatch.setattr(setup_cmd, "_deploy_step", lambda *a, **k: None)
    monkeypatch.setattr(smoke, "run", lambda p: smoke.SmokeResult(True, "", 1, "ok"))
    result = CliRunner().invoke(app, ["setup", "--plain"])
    assert result.exit_code == 0, result.output
    assert (
        "Triggers: cloud; profile: default; -il- and -ilm-: general (PROMPT_LOCAL_PROFILE); "
        "output: paste"
    ) in result.stdout
    assert len(opened) == 2


def test_wizard_options_prefill_and_skip_steps(
    saved: Path, espanso: FakeRunner, smoke_ok: list[str]
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        assert wizard.order == ["welcome", "use", "keys", "profile", "output", "done"]
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "use"
        # Preselected, not saved: Next saves it, as for a pick.
        assert _highlighted(app, "#setup-uses") == "local"
        assert config_store.read_settings().values == {}
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "keys"
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "profile"
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "output"
        assert _highlighted(app, "#setup-outputs") == "clipboard"
        await press(app, pilot, "#setup-next-step")
        # --profile general after local is PROMPT_LOCAL_PROFILE's default: not pinned.
        assert config_store.read_settings().values == {
            "PROMPT_LOCAL_ONLY": "true",
            "PROMPT_OUTPUT": "clipboard",
        }
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "\u2013 Match files: skipped (--no-deploy)" in summary
        assert "\u2013 Test: skipped (--no-smoke-test)" in summary
        # Left out of the steps, still on the rail, marked as Done lists them.
        assert list(_rail(app)) == list(setup_guide.STEPS.values())
        assert (_rail(app)["Espanso"], _rail(app)["Test"]) == ("\u2013", "\u2013")
        _agrees(app)

    drive(
        scenario,
        setup=_options(
            espanso,
            use="local",
            profile="general",
            output="clipboard",
            deploy=False,
            smoke_test=False,
        ),
    )
    assert smoke_ok == []


def test_needs_setup_false_without_a_plan(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        assert app.state is not None
        assert needs_setup(app.state)
        assert not needs_setup(dataclasses.replace(app.state, plan=None))

    drive(scenario)


def test_wizard_rail_marks_failed_skipped_and_not_reached(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        assert _rail(app) == {
            "Welcome": "▶",
            **{name: "" for step, name in setup_guide.STEPS.items() if step != "welcome"},
        }
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "cloud")
        await press(app, pilot, "#setup-next-step")  # no key typed: OPENROUTER_API_KEY missing
        rail = _rail(app)
        assert (rail["Welcome"], rail["Cloud or local"], rail["API keys"]) == ("✓", "✓", "✗")
        assert (rail["Profile"], rail["Output"], rail["Test"]) == ("▶", "", "")
        wizard.go("test")
        await settle(pilot)
        assert _rail(app)["Espanso"] == "✗"  # passed without deploying
        # Repainted when the facts change, not only on a move: here the plan read again.
        assert wizard.plan is not None
        steps = [dataclasses.replace(s, state=deploy.IN_SYNC) for s in wizard.plan.steps]
        wizard._show_plan(dataclasses.replace(wizard.plan, steps=steps), None, None)
        assert _rail(app)["Espanso"] == "✓"
        wizard._show_plan(None, None, "gone")
        assert _rail(app)["Espanso"] == "✗"
        wizard.go("done")
        await settle(pilot)
        rows = _agrees(app)
        assert [(r.label, r.mark) for r in rows] == [
            ("Triggers", "✓"),
            ("Profile", "✓"),
            ("Output", "✓"),
            ("OPENROUTER_API_KEY", "✗"),
            ("Match files", "✗"),
            ("Espanso", "✓"),
            ("Test", "\u2013"),
        ]

    drive(scenario, setup=_options(espanso))


def test_wizard_rail_follows_the_plan_and_the_test(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = iter([False, True])
    monkeypatch.setattr(
        smoke, "run", lambda p: smoke.SmokeResult(next(results), smoke.REPLY, 1, "stub")
    )

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        config_store.save_secret("OPENROUTER_API_KEY", KEY)
        app.reload()
        await settle(pilot)
        wizard.go("espanso")
        await settle(pilot)
        await press(app, pilot, "#setup-deploy")
        wizard.go("test")
        await settle(pilot)
        assert _rail(app)["Espanso"] == "✓"
        await press(app, pilot, "#setup-run-test")
        assert wizard.tested is False
        wizard.go("done")
        await settle(pilot)
        assert "✗ Test: failed (see the Test step)" in _text(app, "#setup-summary")
        assert _rail(app)["Test"] == "✗"
        _agrees(app)
        wizard.go("test")
        await settle(pilot)
        await press(app, pilot, "#setup-run-test")
        wizard.go("done")
        await settle(pilot)
        assert "✓ Test: passed" in _text(app, "#setup-summary")
        _agrees(app)

    drive(scenario, setup=_options(espanso))


def test_wizard_rail_and_done_agree_without_espanso(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "✗ Match files: Espanso's folder was not found" in summary
        assert "\u2013 Test: not run" in summary
        assert (_rail(app)["Espanso"], _rail(app)["Test"]) == ("✗", "\u2013")
        _agrees(app)

    drive(scenario, setup=SetupOptions(launcher='/a"b/promptmend', standalone=True))


def _quit_shown(app: ManageApp) -> bool | None:
    """Whether the footer shows Quit setup: True, greyed out (None) or hidden (False)."""
    active = app.screen.active_bindings.get("q")
    if active is None:
        return False
    assert active.binding.description == "Quit setup"
    return True if active.enabled else None


def test_wizard_quit_is_shown_on_every_step_and_quits(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        for step in wizard.order:
            wizard.go(step)
            await settle(pilot)
            # The keys step opens in its key field, which takes the letter.
            assert _quit_shown(app) is (step != "keys"), step
        wizard.go("output")
        await settle(pilot)
        await pilot.press("q")
        await settle(pilot)

    app = drive(scenario, setup=_options(espanso))
    assert app.return_code == 0  # as the Done step's Quit


def test_wizard_quit_is_hidden_in_a_key_field_and_refused_with_back_while_working(
    saved: Path, espanso: FakeRunner
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("keys")
        await settle(pilot)
        field = wizard.query_one("#setup-key-OPENROUTER_API_KEY", Input)
        # The field takes the letter, so the footer does not offer it.
        assert _quit_shown(app) is False
        await pilot.press("q")
        await settle(pilot)
        assert field.value == "q"
        assert isinstance(app.screen, SetupScreen)
        field.value = ""
        wizard.query_one("#setup-next-step", Button).focus()
        await settle(pilot)
        assert _quit_shown(app) is True
        assert app.screen.active_bindings["escape"].enabled
        wizard.working = True  # an install or the test is running
        await settle(pilot)
        assert _quit_shown(app) is None
        assert not app.screen.active_bindings["escape"].enabled
        await pilot.press("q", "escape")
        await settle(pilot)
        assert app.screen is wizard
        assert wizard.at == "keys"
        wizard.working = False
        await settle(pilot)
        assert _quit_shown(app) is True

    drive(scenario, setup=_options(espanso))


def test_wizard_quit_from_home_returns_to_it(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        await press(app, pilot, "#home-setup")
        wizard = _wizard(app)
        assert not wizard.query_one("#setup-open").display
        wizard.go("profile")
        await settle(pilot)
        assert _quit_shown(app) is True
        await pilot.press("q")
        await settle(pilot)
        assert app.screen is app.main
        # Escape on Welcome closes it too.
        await press(app, pilot, "#home-setup")
        assert _wizard(app).at == "welcome"
        await pilot.press("escape")
        await settle(pilot)
        assert app.screen is app.main

    app = drive(scenario)
    assert app.return_code is None


def test_wizard_done_follows_a_plan_read_that_fails_while_it_is_open(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full State landing on Done reads the plan again; when that read fails, the
    checklist changes with the rail, not the rail alone."""
    from promptmend import setup_flow

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        config_store.save_secret("OPENROUTER_API_KEY", KEY)
        wizard.go("espanso")
        await settle(pilot)
        await press(app, pilot, "#setup-deploy")
        wizard.go("done")
        await settle(pilot)
        assert "✓ Match files: deployed to " in _text(app, "#setup-summary")
        assert _rail(app)["Espanso"] == "✓"
        _agrees(app)

        def gone(*_: object) -> None:
            raise deploy.DeployError("espanso went away")

        monkeypatch.setattr(setup_flow, "read_plan", gone)
        app.reload()
        await settle(pilot)
        assert wizard.plan is None
        assert "✗ Match files: Espanso's folder was not found" in _text(app, "#setup-summary")
        assert _rail(app)["Espanso"] == "✗"
        _agrees(app)

    drive(scenario, setup=_options(espanso))


def test_wizard_says_the_match_folder_is_being_read(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("done")
        await settle(pilot)
        # As before the first read lands: no plan and no error yet.
        wizard.plan, wizard.plan_error = None, None
        wizard._repaint()
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "\u2026 Match files: the match folder is being read" in summary
        assert "not found" not in summary
        assert _rail(app)["Espanso"] == "\u2026"
        _agrees(app)

    drive(scenario, setup=_options(espanso))


# The API keys step by keys alone (#482): it opens in the field of the key the answer needs,
# where a paste lands and Enter goes on, saving it.
def test_wizard_keys_step_takes_a_pasted_key_and_enter(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await pilot.press("enter")
        await settle(pilot)
        await pilot.press("enter")  # cloud, the first choice
        await settle(pilot)
        assert wizard.at == "keys"
        field = wizard.query_one("#setup-key-OPENROUTER_API_KEY", Input)
        assert app.focused is field
        assert "https://openrouter.ai/keys" in _text(app, "#setup-line-OPENROUTER_API_KEY")
        field.post_message(events.Paste(KEY))
        await settle(pilot)
        assert field.value == KEY
        assert KEY not in app.export_screenshot()
        await pilot.press("enter")
        await settle(pilot)
        assert wizard.at == "profile"
        # Set now: Back opens the step on Next.
        await pilot.press("escape")
        await settle(pilot)
        assert wizard.at == "keys"
        assert app.focused is wizard.query_one("#setup-next-step")
        assert "openrouter.ai" not in _text(app, "#setup-line-OPENROUTER_API_KEY")

    app = drive(scenario, setup=_options(espanso), size=(80, 24))
    assert settings_service.load_layers()[0].entries["OPENROUTER_API_KEY"].value == KEY
    assert not any(KEY in entry.command or KEY in entry.message for entry in app.session)


@pytest.mark.parametrize(("answer", "opens_on"), [("cloud", "field"), ("local", "next")])
def test_wizard_keys_step_never_needs_a_key_to_go_on(
    saved: Path, espanso: FakeRunner, answer: str, opens_on: str
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        for _ in range(2):
            await pilot.press("enter")
            await settle(pilot)
        assert wizard.at == "keys"
        name = "setup-key-OPENROUTER_API_KEY" if opens_on == "field" else "setup-next-step"
        assert app.focused is not None
        assert app.focused.id == name
        await pilot.press("enter")
        await settle(pilot)
        assert wizard.at == "profile"

    drive(scenario, setup=_options(espanso, use=answer))


@pytest.mark.parametrize("name", ["OPENROUTER_API_KEY", "OPENAI_API_KEY"])
def test_wizard_keys_step_shows_the_focused_field_and_its_line(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """On the smallest common terminal, as the step opens and when it is opened again after
    it was scrolled: a paste never lands in a field nobody sees."""
    if name == "OPENAI_API_KEY":
        monkeypatch.setenv("PROMPT_PROVIDER", "openai")
        config_store.save_secret("OPENROUTER_API_KEY", KEY)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        step = wizard.query_one("#setup-keys", VerticalScroll)
        for left_at in ("top", "bottom", "top"):
            wizard.go("keys")
            await settle(pilot)
            await pilot.wait_for_animation()
            field = wizard.query_one(f"#setup-key-{name}")
            assert app.focused is field
            for widget in (field, wizard.query_one(f"#setup-line-{name}")):
                assert step.region.contains_region(widget.region), (left_at, widget)
            step.scroll_to(y=0 if left_at == "bottom" else step.max_scroll_y, animate=False)
            await settle(pilot)
            wizard.go("profile")
            await settle(pilot)

    drive(scenario, setup=_options(espanso), size=(80, 24))


def test_wizard_keys_step_opens_on_next_in_legacy_mode(espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        for _ in range(2):
            await pilot.press("enter")
            await settle(pilot)
        assert _wizard(app).at == "keys"
        assert app.focused is app.screen.query_one("#setup-next-step")

    drive(scenario, setup=_options(espanso))


def test_wizard_done_names_a_stopped_espanso(saved: Path, espanso: FakeRunner) -> None:
    """Deployed files are not enough: Done says no trigger runs yet (#482), and entering the
    Espanso step again notices that it was started."""
    espanso.answers["espanso status"] = deploy.CommandFailure(found=True, returncode=1)
    config_store.save_secret("OPENROUTER_API_KEY", KEY)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        wizard.go("espanso")
        await settle(pilot)
        await press(app, pilot, "#setup-deploy")
        wizard.go("done")
        await settle(pilot)
        summary = _text(app, "#setup-summary")
        assert "✓ Match files: deployed" in summary
        assert "✗ Espanso: not running: `espanso start`" in summary
        assert _text(app, "#setup-next").startswith("Get Espanso running first")
        _agrees(app)
        assert _rail(app)["Espanso"] == "✗"
        espanso.answers["espanso status"] = "espanso is running"
        wizard.go("output")
        await settle(pilot)
        await pilot.press("enter")
        await settle(pilot)
        assert wizard.at == "espanso"
        wizard.go("done")
        await settle(pilot)
        assert "✓ Espanso: running" in _text(app, "#setup-summary")
        assert _text(app, "#setup-next").startswith("Try it")
        assert _rail(app)["Espanso"] == "✓"

    drive(scenario, setup=_options(espanso))


def test_wizard_done_names_a_missing_local_model(
    saved: Path, espanso: FakeRunner, ollama_models: list[str]
) -> None:
    ollama_models.clear()

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        await press(app, pilot, "#setup-next-step")
        await _pick(app, pilot, "#setup-uses", "local")
        wizard.go("done")
        await settle(pilot)
        line = "✗ Local model: -il- needs a model that Ollama does not have: `ollama pull qwen3:8b`"
        assert line in _text(app, "#setup-summary")
        assert _rail(app)["Cloud or local"] == "✗"
        _agrees(app)
        # Pulled while setup is open: moving on to Done asks again.
        ollama_models.append("qwen3:8b")
        wizard.go("test")
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == "done"
        assert "✓ Local model: Ollama answers (-il-)" in _text(app, "#setup-summary")

    drive(scenario, setup=_options(espanso))


def test_wizard_espanso_step_reads_again_once(saved: Path, espanso: FakeRunner) -> None:
    """Entering the step finds an Espanso installed since; while that read runs, entering it
    again starts no other."""
    blocked, answers = BlockedLoad(), espanso.answers
    espanso.answers = {}  # as on a machine without Espanso

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        files = _text(app, "#setup-files")
        assert "espanso was not found" in files
        assert "https://espanso.org/install/" in files
        espanso.answers = answers
        app.loader = blocked
        wizard.go("output")
        await pilot.pause()
        for _ in range(3):
            await pilot.press("enter")
            await until(pilot, lambda: wizard.at == "espanso")
            await pilot.press("escape")
            await until(pilot, lambda: wizard.at == "output")
            await until(pilot, lambda: isinstance(app.focused, OptionList))
        await pilot.press("enter")
        await until(pilot, lambda: blocked.calls > 0)
        assert wizard.at == "espanso"  # never held up by the read
        blocked.release.set()
        await settle(pilot)
        assert blocked.calls == 1
        files = _text(app, "#setup-files")
        assert f"Match folder: {espanso.root / 'match'}" in files
        assert "espanso.org" not in files
        assert not wizard.query_one("#setup-deploy").disabled

    drive(scenario, setup=SetupOptions(standalone=True))


async def _walk(app: ManageApp, pilot: Pilot[int], step: str) -> SetupScreen:
    wizard = _wizard(app)
    wizard.go(step)
    await settle(pilot)
    return wizard


def test_wizard_folder_and_launcher_hold_for_the_whole_interface(
    saved: Path, espanso: FakeRunner, tmp_path: Path
) -> None:
    """`setup --espanso-dir X --launcher Y`: the checks, the Triggers tab's Deploy and Detach
    and a setup opened again use X and Y, not only the wizard's own Deploy, and each command
    shown names them."""
    other = tmp_path / "other espanso"
    (other / "match").mkdir(parents=True)
    launcher = str(tmp_path / "bin" / "other")
    options = SetupOptions(
        espanso_dir=str(other), launcher=launcher, no_restart=True, standalone=True
    )
    expected = teach.equivalent(
        "espanso", "deploy", "--espanso-dir", str(other), "--launcher", launcher
    )

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        def planned() -> deploy.Plan:
            assert app.state is not None
            assert app.state.plan is not None
            return app.state.plan

        assert planned().espanso_dir == other.resolve()
        assert planned().launcher == deploy.launcher_text(launcher)
        wizard = await _walk(app, pilot, "done")
        assert f"not deployed: `{expected}`" in _text(app, "#setup-summary")
        await _walk(app, pilot, "espanso")
        await press(app, pilot, "#setup-deploy")
        assert app.session[-1].command == expected
        assert planned().in_sync
        assert app.state is not None
        assert app.state.report.check("match_files").status == doctor.OK  # type: ignore[union-attr]
        wizard.dismiss()
        await settle(pilot)
        app.open_setup()
        await settle(pilot)
        again = _wizard(app)
        assert (again.options.espanso_dir, again.options.launcher) == (str(other), launcher)
        assert again.options.no_restart
        assert not again.options.standalone
        again.dismiss()
        await settle(pilot)
        await pilot.press("4")
        await settle(pilot)
        await press(app, pilot, "#detach")
        await press(app, pilot, "#submit")
        assert app.session[-1].command == teach.equivalent(
            "espanso", "detach", "--espanso-dir", str(other)
        )
        assert [p.name for p in (other / "match").iterdir()] == ["prompts-core.yml"]
        await press(app, pilot, "#deploy")
        await press(app, pilot, "#submit")
        assert app.session[-1].command == expected

    drive(scenario, setup=options)
    assert (other / "match" / "prompts-llm.yml").is_file()
    assert list((espanso.root / "match").iterdir()) == []


@pytest.mark.parametrize("size", [(120, 50), (80, 24)])
def test_wizard_a_double_click_answers_one_step(
    saved: Path, espanso: FakeRunner, size: tuple[int, int]
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = await _walk(app, pilot, "profile")

        def last(selector: str) -> tuple[int, int]:
            """A place on the last choice, however many lines each takes."""
            return 3, wizard.query_one(selector).size.height - 1

        # The Output step's list is in the same place as the Profile step's.
        assert await pilot.double_click("#setup-profiles", offset=last("#setup-profiles"))
        await settle(pilot)
        assert wizard.at == "output"
        # A later click answers it.
        assert await pilot.click("#setup-outputs", offset=last("#setup-outputs"))
        await settle(pilot)
        assert wizard.at == "espanso"

    drive(scenario, setup=_options(espanso), size=size)
    assert config_store.read_settings().values["PROMPT_PROFILE"] == "general"


@pytest.mark.parametrize("size", [(120, 50), (80, 24)])
def test_wizard_a_double_click_on_next_goes_one_step(
    saved: Path, espanso: FakeRunner, size: tuple[int, int]
) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = await _walk(app, pilot, "profile")
        button = wizard.query_one("#setup-next-step").region
        await double_click(app, pilot, button.x + 3, button.y + 1)
        assert wizard.at == "output"

    drive(scenario, setup=_options(espanso), size=size)


def test_wizard_done_says_what_its_trigger_still_needs(saved: Path, espanso: FakeRunner) -> None:
    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        await _walk(app, pilot, "done")
        assert _text(app, "#setup-next").startswith(
            "First fix OPENROUTER_API_KEY and Match files (✗ above). Then try it: "
        )
        config_store.save_secret("OPENROUTER_API_KEY", KEY)
        await _walk(app, pilot, "espanso")
        await press(app, pilot, "#setup-deploy")
        await _walk(app, pilot, "done")
        assert _text(app, "#setup-next").startswith("Try it: ")

    drive(scenario, setup=_options(espanso))


def test_wizard_done_a_key_its_trigger_does_not_need_holds_nothing_back(
    saved: Path, espanso: FakeRunner
) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", KEY)
    config_store.save_settings(config_store.read_settings(), {"PROMPT_PROVIDER": "anthropic"})

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        await _walk(app, pilot, "espanso")
        await press(app, pilot, "#setup-deploy")
        await _walk(app, pilot, "done")
        assert "✗ ANTHROPIC_API_KEY" in _text(app, "#setup-summary")
        assert _text(app, "#setup-next").startswith("Try it: ")

    drive(scenario, setup=_options(espanso))


def test_wizard_deploy_before_the_folder_is_read_says_so(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    read = setup_flow.read_plan

    def slow(espanso_dir: str | None, launcher: str | None) -> tuple[deploy.Plan, str | None]:
        assert release.wait(10)
        return read(espanso_dir, launcher)

    monkeypatch.setattr(setup_flow, "read_plan", slow)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = _wizard(app)
        try:
            wizard.go("espanso")
            await pilot.pause()
            wizard.query_one("#setup-deploy", Button).press()
            await pilot.pause()
            assert _text(app, ".result") == setup_wizard.STILL_READING
        finally:
            release.set()
        await settle(pilot)
        assert list((espanso.root / "match").iterdir()) == []  # not queued
        await press(app, pilot, "#setup-deploy")
        assert "Espanso restarted" in _text(app, ".result")

    drive(scenario, settled=False, setup=_options(espanso))


@pytest.mark.parametrize("failure", ["refused", "read-only"])
def test_wizard_says_which_key_was_saved_when_the_next_is_not(
    saved: Path, espanso: FakeRunner, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    first, second = config.secret_names()[:2]
    save = config_store.save_secret

    def one(name: str, value: str) -> None:
        if name == second and failure == "read-only":
            _refuse()
        save(name, value)

    monkeypatch.setattr(config_store, "save_secret", one)

    async def scenario(app: ManageApp, pilot: Pilot[int]) -> None:
        wizard = await _walk(app, pilot, "keys")
        fields = [wizard.query_one(f"#setup-key-{n}", Input) for n in (first, second)]
        fields[0].value = KEY
        fields[1].value = "two words" if failure == "refused" else f"{KEY}ab"
        await press(app, pilot, "#setup-next-step")
        assert wizard.at == ("keys" if failure == "refused" else "profile")
        result = _text(app, ".result")
        assert f"{first} saved" in result
        assert result.splitlines()[1].startswith("error: ")
        assert f"{second} was not saved" in result
        assert fields[0].value == ""  # saved: never sent again
        assert fields[1].value != ""
        assert f"{first}: set" in _text(app, f"#setup-line-{first}")
        assert wizard.unsaved == (set() if failure == "refused" else {second})

    app = drive(scenario, setup=_options(espanso))
    assert settings_service.load_layers()[0].entries[first].value == KEY
    assert app.session[-1].command == (
        f"promptmend secrets set {first}; promptmend secrets set {second}"
    )
