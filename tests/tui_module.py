"""What the interface's test files share: driving the app through Pilot, and the fixed State
the snapshots, Home and the Try tab are shown from."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from textual import events
from textual.message_pump import MessagePump
from textual.pilot import Pilot
from textual.widgets import Button
from textual.worker import WorkerCancelled

from promptmend import assets, deploy, doctor, update_check
from promptmend.config import ConfigLayers
from promptmend.history import LastRun, StatsRow
from promptmend.prompt_builder import UserProfile
from promptmend.tui.app import ManageApp
from promptmend.tui.state import CHECKING, QUICK, State, gather

if TYPE_CHECKING:
    from textual.app import App

# Built at runtime, so no key-shaped literal lands in the repo (gitleaks).
KEY = "sk-or-v1-" + "cd34" * 16
SIZE = (120, 50)


_textual_pause, _textual_press = Pilot.pause, Pilot.press


async def _delivered(pilot: Pilot[Any]) -> None:
    """Return once every widget is mounted and laid out and every message handled. Textual's
    own waits end sooner on a stalled runner: pause() waits until the process looks idle,
    press() for one round of messages, while a pressed button's message is passed on from
    widget to widget, a tab's pane is still being built, or the timer that lays the screen out
    is late (#557)."""

    def nodes() -> list[MessagePump]:
        return [pilot.app, *pilot.app.screen.walk_children(with_self=True)]

    def busy(among: list[MessagePump]) -> bool:
        screen = pilot.app.screen
        laid_out = not (screen._layout_required or screen._scroll_required or screen._callbacks)
        return not laid_out or any(node.message_queue_size for node in among)

    # Each round lays the screen out and waits for every widget to handle what it has. The last
    # one starts and ends with nothing to do and adds no widget. Bounded, as a widget may post
    # for ever.
    for _ in range(100):
        before = nodes()
        waiting = busy(before)
        pilot.app.screen._on_timer_update()
        await pilot._wait_for_screen()
        if not waiting and nodes() == before and not busy(before):
            return


async def _pause(self: Pilot[Any], delay: float | None = None) -> None:
    await _textual_pause(self, delay)
    if delay is None:
        await _delivered(self)


async def _press(self: Pilot[Any], *keys: str) -> None:
    await _textual_press(self, *keys)
    await _delivered(self)


# On the class, as Textual builds the Pilot itself and its click() ends with a pause().
Pilot.pause = _pause  # type: ignore[method-assign]
Pilot.press = _press  # type: ignore[method-assign]


async def settle(pilot: Pilot[int]) -> None:
    """Let every worker (the state load, an action) and what it set off finish."""
    for _ in range(4):
        await pilot.pause()
        # A newer state load cancels an older one (exclusive group "load"), as a deploy's
        # early reload and _done()'s do on a slow runner (#215): that one never completes.
        waits = [worker.wait() for worker in pilot.app.workers]
        # Bounded (#375): a worker that never ends fails here with every thread's stack.
        try:
            results = await asyncio.wait_for(asyncio.gather(*waits, return_exceptions=True), 30)
        except TimeoutError:
            raise AssertionError(f"a worker never ended\n{threads_now(pilot.app)}") from None
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, WorkerCancelled):
                raise result
    # A new focus scrolls into sight with an animation, which outlasts pause() on a slow runner.
    await pilot.wait_for_scheduled_animations()


def drive(
    scenario: Callable[[ManageApp, Pilot[int]], Awaitable[None]],
    *,
    settled: bool = True,
    size: tuple[int, int] = SIZE,
    **kwargs: Any,
) -> ManageApp:
    """Run ``scenario`` on a ManageApp(**kwargs) in a ``size`` terminal, once every load has
    ended (``settled``) or at once (a scenario whose loader blocks waits itself, see
    until())."""
    app = ManageApp(**kwargs)

    async def main() -> None:
        async with app.run_test(size=size) as pilot:
            if settled:
                await settle(pilot)
            await scenario(app, pilot)
            # A check still on its way would land while run_test() tears the screens down,
            # which repaints a pane whose widgets are gone (#350): it lands here first.
            if app.state is not None and app.state.pending is not None:
                await landed(app, pilot)

    asyncio.run(main())
    return app


