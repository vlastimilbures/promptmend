"""The History tab: the usage history's stats, its last runs, export, prune and reset (`stats`,
`history last|export|prune|reset`). Metadata only."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.widgets import Button, DataTable, Select, Static

from .. import history, settings_service
from ..commands import usage
from ..redaction import looks_like_a_key
from . import teach
from .base import Pane, add_row, button_row
from .modals import ConfirmModal, Field, FormModal
from .state import LAST_RUNS, State


def _cost(row: history.StatsRow) -> str:
    badges = []
    if row.reported:
        badges.append(f"[reported] {usage.money(dict(row.reported))}")
    if row.estimated:
        badges.append(f"[estimated] {usage.money(dict(row.estimated))}")
    if row.unknown_cost_attempts:
        badges.append(f"[unknown] {row.unknown_cost_attempts}")
    if row.not_applicable_attempts:
        badges.append(f"[local] {row.not_applicable_attempts}")
    return "; ".join(badges) or "none recorded"


class HistoryPane(Pane):
    # Gated on purpose: they delete what the stats table shows, and on a quick State
    # those stats are stand-ins (empty), so the person would decide on nothing. Prune and Reset
    # read the store themselves, but stay disabled until the real stats are on screen. Export
    # writes a new file from the store and deletes nothing, so it never waits.
    FULL_ONLY = ("prune", "reset")

    def compose(self) -> ComposeResult:
        yield Static(
            " ".join(usage.CAVEATS),
            classes="note",
            markup=False,
        )
        yield Static("", markup=False, id="disclosure")
        yield Select(
            [(f"By {g}", g) for g in history.GROUP_BY],
            value="trigger",
            allow_blank=False,
            id="group-by",
        )
        yield DataTable(id="stats", cursor_type="none", zebra_stripes=True)
        yield Static("", markup=False, id="stats-note")
        command = (str(LAST_RUNS) if w == "<N>" else w for w in teach.HINTS["last-runs"])
        yield Static(
            f"Last runs, newest first (`{teach.equivalent(*command)}`)",
            id="runs-title",
            markup=False,
        )
        yield DataTable(id="runs", cursor_type="none", zebra_stripes=True)
        yield button_row(
            ("export", "Export"),
            ("prune", "Prune"),
            ("reset", "Reset"),
        )
        yield self.result()

    def setup(self) -> None:
        self.query_one("#stats", DataTable).add_columns(
            "Group",
            "Calls",
            "Requests",
            "Last used, UTC",
            "p50 ms",
            "p95 ms",
            "Tok in",
            "Tok out",
            "Cost",
        )
        self.query_one("#runs", DataTable).add_columns(*usage.TAB_COLUMNS)

    def show(self, state: State) -> None:
        self.query_one("#disclosure", Static).update("\n".join(usage.disclosure(state.settings)))
        stats_failed = self._show_stats(state.stats)
        runs_error = self._show_runs(state.runs)
        if state.runs_error and state.runs_error != state.stats_error:
            runs_error = f"error: last runs: {state.runs_error}"
        note = state.stats_error and f"error: {state.stats_error}"
        if not state.full:  # a quick State: the stats are not read yet
            note = "Reading the usage history…" if state.failed is None else "Not read."
        elif not note and not state.stats:
            note = "No usage recorded yet."
        unreadable = usage.unreadable_note(state.stats_unreadable) if state.full else ""
        note = "\n".join(filter(None, (note, unreadable, stats_failed, runs_error)))
        self.query_one("#stats-note", Static).update(note)

    def _show_stats(self, stats: list[history.StatsRow]) -> str | None:
        """Fill the stats table; the error line to show when that fails (a value another
        tool stored that is not text, say), as _show_runs() does."""
        table = self.query_one("#stats", DataTable)
        table.clear()
        try:
            for row in stats:
                tokens_in, tokens_out = usage.tokens(row)
                add_row(
                    table,
                    row.key or "(none)",
                    str(row.operations),
                    str(row.attempts),
                    row.last_used_utc[:16].replace("T", " "),
                    usage.ms(row.latency_p50_ms),
                    usage.ms(row.latency_p95_ms),
                    "-" if tokens_in is None else str(tokens_in),
                    "-" if tokens_out is None else str(tokens_out),
                    _cost(row),
                )
        except Exception as exc:
            table.clear()
            return f"error: the stats cannot be shown ({type(exc).__name__})"
        return None

    def _show_runs(self, runs: list[history.LastRun]) -> str | None:
        """Fill the Last runs table (usage.tab_rows(): `history last`'s cells without the
        provider, fitted to 80 columns); the error line to show when that fails, so a failure
        here never stops the tab from being painted and its buttons gated, nor the tabs
        painted after it."""
        table = self.query_one("#runs", DataTable)
        table.clear()
        try:
            for cells in usage.tab_rows(runs):
                table.add_row(
                    *(
                        Text(cell, justify="right" if i == usage.TAB_LATENCY else "left")
                        for i, cell in enumerate(cells)
                    )
                )
        except Exception as exc:
            table.clear()
            return f"error: the last runs cannot be shown ({type(exc).__name__})"
        return None

    @on(Select.Changed, "#group-by")
    def _group(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value != self.manage.group_by:
            self.manage.group_by = event.value
            self.manage.reload()

    def _store(self) -> history.HistoryStore:
        _, settings = settings_service.load_layers()
        return usage.store(settings)

    @on(Button.Pressed, "#export")
    def _export(self) -> None:
        fields = [
            Field("format", "Format", ("json", "csv")),
            Field("path", "Write to a new file (an existing one is never replaced)"),
        ]
        preview = "Metadata only: no draft, rewrite, persona or key is ever recorded."
        self.app.push_screen(
            FormModal(
                "Export the usage history", fields, submit="Export", preview=preview, focus="format"
            ),
            self._write_export,
        )

    def _write_export(self, values: dict[str, str] | None) -> None:
        if values is None:
            return

        def export() -> str:
            raw = values["path"].strip()
            if not raw:
                raise settings_service.ServiceError("enter the file to write")
            settings_service.refuse_key(raw, "the file")
            path = Path(raw).expanduser()
            fmt: Any = values["format"]
            with path.open("x", encoding="utf-8", newline="") as out:
                count = self._store().export(out, fmt)
            return f"Exported {count} call(s) to {path}"

        fmt, raw = values["format"], values["path"].strip()
        # A path that looks like a key is never shown.
        shown = teach.WITHHELD if looks_like_a_key(raw) else raw
        argv = ("history", "export", "--format", fmt, "--file", shown if raw else "<FILE>")
        self.attempt(export, reload=False, command=teach.equivalent(*argv))

    @on(Button.Pressed, "#prune")
    def _prune(self) -> None:
        self.prune()

    def prune(self) -> None:
        """Ask how old (the retention filled in), then confirm (`history prune`)."""
        if self.waits():
            return
        days = str(self.state.settings.history_retention_days) if self.state else ""
        fields = [Field("days", "Delete the records older than this many days", value=days)]
        # The form deletes nothing: its Next opens a confirmation, which opens on Cancel.
        self.app.push_screen(
            FormModal("Prune the usage history", fields, submit="Next…", focus="days"),
            self._ask_prune,
        )

    def _ask_prune(self, values: dict[str, str] | None) -> None:
        if values is None:
            return
        found = usage.whole_number(values["days"], "d")
        if found is None:
            self.report("error: enter a number of days, e.g. 30", error=True)
            return
        days = found
        cutoff = history.HistoryStore.cutoff(timedelta(days=days))[:16].replace("T", " ")

        def prune() -> str:
            deleted = self._store().prune(timedelta(days=days))
            return f"Deleted {deleted} call(s) older than {days} day(s)."

        def done(yes: bool | None) -> None:
            if yes:
                self.attempt(
                    prune, command=teach.equivalent("history", "prune", "--older-than", str(days))
                )

        self.app.push_screen(
            ConfirmModal(
                f"Delete every record older than {days} day(s)?",
                f"Everything recorded before {cutoff} UTC, with its requests, is deleted; this "
                "cannot be undone.",
                confirm="Delete",
            ),
            done,
        )

    @on(Button.Pressed, "#reset")
    def _reset(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Confirm, then delete every usage record (`history reset`)."""
        if self.waits():
            return
        target = self._store()

        def reset() -> str:
            target.reset()
            return "The usage history is empty."

        def done(yes: bool | None) -> None:
            if yes:
                self.attempt(reset, command=teach.equivalent("history", "reset"))

        self.app.push_screen(
            ConfirmModal(
                f"Delete every usage record in {target.path}?",
                "This also clears the lost-write counter, and cannot be undone.",
                confirm="Delete all",
            ),
            done,
        )
