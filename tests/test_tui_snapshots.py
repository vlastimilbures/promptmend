"""SVG snapshots of every tab of the interface (#93), from a fixed State at a fixed terminal
size and theme, compared with the committed SVGs in tests/snapshots/. The Home and Try snapshots
are also the README's screenshots (docs/interface.svg, docs/try.svg).

After an intended change, regenerate and review them:

    UPDATE_SNAPSHOTS=1 uv run pytest tests/test_tui_snapshots.py

Linux and macOS only: Windows renders the same screens, but its snapshots were never checked,
so its Pilot tests (tests/test_tui.py) cover it instead.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import sys
from collections.abc import Callable
from datetime import timedelta, timezone
from pathlib import Path

import pytest
from textual.widgets import Button
from tui_module import HOME, UPDATE, VERSION, fixed_state, quick_of

from promptmend import update_check
from promptmend.commands import usage
from promptmend.tui import app as app_module
from promptmend.tui import brand, home
from promptmend.tui.app import HIGH_CONTRAST, ManageApp
from promptmend.tui.setup_wizard import SetupOptions, SetupScreen
from promptmend.tui.state import State

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="snapshots are kept for Linux and macOS only (#93)"
)

REPO = Path(__file__).resolve().parents[1]
SNAPSHOTS = Path(__file__).parent / "snapshots"
README_SHOTS = {"home": REPO / "docs" / "interface.svg", "try": REPO / "docs" / "try.svg"}
SIZE = (110, 36)


def quick_fixed_state(group_by: str = "trigger") -> State:
    return quick_of(fixed_state(group_by))


@pytest.fixture(autouse=True)
def fixed_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """The paths a pane reads itself (the history file, the profile folder) are fixed too,
    and so is the version in the header."""
    monkeypatch.setattr(app_module, "installed_version", lambda: VERSION)
    monkeypatch.setattr(home, "installed_version", lambda: VERSION)
    # About's runtime line (#112) differs by CI runner.
    monkeypatch.setattr(brand, "runtime", lambda: {"python": "3.14.0", "textual": "8.2.8"})
    monkeypatch.delenv("PROMPTMEND_ENV")
    monkeypatch.setenv("XDG_CONFIG_HOME", f"{HOME}/.config")
    monkeypatch.setenv("XDG_DATA_HOME", f"{HOME}/.local/share")
    # The last runs' local time, whatever the runner's zone.
    monkeypatch.setattr(usage, "local_zone", lambda: timezone(timedelta(hours=2)))


def _normalize(svg: str) -> str:
    return "\n".join(line.rstrip() for line in svg.splitlines()) + "\n"


def _check(name: str, svg: str, *also: Path) -> None:
    svg = _normalize(svg)
    targets = [SNAPSHOTS / f"{name}.svg", *also]
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(svg, encoding="utf-8", newline="\n")
        return
    for target in targets:
        assert target.is_file(), f"{target} is missing; run UPDATE_SNAPSHOTS=1"
        assert target.read_text("utf-8") == svg, (
            f"{target.name} differs: review the change, then regenerate with "
            "UPDATE_SNAPSHOTS=1 uv run pytest tests/test_tui_snapshots.py"
        )


def _shoot(
    key: str | None,
    theme: str | None = None,
    loader: Callable[[str], State] = fixed_state,
    size: tuple[int, int] = SIZE,
    setup: int | None = None,
    keys: tuple[str, ...] = (),
    press: str | None = None,
) -> str:
    # With ``setup``, the setup wizard as `setup` opens it, moved on that many steps.
    options = SetupOptions(standalone=True) if setup is not None else None
    # The first stage is the same fixed State's (#317), never a read of this machine.
    app = ManageApp(
        loader=lambda g, _first: loader(g),
        quick_loader=lambda g: quick_of(loader(g)),
        setup=options,
    )
    # The active tab's underline slides into place; a snapshot must not catch it midway.
    app.animation_level = "none"
    shots: list[str] = []

    async def main() -> None:
        async with app.run_test(size=size) as pilot:
            for _ in range(3):
                await pilot.pause()
                await app.workers.wait_for_complete()
            if theme:
                app.theme = theme
            if key:
                await pilot.press(key)
            # Keys pressed on the tab ``key`` opened, each settled before the shot.
            for pressed in keys:
                await pilot.press(pressed)
                await pilot.pause()
            if press:
                button = app.screen.query_one(press, Button)
                # No pressed look: it lasts a moment, so the shot would depend on the
                # runner's speed.
                button.active_effect_duration = 0
                button.action_press()
                await pilot.pause()
            for _ in range(setup or 0):
                # The action, not Button.press(): a pressed button keeps its active style
                # for a moment, so a shot would depend on the runner's speed.
                wizard = app.screen
                assert isinstance(wizard, SetupScreen)
                wizard.action_next()
                for _ in range(3):
                    await pilot.pause()
                    await app.workers.wait_for_complete()
            await pilot.pause()
            shots.append(app.export_screenshot(title=brand.NAME))

    asyncio.run(main())
    return shots[0]


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("home", "1"),
        ("profiles", "3"),
        ("triggers", "4"),
        ("history", "5"),
        ("diagnostics", "6"),
        ("try", "7"),
    ],
)
def test_snapshot(name: str, key: str) -> None:
    _check(name, _shoot(key), *([README_SHOTS[name]] if name in README_SHOTS else []))


# The Settings list (#199, Mockup A and D): the output switched to the clipboard and a
# persona set (shown only as set), at 80 and 70 columns, its list focused on the first row.
def settings_state(group_by: str = "trigger") -> State:
    extra = {"PROMPT_OUTPUT": "clipboard", "PROMPT_PERSONA": "I am a snapshot persona."}
    return fixed_state(group_by, extra=extra)


@pytest.mark.parametrize(("name", "size"), [("settings", (80, 24)), ("settings-70", (70, 24))])
def test_snapshot_settings(name: str, size: tuple[int, int]) -> None:
    svg = _shoot("2", loader=settings_state, size=size)
    assert "snapshot persona" not in svg
    _check(name, svg)


# The Settings list with the Advanced fold open (#389): End puts the cursor on the fold line,
# Enter opens it, which scrolls the line to the top with the advanced rows below it.
def test_snapshot_settings_advanced() -> None:
    _check(
        "settings-advanced",
        _shoot("2", loader=settings_state, size=(80, 24), keys=("end", "enter")),
    )


# The Settings list in the high-contrast theme (#388): the filled dot in its accent, nothing
# dimmed but the word `default`.
def test_snapshot_settings_high_contrast() -> None:
    _check("settings-high-contrast", _shoot("2", HIGH_CONTRAST.name, settings_state, (80, 24)))


# The setup wizard: the first step, the cloud-or-local question and the output choice (each
# whole at 80x24), and the last step.
@pytest.mark.parametrize(
    ("name", "steps", "size"),
    [
        ("setup-welcome", 0, SIZE),
        ("setup-use", 1, (80, 24)),
        ("setup-output", 4, (80, 24)),
        ("setup-done", 7, SIZE),
    ],
)
def test_snapshot_setup(name: str, steps: int, size: tuple[int, int]) -> None:
    _check(name, _shoot(None, size=size, setup=steps))


def test_snapshot_high_contrast() -> None:
    _check("home-high-contrast", _shoot("1", HIGH_CONTRAST.name))


# Home on the smallest common terminal (#112): a row's text is cut, never wrapped.
def test_snapshot_home_80_columns() -> None:
    _check("home-80", _shoot("1", size=(80, 24)))


# The header's status pill comes first (#174), so a 70-column terminal still shows it.
def test_snapshot_home_70_columns() -> None:
    _check("home-70", _shoot("1", size=(70, 24)))


# The Try tab at 80 and 70 columns (#394): all seven tabs, the four compact pickers in one row
# with no value wrapped, and Quit in the footer.
@pytest.mark.parametrize(("name", "size"), [("try-80", (80, 24)), ("try-70", (70, 24))])
def test_snapshot_try_narrow(name: str, size: tuple[int, int]) -> None:
    _check(name, _shoot("7", size=size))


# The Triggers tab at 80 columns (#396): a value a setting supplies has the setting's name on
# a second line, so the State column stays on screen; every trigger's row is in the table.
# The Checks tab at 70 columns: the Test call's button row whole under the routes table.
@pytest.mark.parametrize(
    ("name", "key", "size"),
    [
        ("triggers-80", "4", (80, 24)),
        ("diagnostics-70", "6", (70, 24)),
        ("profiles-80", "3", (80, 24)),
    ],
)
def test_snapshot_narrow_tabs(name: str, key: str, size: tuple[int, int]) -> None:
    _check(name, _shoot(key, size=size))


# The Profiles tab's dialogs (#545), whole at 80x24; Enter on the row's button opens each.
@pytest.mark.parametrize("name", ["new-profile", "set-profile"])
def test_snapshot_profile_dialogs(name: str) -> None:
    _check(name, _shoot("3", size=(80, 24), press=f"#{name}"))


def test_snapshot_about() -> None:
    _check("about", _shoot("a"))


# A newer release (#197): Home's Version row as `new`, at 80 and 70 columns, and About with
# the update command for the snapshot's install channel (uv).
def available_state(group_by: str = "trigger") -> State:
    newer = update_check.UpdateStatus(update_check.AVAILABLE, "0.26.0", UPDATE.checked_at)
    return dataclasses.replace(fixed_state(group_by), update=newer)


@pytest.mark.parametrize(
    ("name", "size"), [("home-available", (80, 24)), ("home-available-70", (70, 24))]
)
def test_snapshot_home_update_available(name: str, size: tuple[int, int]) -> None:
    _check(name, _shoot("1", loader=available_state, size=size))


def test_snapshot_about_update_available() -> None:
    _check("about-available", _shoot("a", loader=available_state))


# The first stage (#317): Home and the Triggers tab while the checks still run, from a loader
# whose full State is the quick one, so the shot never races a second stage. The slow rows say
# `checking`, and Show diff, Deploy and Detach wait (disabled).
@pytest.mark.parametrize(("name", "key"), [("home-quick", "1"), ("triggers-quick", "4")])
def test_snapshot_quick_stage(name: str, key: str) -> None:
    _check(name, _shoot(key, loader=quick_fixed_state))