async def landed(app: ManageApp, pilot: Pilot[int]) -> State:
    """Wait (pausing, at most ~10 s) until the late update check is on screen."""
    for _ in range(1000):
        if app.state is not None and app.state.update.state != update_check.CHECKING:
            return app.state
        await pilot.pause(0.01)
    raise AssertionError("the update check never landed")


def threads_now(app: App[Any] | None = None) -> str:
    """Every thread's stack (and the app's workers): what a wait that never ended was held by,
    for a CI run no one can step through (the Windows 3.12 runs of #317)."""
    import sys
    import threading
    import traceback

    frames = sys._current_frames()
    parts: list[str] = []
    for thread in threading.enumerate():
        frame = frames.get(thread.ident or -1)
        stack = "".join(traceback.format_stack(frame)) if frame else "  (no frame)\n"
        parts.append(f"--- thread {thread.name!r} daemon={thread.daemon}\n{stack}")
    if app is not None:
        workers = [f"{w.group}/{w.name}: {w.state.name}" for w in app.workers]
        parts.append(f"--- workers {workers}")
    return "\n".join(parts)


async def until(
    pilot: Pilot[int], done: Callable[[], bool], why: Callable[[], object] = lambda: ""
) -> None:
    """Pause (at most ~10 s of pauses) until ``done()``: for a scenario whose full load is
    blocked, which settle() would wait for. ``why()`` says what was seen when it never is,
    followed by every thread's stack."""
    for _ in range(1000):
        if done():
            return
        await pilot.pause(0.01)
    raise AssertionError(f"never happened: {why()}\n{threads_now(pilot.app)}")


class BlockedLoad:
    """gather(), held until released: the full stage of a slow doctor and plan."""

    def __init__(self) -> None:
        import threading

        self.release = threading.Event()
        self.calls = 0
        self.firsts: list[State | None] = []

    def __call__(self, group_by: str, first: State | None = None) -> State:
        self.calls += 1
        self.firsts.append(first)
        assert self.release.wait(10), f"never released\n{threads_now()}"
        return gather(group_by, first)


async def press(app: ManageApp, pilot: Pilot[int], selector: str) -> None:
    app.screen.query_one(selector, Button).press()
    await settle(pilot)


def on_screen(app: ManageApp, selector: str) -> bool:
    """Whether the whole of a widget is in sight, not scrolled or cut away."""
    screen = app.screen
    shown = screen.find_widget(screen.query_one(selector))
    return bool(shown.region) and shown.visible_region == shown.region


def tab_changes(app: ManageApp) -> list[str]:
    """Every value TabbedContent.active takes from now on."""
    from textual.widgets import TabbedContent

    changes: list[str] = []

    def changed(tab: str) -> None:
        changes.append(tab)

    app.main.watch(app.main.query_one(TabbedContent), "active", changed, init=False)
    return changes


