"""The Checks tab (id `diagnostics`): the provider routes, the settings layers and every
doctor check, and the Test call under the routes: `improve` on a provider the person picks
against a stub on 127.0.0.1 with a placeholder key (smoke.run(), as setup's Test step), never
a real provider or the real key (#396: moved here from the Settings tab). The interface's
other stub runs are setup's Test step, the Try tab's Dry run and Time start-up beside it, which
measures what `doctor --timing` does. Both need only the settings, so they work on the quick
State too."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.widgets import Button, DataTable, Static

from .. import doctor, smoke, timing
from ..commands import common
from ..commands import doctor as doctor_cmd
from ..commands import settings as settings_cmd
from ..factory import PROVIDER_NAMES, key_state, routes
from . import teach
from .base import Pane, add_row, button_row
from .modals import Field, FormModal
from .state import State, Target, _beside


def _status(check: doctor.Check) -> Text:
    label, color = doctor_cmd.LABEL[check.status]
    line = Text("[")
    line.append(f"{label:^4}", style=color)
    line.append(f"] {check.id}: {check.message}")
    return line


def _checks(report: doctor.Report, ids: Sequence[str] | None = None) -> Text:
    return Text("\n").join(_status(c) for c in report.checks if ids is None or c.id in ids)


def show_routes(pane: Pane, state: State) -> None:
    """The providers at a glance (read-only): the PROMPT_LOCAL_ONLY and PROMPT_PROVIDER
    policy, and each provider's model, base URL, whether the draft leaves this machine and
    whether its key is set."""
    entries = state.layers.entries
    cfg = state.settings
    if cfg.local_only:
        policy = "on: only providers that keep the draft on this machine run"
    elif cfg.gate_override:
        policy = (
            "off: cloud providers run, and PROMPT_GATE_OVERRIDE=true turns the "
            "data-protection gate off"
        )
    else:
        policy = "off: cloud providers run, behind the data-protection gate"
    pane.query_one("#policy", Static).update(
        f"PROMPT_LOCAL_ONLY is {policy}.\nPROMPT_PROVIDER: {cfg.provider} (the default "
        "of a bare `improve`; the triggers name their own provider)."
    )
    table = pane.query_one("#routes", DataTable)
    table.clear()
    for route in routes(cfg):
        where = "leaves this machine" if route.remote else "stays local"
        if route.refused:
            where = "refused (local only)"
        key = "not needed"
        if route.key:
            is_set = bool(entries[route.key].value)
            key = key_state(is_set, hidden=route.key in cfg.hidden_keys)
        model, url = entries[route.model_setting], entries[route.url_setting]
        add_row(
            table,
            route.name,
            common.shown_value(route.model_setting, model),
            common.shown_value(route.url_setting, url),
            where,
            key,
        )


def _measure(target: Target) -> timing.Timing:
    """What `doctor --timing --no-clipboard` measures for ``target``: every check, then the
    commands against the stub."""
    durations: dict[str, float] = {}
    report = doctor.run(
        espanso_dir=target.given_folder(),
        launcher=target.launcher,
        clipboard=False,
        durations=durations,
    )
    return timing.timing(report, durations)


class DiagnosticsPane(Pane):
    # Its own flag: any action's failure resets ``busy``.
    _timing = False

    def compose(self) -> ComposeResult:
        yield Static("", markup=False, id="policy")
        yield DataTable(id="routes", cursor_type="none", zebra_stripes=True)
        yield button_row(("smoke", "Test call (local stub)"), ("time-startup", "Time start-up"))
        yield self.result()
        yield Static("", markup=False, id="timing")
        yield Static("", markup=False, id="layers")
        yield Static("", markup=False, id="findings")
        yield Static("", markup=False, id="all-checks")
        yield Static("", markup=False, id="store")

    def setup(self) -> None:
        self.query_one("#routes", DataTable).add_columns(
            "Provider", "Model", "Base URL", "The draft", "Key"
        )

    def show_update(self, state: State) -> None:
        self.query_one("#all-checks", Static).update(_checks(state.report))

    def show(self, state: State) -> None:
        show_routes(self, state)
        layers = state.layers
        self.query_one("#layers", Static).update(
            "\n".join(settings_cmd.layers_lines(layers, raw=False))
        )
        findings = [f"{common.source_label(f.source)}: {f.message}" for f in layers.findings]
        self.query_one("#findings", Static).update(
            "Findings:\n" + "\n".join(f"  {line}" for line in findings)
            if findings
            else "No problems found in the settings files."
        )
        if not state.full:
            # A quick State: the checks and the history store are still being read.
            waiting = (
                "Checking every part (doctor's checks)…"
                if state.failed is None
                else f"Not checked: the checks could not run ({state.failed}); r checks again."
            )
            self.query_one("#all-checks", Static).update(waiting)
            self.query_one("#store", Static).update("")
            return
        self.query_one("#all-checks", Static).update(_checks(state.report))
        data = {c.id: c.data for c in state.report.checks}
        stored, sqlite = data.get("history", {}), data.get("sqlite", {})
        lost = stored.get("lost_writes") or 0
        last = stored.get("last_lost_utc")
        self.query_one("#store", Static).update(
            f"SQLite {sqlite.get('version') or 'unknown'}, journal "
            f"{sqlite.get('journal_mode') or 'none yet'}; WAL reset bug (before 3.51.3): "
            f"{'yes' if sqlite.get('wal_reset_bug') else 'no'}\n"
            f"Lost history writes: {lost}{f' (last {last})' if last else ''}"
            f"{'; tracking incomplete' if stored.get('tracking_incomplete') else ''}"
        )

    @on(Button.Pressed, "#smoke")
    def _smoke(self) -> None:
        current = self.state.settings.provider if self.state else PROVIDER_NAMES[0]
        preview = (
            "Runs improve against a stub on 127.0.0.1 with a placeholder key. No provider is "
            "called, and neither your key nor your clipboard is sent."
        )
        fields = [Field("provider", "Provider", PROVIDER_NAMES, value=current)]
        self.app.push_screen(
            FormModal("Test call", fields, submit="Run", preview=preview, focus="provider"),
            self._run_smoke,
        )

    def _run_smoke(self, values: dict[str, str] | None) -> None:
        if values is not None:
            self.report(f"Running improve --provider {values['provider']} against the stub…")
            provider = values["provider"]
            self.background(lambda: self._smoke_now(provider))

    def _smoke_now(self, provider: str) -> None:
        result = smoke.run(provider)
        message = f"{'ok' if result.ok else 'failed'}: {result.message}"
        self.app.call_from_thread(self.report, message, error=not result.ok)

    @on(Button.Pressed, "#time-startup")
    def _time_startup(self) -> None:
        # Not a disabled button: that would move the focus, and a second Enter, to Test call.
        if self._timing:
            self.report("Still timing start-up; this can take a minute.")
            return
        self._timing = True
        self.report("Timing start-up against the local stub; this can take a minute…")
        self._time_now()

    @work(group="action", exit_on_error=False)
    async def _time_now(self) -> None:
        """Measure in a daemon thread, so quitting meanwhile never waits for it."""
        target = self.manage.target
        try:
            timed = await asyncio.wrap_future(
                _beside(lambda: _measure(target), "promptmend-timing")
            )
        except Exception as exc:
            self.failed(exc)
            return
        finally:
            self._timing = False
        failed = sum(run.status == timing.TIMED_FAILED for run in timed.runs)
        shown = self.query_one("#timing", Static)
        shown.update("\n".join(doctor_cmd.timing_lines(timed)))
        self.report(
            f"Timed start-up; {failed} failed, see the table below."
            if failed
            else "Timed start-up; the table is below.",
            error=failed > 0,
            command=teach.equivalent("doctor", "--timing", "--no-clipboard", *target.options()),
        )
        self.call_after_refresh(shown.scroll_visible)