HOME = "/home/me"
ESPANSO = Path(f"{HOME}/.config/espanso")
LAUNCHER = f"{HOME}/.local/bin/promptmend"
# The header's version (#112), pinned so a release regenerates no snapshot: the release that
# ships the README's screenshots.
VERSION = "0.25.0"
# The update check (#197), pinned: this is the latest release, so no snapshot asks pypi.org or
# changes when a newer release comes out.
UPDATE = update_check.UpdateStatus(update_check.LATEST, VERSION, "2026-10-07T09:00:00+00:00")
_MESSAGES = {
    "version": (doctor.INFO, f"promptmend {VERSION}"),
    "cli": (doctor.INFO, f"running {LAUNCHER}"),
    "install": (doctor.OK, f"uv: {LAUNCHER}"),
    "path_shadow": (doctor.OK, f"`promptmend` on PATH is the installed launcher {LAUNCHER}"),
    "config": (doctor.OK, f"valid (saved: {HOME}/.config/promptmend/config.toml)"),
    "keys": (doctor.OK, "OPENROUTER_API_KEY: set, ANTHROPIC_API_KEY: not set"),
    "persona": (doctor.OK, "PROMPT_PERSONA matches no data-protection pattern"),
    "espanso": (doctor.OK, f"running (config: {ESPANSO})"),
    "match_files": (doctor.WARN, "some files are not ours as deployed"),
    "launcher": (doctor.OK, f"the deployed matches call {LAUNCHER}"),
    "history": (doctor.OK, f"57 call(s) recorded in {HOME}/.local/share/promptmend"),
    "sqlite": (doctor.OK, "SQLite 3.51.3"),
    "clipboard": (doctor.INFO, "skipped (--no-clipboard)"),
    "profiles": (doctor.OK, "PROMPT_PROFILE default resolves"),
    "local_servers": (
        doctor.INFO,
        "-il- needs Ollama: no answer at OLLAMA_BASE_URL; LM Studio answers (-ilm-)",
    ),
}
_DATA: dict[str, dict[str, Any]] = {
    "install": {"channel": "uv", "launcher": LAUNCHER, "editable": False},
    "espanso": {"found": True, "running": True, "query_failed": False},
    "history": {"lost_writes": 0, "last_lost_utc": None, "tracking_incomplete": False},
    "sqlite": {"version": "3.51.3", "wal_reset_bug": False, "journal_mode": "wal"},
    "local_servers": {
        "servers": {
            "ollama": {"answers": False, "triggers": ["-il-"]},
            "lmstudio": {"answers": True, "triggers": ["-ilm-"]},
        },
        "deployed": True,
    },
}
_STATES = {
    "prompts-core.yml": deploy.IN_SYNC,
    "prompts-llm.yml": deploy.MODIFIED,
    "prompts-template.yml": deploy.IN_SYNC,
}


def _stats() -> list[StatsRow]:
    def tokens(inputs: int | None, output: int | None) -> dict[str, int | None]:
        return {
            "input_uncached": inputs,
            "cache_read": None,
            "cache_write": None,
            "output": output,
            "reasoning": None,
        }

    return [
        StatsRow(
            "-i-",
            42,
            43,
            "2026-10-04T09:12:31.000000Z",
            1840.0,
            3120.0,
            tokens(52_400, 9_150),
            reported={"credits": Decimal("0.0412")},
        ),
        StatsRow(
            "-ip-",
            9,
            9,
            "2026-10-03T16:40:02.000000Z",
            6210.0,
            9480.0,
            tokens(11_300, 6_020),
            reported={"credits": Decimal("0.0870")},
            unknown_cost_attempts=1,
        ),
        StatsRow(
            "-il-",
            6,
            6,
            "2026-10-01T08:05:44.000000Z",
            4105.0,
            5230.0,
            tokens(None, None),
            not_applicable_attempts=6,
        ),
    ]


def _runs() -> list[LastRun]:
    """The History tab's last runs: a timeout, a retry that passed, a persona run."""
    return [
        LastRun(
            "2026-10-04T09:12:31.000000Z",
            "espanso_managed",
            "-i-",
            "improve",
            "default",
            "error_marker",
            30012.0,
            1,
            "openrouter",
            "google/gemini-3.5-flash-lite",
            "timeout",
        ),
        LastRun(
            "2026-10-04T09:10:02.000000Z",
            "espanso_managed",
            "-il-",
            "improve",
            "default",
            "ok",
            4105.0,
            2,
            "ollama",
            "qwen3:8b",
            None,
        ),
        LastRun(
            "2026-10-03T16:40:02.000000Z",
            "espanso_managed",
            "-p-",
            "persona",
            None,
            "ok",
            3.0,
            0,
            None,
            None,
            None,
        ),
    ]


def fixed_state(
    group_by: str = "trigger",
    extra: dict[str, str] | None = None,
) -> State:
    environ = {
        "XDG_CONFIG_HOME": f"{HOME}/.config",
        "HOME": HOME,
        # Built at runtime, so no key-shaped literal lands in the repo; shown only as "set".
        "OPENROUTER_API_KEY": "-".join(("snapshot", "key")),
        **(extra or {}),
    }
    layers = ConfigLayers.resolve(environ, strict=False)
    report = doctor.Report(
        tuple(
            doctor.Check(id_, status, message, _DATA.get(id_, {}))
            for id_, (status, message) in _MESSAGES.items()
        )
    )
    steps = [
        deploy.FileStep(name, ESPANSO / "match" / name, state, None, "", True, None)
        for name, state in _STATES.items()
    ]
    plan = deploy.Plan(
        ESPANSO,
        LAUNCHER,
        steps,
        deploy.Manifest(Path("manifest.json")),
        yours=[ESPANSO / "match" / "base.yml"],
    )
    profiles = [UserProfile("mine", Path(f"{HOME}/.config/promptmend/profiles/mine.md"), "added")]
    return State(
        layers=layers,
        settings=layers.settings(),
        report=report,
        triggers=assets.triggers(),
        plan=plan,
        plan_error=None,
        profiles=profiles,
        group_by=group_by,
        stats=_stats(),
        runs=_runs(),
        stats_error=None,
        update=UPDATE,
    )


def quick_of(state: State) -> State:
    """``state``'s first stage (#317), as state.quick() reads it: the settings, profiles and
    triggers, nothing of doctor, the plan or the stats."""
    return dataclasses.replace(
        state,
        report=doctor.Report(()),
        plan=None,
        plan_error=None,
        stats=[],
        runs=[],
        stats_error=None,
        update=CHECKING,
        pending=None,
        stage=QUICK,
    )


def _report(state: State, **statuses: str) -> doctor.Report:
    """The fixed report with some checks' statuses (and messages) replaced."""
    return doctor.Report(
        tuple(
            dataclasses.replace(c, status=statuses[c.id], message=f"{c.id} says so")
            if c.id in statuses
            else c
            for c in state.report.checks
        )
    )


def _plan(state: State, **states: str) -> deploy.Plan:
    assert state.plan is not None
    steps = [
        dataclasses.replace(s, state=states.get(s.name, deploy.IN_SYNC)) for s in state.plan.steps
    ]
    return dataclasses.replace(state.plan, steps=steps)


def ready() -> State:
    """Every check ok and every match file in sync."""
    state = fixed_state()
    return dataclasses.replace(
        state, report=_report(state, match_files=doctor.OK), plan=_plan(state)
    )


def _with_env(state: State, **environ: str) -> State:
    base = {"XDG_CONFIG_HOME": "/home/me/.config", "HOME": "/home/me", **environ}
    layers = ConfigLayers.resolve(base, strict=False)
    return dataclasses.replace(state, layers=layers, settings=layers.settings())


async def double_click(app: ManageApp, pilot: Pilot[int], x: int, y: int) -> None:
    """A double click at (x, y) whose first click has already changed the screen when the
    second one lands, which pilot.double_click() is too fast for."""

    async def click() -> None:
        for kind in (events.MouseDown, events.MouseUp):
            app.post_message(
                kind(
                    widget=None,
                    x=x,
                    y=y,
                    delta_x=0,
                    delta_y=0,
                    button=1,
                    shift=False,
                    meta=False,
                    ctrl=False,
                    screen_x=x,
                    screen_y=y,
                )
            )
        await settle(pilot)

    pause = ManageApp.CLICK_CHAIN_TIME_THRESHOLD
    ManageApp.CLICK_CHAIN_TIME_THRESHOLD = 60  # however slow the runner, both clicks are one chain
    try:
        await click()
        await click()
    finally:
        ManageApp.CLICK_CHAIN_TIME_THRESHOLD = pause
