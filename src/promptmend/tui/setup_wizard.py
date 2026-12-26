"""The setup wizard: `promptmend setup` in a terminal, and Home's "Setup…". One step at a time
(setup_guide.STEPS: Welcome, cloud or local, keys, profile, output, Espanso, test, done), each
picked from a list rather than typed, each change made through the same service as its
headless command and logged as that command. The test runs the path of the cloud-or-local
answer's triggers, never PROMPT_PROVIDER (#390). What each step says comes from
setup_guide.py, and what it decides and writes from setup_flow.py, shared with `setup
--non-interactive` (neither imports Textual).

The rail marks each step from the Done checklist's rows (setup_guide.rail()), repainted
whenever they change (_repaint() paints it and Done together), so the two never disagree
(#393); a fact not known yet (the match folder still being read, no State) is neither ✓ nor
✗. Quit setup is `q` on every step, shown in the footer except while a key field has the
focus (the field takes the letter, so check_action() hides it there rather than advertise a
key that types instead); Escape on Welcome leaves too. Both are refused, greyed out in the
footer, while a deploy or the test runs, as Back and Next are. Leaving is the Done step's
Quit (Close): opened by `setup` the interface exits 0, from Home it closes back to Home,
where MainScreen's own `q` quits the interface. Textual's own ctrl+q (a priority binding of
the app) still quits the whole interface."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar, cast

from rich.text import Text
from textual import events, on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.reactive import reactive
from textual.screen import Screen
from textual.widgets import (
    Button,
    ContentSwitcher,
    Footer,
    Header,
    Input,
    OptionList,
    Static,
)
from textual.widgets.option_list import Option, OptionDoesNotExist

from .. import config, deploy, paths, settings_service, setup_flow, setup_guide, smoke
from ..config import secret_names
from . import teach
from .base import error_message, result_text
from .state import State

if TYPE_CHECKING:
    from .app import ManageApp


@dataclass(frozen=True)
class SetupOptions:
    """`setup`'s options the wizard honours; ``standalone`` when `setup` opened it (Done then
    quits), else it was opened from Home and closes back to it. ``use``, ``profile`` and
    ``output`` preselect a choice, ``deploy`` True puts the focus on Deploy (still a press)
    and False skips that step, as ``smoke_test`` False skips the test. ``provider`` is the
    deprecated `setup --provider`: never saved here (no step sets it), only named on
    Welcome."""

    espanso_dir: str | None = None
    launcher: str | None = None
    no_restart: bool = False
    standalone: bool = False
    use: str | None = None
    profile: str | None = None
    output: str | None = None
    deploy: bool | None = None
    smoke_test: bool = True
    provider: str | None = None


# How each mark is coloured, on the rail and in the Done checklist alike.
_MARK_STYLES = {
    setup_guide.MARKS[setup_guide.OK]: "green",
    setup_guide.MARKS[setup_guide.SKIPPED]: "dim",
    setup_guide.MARKS[setup_guide.FAILED]: "yellow",
    setup_guide.MARKS[setup_guide.UNKNOWN]: "dim",
    setup_guide.CURRENT: "bold",
}


# Deploy pressed before the match folder has been read: nothing is queued.
STILL_READING = "Still reading the match folder; press Deploy again once its files are listed."


class ChoiceList(OptionList):
    """A step's choices. The second click of a double click is dropped: the first one has
    already moved on, and the next step's list is in the same place."""

    def on_click(self, event: events.Click) -> None:
        if event.chain > 1:
            event.prevent_default()


class SetupScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back"),
        Binding("q", "quit_setup", "Quit setup"),
    ]
    # A deploy or the test is running: Back, Next and Quit setup are refused until it ends
    # (nothing is queued), Back and Quit setup greyed out in the footer.
    working = reactive(False, bindings=True, init=False)

    def __init__(self, options: SetupOptions | None = None) -> None:
        super().__init__()
        self.options = options or SetupOptions()
        self.order = self._steps()
        self.at = "welcome"
        self.plan: deploy.Plan | None = None
        self.plan_error: str | None = None
        self.plan_asked = False
        self.tested: bool | None = None
        self.keys: list[setup_guide.KeyRow] = []
        # The Cloud or local step's answer, once Next was pressed on it.
        self.use: str | None = None
        # What could not be saved: a step (its choice) or a key's name.
        self.unsaved: set[str] = set()
        # The setting `setup --profile` prefills (_prefill_setting()), fixed at the first fill.
        self.prefill_for: str | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="setup"):
            yield Static("", id="setup-rail")
            with Vertical(id="setup-body"):
                yield Static("", id="setup-title")
                with ContentSwitcher(initial="setup-welcome", id="setup-steps"):
                    with VerticalScroll(id="setup-welcome"):
                        yield Static(setup_guide.WELCOME, markup=False)
                        yield Static("", id="setup-welcome-notes", classes="note", markup=False)
                    with VerticalScroll(id="setup-use"):
                        yield Static(
                            setup_guide.USE_INTRO,
                            id="setup-use-intro",
                            classes="note",
                            markup=False,
                        )
                        yield ChoiceList(id="setup-uses")
                        yield Static("", id="setup-use-note", classes="note", markup=False)
                    with VerticalScroll(id="setup-keys"):
                        yield Static(
                            setup_guide.KEYS_INTRO,
                            id="setup-keys-intro",
                            classes="note",
                            markup=False,
                        )
                        for name in secret_names():
                            yield Static("", id=f"setup-line-{name}", markup=False)
                            yield Input(
                                password=True,
                                placeholder=f"paste {name} (hidden)",
                                id=f"setup-key-{name}",
                            )
                        yield Horizontal(
                            self._button("setup-save-keys", "Save keys"), classes="buttons"
                        )
                    with VerticalScroll(id="setup-profile"):
                        yield Static("", id="setup-profile-intro", classes="note", markup=False)
                        yield ChoiceList(id="setup-profiles")
                    with VerticalScroll(id="setup-output"):
                        yield Static("", id="setup-output-intro", classes="note", markup=False)
                        yield ChoiceList(id="setup-outputs")
                    with VerticalScroll(id="setup-espanso"):
                        yield Static(setup_guide.ESPANSO_INTRO, classes="note", markup=False)
                        # Above the files, whose paths can wrap: on screen at 80x24.
                        yield Horizontal(
                            self._button("setup-deploy", "Deploy the match files"),
                            classes="buttons",
                        )
                        yield Static("Reading the match folder…", id="setup-files", markup=False)
                    with VerticalScroll(id="setup-test"):
                        yield Static("", id="setup-test-intro", classes="note", markup=False)
                        yield Horizontal(
                            self._button("setup-run-test", "Run the test"), classes="buttons"
                        )
                        yield Static("", id="setup-servers", classes="note", markup=False)
                    with VerticalScroll(id="setup-done"):
                        yield Static("", id="setup-summary")
                        yield Static("", id="setup-next", markup=False)
                        yield Horizontal(
                            self._button("setup-open", "Open PromptMend"),
                            self._button("setup-quit", "Quit"),
                            classes="buttons",
                        )
                yield Static("", classes="result", markup=False)
                yield Horizontal(
                    self._button("setup-back", "◀ Back"),
                    self._button("setup-next-step", "Next ▶"),
                    id="setup-nav",
                    classes="buttons",
                )
        yield Footer()

    @property
    def skipped(self) -> list[str]:
        """The steps `setup --no-deploy`/`--no-smoke-test` leave out."""
        return [
            step
            for step, skip in (
                ("espanso", self.options.deploy is False),
                ("test", not self.options.smoke_test),
            )
            if skip
        ]

    def _steps(self) -> list[str]:
        return [s for s in setup_guide.STEPS if s not in self.skipped]

    @staticmethod
    def _button(id_: str, label: str) -> Button:
        return Button(label, id=id_, tooltip=teach.tooltip(id_))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Quit setup is hidden while a key field has the focus (the field takes `q`); it and
        Back are shown greyed out (refused) while a deploy or the test runs."""
        if action == "back" and self.working:
            return None
        if action == "quit_setup":
            if isinstance(self.focused, Input):
                return False
            if self.working:
                return None
        return True

    @property
    def manage(self) -> ManageApp:
        return cast("ManageApp", self.app)

    def answer(self, settings: config.Settings) -> str:
        """The Cloud or local answer: the one Next was pressed on, else the saved one (local
        while config.toml holds PROMPT_LOCAL_ONLY=true, else cloud; setup_flow.saved_settings())."""
        return self.use or setup_flow.current_use(setup_flow.saved_settings(settings))

    def on_mount(self) -> None:
        if not self.options.standalone:
            self.query_one("#setup-quit", Button).label = "Close"
            self.query_one("#setup-open", Button).display = False
        self.go("welcome")
        if self.manage.state is not None:
            self.show(self.manage.state)

    # --- What is shown --------------------------------------------------------------------

    def show(self, state: State) -> None:
        """Fill every step from a fresh State (the app calls this after each reload)."""
        notes = []
        legacy = settings_service.legacy_env()
        if legacy:
            notes.append(setup_guide.LEGACY_NOTE)
        if self.options.provider:
            notes.append(setup_guide.provider_not_saved(self.options.provider))
        notes.append(setup_guide.history_line(state.settings.history, legacy=bool(legacy)))
        self.query_one("#setup-welcome-notes", Static).update("\n".join(notes))
        # What setup shows as current is what config.toml holds (saved_settings()), so a plain
        # Next on every step writes nothing, whatever the shell says. In legacy mode Next saves
        # nothing: the note says what to add, or that it is set.
        saved = setup_flow.saved_settings(state.settings)
        self.query_one("#setup-use-note", Static).update(
            setup_guide.local_note(
                state.triggers, state.settings, legacy=legacy, already=saved.local_only
            )
        )
        self._fill("#setup-uses", setup_guide.use_choices(state.triggers, saved), self.options.use)
        self._show_profiles(state)
        self.query_one("#setup-output-intro", Static).update(
            setup_guide.output_intro(state.settings)
        )
        self._fill("#setup-outputs", setup_guide.output_choices(saved), self.options.output)
        self._show_test(state)
        self._show_keys(state)
        self.query_one("#setup-keys-intro", Static).update(
            setup_guide.legacy_keys_intro(legacy) if legacy else setup_guide.KEYS_INTRO
        )
        # Nothing to save while PROMPTMEND_ENV is set: no fields, so Next always moves on.
        for name in secret_names():
            self.query_one(f"#setup-key-{name}", Input).display = not legacy
        self.query_one("#setup-save-keys", Button).display = not legacy
        # The Espanso step reads its own plan: once per reload (its full State), and at once
        # the first time, so a quick State never asks Espanso twice.
        if state.full or not self.plan_asked:
            self.plan_asked = True
            self._refresh_plan()
        # Each stage of a reload comes here: the person's place (a typed key field, a
        # button) keeps the focus; it moves only when nothing in this step has it.
        self.go(self.at, refocus=not self._focus_in_step())

    def _profile_setting(self) -> str:
        """The setting the Profile step saves: PROMPT_LOCAL_PROFILE after the answer local,
        else PROMPT_PROFILE (setup_guide.profile_setting())."""
        state = self.manage.state
        use = self.use if state is None else self.answer(state.settings)
        return setup_guide.profile_setting(use)

    def _prefill_setting(self, settings: config.Settings) -> str:
        """The setting `setup --profile` was given for: the one of `--use`'s answer, else of
        the answer saved when the wizard opened, fixed then, so a changed answer never
        carries the prefill onto the other setting's list."""
        if self.prefill_for is None:
            use = self.options.use or setup_flow.current_use(setup_flow.saved_settings(settings))
            self.prefill_for = setup_guide.profile_setting(use)
        return self.prefill_for

    def _show_profiles(self, state: State, *, fresh: bool = False) -> None:
        """The Profile step for the answer: its intro and the choices of the setting it saves,
        that setting's value current. ``fresh`` (the answer changed) drops the highlight
        kept from the other setting's list."""
        name = self._profile_setting()
        self.query_one("#setup-profile-intro", Static).update(
            setup_guide.profile_intro(self.answer(state.settings), state.triggers, state.settings)
        )
        if fresh:
            self.query_one("#setup-profiles", OptionList).highlighted = None
        saved = setup_flow.saved_settings(state.settings)
        prefill = self.options.profile if name == self._prefill_setting(state.settings) else None
        self._fill(
            "#setup-profiles",
            setup_guide.profile_choices(saved, state.profiles, name),
            prefill,
        )

    def _show_keys(self, state: State) -> None:
        """The keys as the answer sets PROMPT_LOCAL_ONLY (setup_guide.as_answered()): after
        local no cloud key is needed, whatever an environment variable says (Done flags
        that mismatch)."""
        answered = setup_guide.as_answered(state.settings, self.answer(state.settings))
        self.keys = setup_guide.key_rows(state.layers, answered, state.triggers)
        for row in self.keys:
            self.query_one(f"#setup-line-{row.name}", Static).update(setup_guide.key_line(row))

    def _focus_in_step(self) -> bool:
        """Whether the focus is in the current step or on its Back/Next row."""
        focused = self.focused
        if focused is None:
            return False
        holders = (self.query_one(f"#setup-{self.at}"), self.query_one("#setup-nav"))
        return any(holder in focused.ancestors_with_self for holder in holders)

    def _fill(self, selector: str, choices: list[setup_guide.Choice], preset: str | None) -> None:
        options = self.query_one(selector, OptionList)
        highlighted = options.highlighted_option.id if options.highlighted_option else None
        options.clear_options()
        for choice in choices:
            line = Text(choice.title, style="bold")
            if choice.current:
                line.append("  (current)", style="green")
            line.append(f"\n  {choice.detail}", style="dim")
            options.add_option(Option(line, id=choice.value))
        # Else the first: no answer of the Cloud or local step is current unless it is local.
        keep = (
            highlighted
            or preset
            or next((c.value for c in choices if c.current), None)
            or next((c.value for c in choices), None)
        )
        if keep is not None:
            try:
                options.highlighted = options.get_option_index(keep)
            except OptionDoesNotExist:
                options.highlighted = 0

    def go(self, step: str, *, refocus: bool = True) -> None:
        self.at = step
        self.query_one("#setup-steps", ContentSwitcher).current = f"setup-{step}"
        n = self.order.index(step) + 1 if step in self.order else 1
        title = f"Step {n} of {len(self.order)} · {setup_guide.STEPS[step]}"
        self.query_one("#setup-title", Static).update(title)
        self._paint_rail()
        done = step == "done"
        # Hidden on the last step, and disabled too: Textual can focus a button whose row is
        # hidden (focusable ignores an ancestor's display), so a focus already on its way to
        # Next, or Next's hiding moving the focus to its sibling Back, would leave the focus
        # on a button nobody sees. Disabled, neither can take it.
        self.query_one("#setup-back", Button).disabled = step == self.order[0] or done
        self.query_one("#setup-next-step", Button).disabled = done
        self.query_one("#setup-nav").display = not done
        if step == "done":
            # Its own focus (Quit): the hidden Next must not take it after.
            self._show_done(focus=refocus)
            return
        focus = {
            "use": "#setup-uses",
            "profile": "#setup-profiles",
            "output": "#setup-outputs",
        }.get(step)
        if step == "keys" and not settings_service.legacy_env():  # legacy mode shows no field
            focus = next(
                (f"#setup-key-{row.name}" for row in self.keys if row.needed and not row.set), None
            )
        if (
            step == "espanso"
            and self.options.deploy
            and not self.query_one("#setup-deploy", Button).disabled
        ):
            focus = "#setup-deploy"
        if not refocus:
            return
        if focus and step in ("use", "profile", "output"):
            # The list sits under its question: focused without scrolling, so a step taller
            # than the screen (a narrow terminal) still opens on its question; then scrolled
            # just enough that the highlighted choice shows (a carried warning can take the
            # rows), so Enter never picks a choice nobody saw.
            target = self.query_one(focus, OptionList)
            target.styles.max_height = None  # the stylesheet's again (_reveal_highlight())
            self.call_after_refresh(lambda: target.focus(scroll_visible=False))
            # Twice deferred: the first refresh lays the list out at its width, which can
            # wrap a choice onto another line.
            self.call_after_refresh(self.call_after_refresh, self._reveal_highlight, step, target)
        elif focus:
            widget = self.query_one(focus)
            step_view = self.query_one(f"#setup-{step}", VerticalScroll)

            def reveal() -> None:
                # From the top, no further than the widget, wherever the step was left: a key
                # field shows with its line above it (where to get the key), which a focus's
                # own scroll, centring the field, can hide.
                step_view.scroll_home(animate=False, immediate=True)
                step_view.scroll_to_widget(widget, animate=False, immediate=True)

            self.call_after_refresh(lambda: widget.focus(scroll_visible=False))
            self.call_after_refresh(self.call_after_refresh, reveal)  # once it is laid out
        else:
            self.call_after_refresh(self.query_one("#setup-next-step").focus)

    def _rows(self) -> list[setup_guide.DoneRow] | None:
        """The Done checklist's rows for what is known now (None before the first State):
        the Done step lists them and the rail marks its steps from them."""
        state = self.manage.state
        if state is None:
            return None
        saved = setup_flow.saved_settings(state.settings)
        use = self.answer(state.settings)
        rows = setup_guide.done_rows(
            state.settings,
            use,
            self.keys,
            self.plan,
            self.tested,
            settings_service.legacy_env(),
            self.skipped,
            from_env=setup_flow.local_only_from_env(state.layers),
            saved=saved,
            overrides=setup_flow.env_overrides(state.layers, saved),
            reading=self.plan is None and self.plan_error is None,
            espanso=state.report.check("espanso"),
            model=setup_guide.model_row(
                use, state.triggers, state.settings, state.report.check("local_servers")
            ),
            config=state.report.check("config"),
            deploy_command=self.manage.target.command("deploy"),
        )
        return [
            replace(row, status=setup_guide.FAILED, text=f"not saved; in use: {row.text}")
            if row.ok and not self.unsaved.isdisjoint((row.step, row.label))
            else row
            for row in rows
        ]

    def _repaint(self) -> None:
        """After a fact changed off a move (a plan read, a test run): the rail, and the Done
        checklist when it is on screen, together, so the two never disagree."""
        self._paint_rail()
        if self.at == "done":
            self._show_done(focus=not self._focus_in_step())

    def _paint_rail(self) -> None:
        """The rail, marked from the same rows as Done (setup_guide.rail())."""
        rail = Text()
        for id_, mark in setup_guide.rail(self.at, self.order, self._rows()):
            current = mark == setup_guide.CURRENT
            rail.append(f"{mark or ' '} ", style=_MARK_STYLES.get(mark, ""))
            rail.append(f"{setup_guide.STEPS[id_]}\n", style="bold" if current else "")
        self.query_one("#setup-rail", Static).update(rail)

    def _reveal_highlight(self, step: str, options: OptionList, *, fitted: bool = False) -> None:
        """Bring the focused list, with its highlighted choice, into view, scrolling the step
        only when the list is not wholly visible, and then no further than needed. Public
        Textual API only (the dependency is a range). Two things scroll here: the step (a
        VerticalScroll) and the list itself, an OptionList (a scroll view) capped by the
        stylesheet's max-height. A list taller than the step's visible height is first
        capped to that height, so it scrolls inside itself, where scroll_to_highlight()
        guarantees the highlighted choice shows; then the step scrolls the whole list in."""
        step_view = self.query_one(f"#setup-{step}", VerticalScroll)
        visible = step_view.scrollable_content_region.height
        box = options.virtual_region  # the list's place in the step's scrolled content
        if box.height > visible and not fitted and visible > 0:
            options.styles.max_height = visible
            self.call_after_refresh(self._reveal_highlight, step, options, fitted=True)
            return
        options.scroll_to_highlight()
        top = step_view.scroll_y
        if box.y < top or box.bottom > top + visible:
            step_view.scroll_to_region(box, animate=False, immediate=True)

    def report(
        self,
        message: str,
        *,
        error: bool = False,
        command: str | None = None,
        shown: str | None = None,
    ) -> None:
        """Show ``message`` under its command and log it; ``shown`` replaces what the screen
        shows (the log keeps the whole message), shown without the command."""
        text = Text(shown) if shown is not None else result_text(message, command)
        self.query_one(".result", Static).update(text)
        if error:
            self.app.notify(message, severity="error", markup=False)
        if command is not None:
            self.manage.log_action(teach.Entry(command, message, error))

    # --- Moving ---------------------------------------------------------------------------

    @on(Button.Pressed, "#setup-next-step")
    def action_next(self) -> None:
        if self.working:
            return
        # Cleared before the save, not after: what a save says (why it failed, an environment
        # variable that overrides it) stays on screen on the step that follows. A failed write
        # holds nobody back: Done lists what is left.
        self.report("")
        if self.at == "use":
            self._save_use()
        elif self.at == "keys":
            if not self._save_keys():  # a key that was refused, so it can be corrected here
                return
        elif self.at == "profile":
            self._save_profile()
        elif self.at == "output":
            self._save_picked("PROMPT_OUTPUT", "#setup-outputs")
        i = self.order.index(self.at) if self.at in self.order else 0
        self._move(self.order[min(i + 1, len(self.order) - 1)])

    @on(Button.Pressed, "#setup-back")
    def action_back(self) -> None:
        if self.working:
            return
        i = self.order.index(self.at) if self.at in self.order else 0
        if i == 0:  # Escape on Welcome leaves setup
            self._leave()
            return
        self.report("")
        self._move(self.order[i - 1])

    def _move(self, step: str) -> None:
        """Go to ``step``; the Espanso step and Done read everything again, since Espanso or a
        local model may have been installed or started since. Not while a read still runs:
        that one fills the step."""
        self.go(step)
        reading = any(
            worker.group in ("load", "setup-plan") and not worker.is_finished
            for worker in self.app.workers
        )
        if step in ("espanso", "done") and not reading:
            self.manage.reload()

    @on(Input.Submitted)
    @on(OptionList.OptionSelected)
    def _picked(self) -> None:
        self.action_next()

    # --- Steps ----------------------------------------------------------------------------

    def _save_use(self) -> None:
        """The Cloud or local answer: PROMPT_LOCAL_ONLY=true for local, removed for cloud or
        both; kept for the test and Done steps even where it cannot be saved (Done's Triggers
        row then compares it with what is saved)."""
        option = self.query_one("#setup-uses", OptionList).highlighted_option
        if option is None or option.id is None:
            return
        # Before the save, whose reload already reads the saved answer back.
        before = self._profile_setting()
        self._save_picked(setup_flow.LOCAL_ONLY, "#setup-uses", setup_flow.local_only_value)
        if option.id != self.use:
            self.tested = None  # a result for another answer's path says nothing about this one
        self.use = option.id
        if self.manage.state is not None:
            self._show_test(self.manage.state)
            self._show_keys(self.manage.state)
            # Local's Profile step sets another setting: its list starts on that one's value.
            self._show_profiles(self.manage.state, fresh=self._profile_setting() != before)

    def _save_profile(self) -> None:
        """The Profile step: the picked profile in the answer's setting. An empty
        PROMPT_LOCAL_PROFILE stays empty when the pick is what it resolves to
        (setup_flow.profile_choice())."""
        name = self._profile_setting()
        state = self.manage.state
        if state is None:
            self._save_picked(name, "#setup-profiles")
            return
        saved = setup_flow.saved_settings(state.settings)
        self._save_picked(
            name, "#setup-profiles", lambda picked: setup_flow.profile_choice(name, picked, saved)
        )

    def _save_picked(self, name: str, selector: str, value_of: Callable[[str], str] = str) -> None:
        option = self.query_one(selector, OptionList).highlighted_option
        if option is None or option.id is None:
            return
        value = value_of(option.id)
        legacy = settings_service.legacy_env()
        if legacy:
            # Nothing can be saved: say so and move on.
            if setup_flow.current_choice(name) != value:
                self.app.notify(
                    f"{name} not saved: {paths.ENV_FILE_VAR} is set, so settings stay in "
                    f"{legacy}; edit that file instead.",
                    severity="warning",
                    markup=False,
                )
            return
        command = teach.equivalent("config", *setup_flow.choice_command(name, value))
        recreated = settings_service.recreate_note()
        try:
            message = setup_flow.save_choice(name, value)
        except Exception as exc:
            why = f"{error_message(exc)}; {name} was not saved in {paths.settings_file()}"
            self.report(why, error=True, command=command)
            if name != setup_flow.LOCAL_ONLY:
                self.unsaved.add(self.at)
            return
        self.unsaved.discard(self.at)
        if message:
            # Only the warnings (an environment variable that overrides it, a config.toml
            # created again) are carried onto the next step's screen; what was saved and where
            # is in the log.
            message = "; ".join(filter(None, [message, recreated]))
            warning = "; ".join(filter(None, [recreated, *settings_service.after_save(name)]))
            self.report(message, command=command, shown=warning)
            self.manage.reload()

    def _save_keys(self) -> bool:
        """Save every key field typed into, one by one, until one fails, and say which were
        saved; an empty one keeps what is there. False only when a typed value is no key
        (ValueError); a failed write holds nobody back."""
        typed = [
            (name, field.value.strip())
            for name in secret_names()
            if (field := self.query_one(f"#setup-key-{name}", Input)).value.strip()
        ]
        self.unsaved.difference_update(secret_names())
        if not typed or settings_service.legacy_env():
            return True
        commands: list[str] = []
        saved: list[str] = []
        failure: Exception | None = None
        for name, value in typed:
            commands.append(teach.for_setting("set-key", name))
            try:
                saved.append(setup_flow.save_key(name, value))
            except Exception as exc:
                failure = exc
                break
            self.query_one(f"#setup-key-{name}", Input).value = ""
        refused = isinstance(failure, ValueError)
        if failure is not None and not refused:
            self.unsaved.update(name for name, _ in typed[len(saved) :])
        lines = list(saved)
        if failure is not None:
            lines.insert(0, f"{error_message(failure)}; {typed[len(saved)][0]} was not saved")
        self.report("; ".join(lines), error=failure is not None, command="; ".join(commands))
        if saved:
            self.manage.reload()
        return not refused

    @on(Button.Pressed, "#setup-save-keys")
    def _save_keys_pressed(self) -> None:
        self._save_keys()

    # The Espanso step.

    def _refresh_plan(self) -> None:
        self._read_plan(self.options)

    @work(thread=True, group="setup-plan", exclusive=True, exit_on_error=False)
    def _read_plan(self, options: SetupOptions) -> None:
        try:
            plan, fallback = setup_flow.read_plan(options.espanso_dir, options.launcher)
        except Exception as exc:
            self.app.call_from_thread(self._show_plan, None, None, error_message(exc))
            return
        self.app.call_from_thread(self._show_plan, plan, fallback, None)

    def _show_plan(self, plan: deploy.Plan | None, fallback: str | None, error: str | None) -> None:
        self.plan, self.plan_error = plan, error
        button = self.query_one("#setup-deploy", Button)
        if plan is None:
            self.query_one("#setup-files", Static).update(
                f"Cannot read the match folder: {error}\nBack, then Next reads it again."
            )
            button.disabled = True
            self._repaint()
            return
        lines = [f"Match folder: {plan.espanso_dir / 'match'}"]
        if fallback:
            lines += [
                f"({fallback}; Espanso may read another folder)",
                f"Not installed yet? Get Espanso from {setup_guide.ESPANSO_URL} and start it; "
                "Back, then Next reads the folder again.",
            ]
        lines.append("")
        width = max((len(name) for name, _ in setup_guide.file_rows(plan)), default=0)
        lines += [f"  {name:<{width}}  {words}" for name, words in setup_guide.file_rows(plan)]
        lines += ["", setup_guide.deploy_summary(plan)]
        self.query_one("#setup-files", Static).update("\n".join(lines))
        button.disabled = plan.in_sync
        self._repaint()

    @on(Button.Pressed, "#setup-deploy")
    def _deploy(self) -> None:
        if self.working:
            return
        if self.plan is None:
            self.report(STILL_READING)
            return
        self.working = True
        self.report("Deploying the match files…")
        self._apply(self.plan)

    @work(thread=True, group="setup-action", exit_on_error=False)
    def _apply(self, plan: deploy.Plan) -> None:
        try:
            outcome = deploy.apply(plan)  # an edited file is kept, never overwritten
            lines = list(outcome.lines)
            if outcome.changed:
                if self.options.no_restart:
                    lines.append("Espanso was not restarted (--no-restart).")
                elif not deploy.restart_espanso():
                    lines.append("Could not restart Espanso; run `espanso restart` yourself.")
                else:
                    lines.append("Espanso restarted.")
            if outcome.kept:
                lines.append("Files you edited were kept: the Triggers tab lets you choose.")
            message, error = "\n".join(lines) or "Nothing to write.", False
        except Exception as exc:
            message, error = error_message(exc), True
        self.app.call_from_thread(self._applied, message, error)

    def _applied(self, message: str, error: bool) -> None:
        self.working = False
        self.report(message, error=error, command=self.manage.target.command("deploy"))
        self._refresh_plan()
        self.manage.reload()

    # The test step.

    def _runs(self, state: State) -> list[setup_guide.SmokeRun]:
        return setup_guide.smoke_runs(self.answer(state.settings), state.triggers, state.settings)

    def _show_test(self, state: State) -> None:
        """The step for the answer: what the test runs, and, unless the answer is cloud, whether
        a local server answers."""
        self.query_one("#setup-test-intro", Static).update(
            setup_guide.smoke_intro(self._runs(state))
        )
        servers = state.report.check("local_servers")
        line = servers.message if servers else ""
        if not state.full:  # a quick State
            line = (
                "Checking whether a local server answers…"
                if state.failed is None
                else "Not checked whether a local server answers: the checks could not run."
            )
        note = self.query_one("#setup-servers", Static)
        note.update(line)
        note.display = self.answer(state.settings) != setup_guide.CLOUD

    @on(Button.Pressed, "#setup-run-test")
    def _test(self) -> None:
        if self.working or self.manage.state is None:
            return
        self.working = True
        self.report("Running the test against the stub…")
        self._run_test(self._runs(self.manage.state))

    @work(thread=True, group="setup-action", exit_on_error=False)
    def _run_test(self, runs: list[setup_guide.SmokeRun]) -> None:
        def call(provider: str) -> tuple[bool, str]:
            try:
                result = smoke.run(provider)
            except Exception as exc:
                return False, error_message(exc)
            return result.ok, result.message

        # As headless setup judges each run (smoke_step(): no provider is not run).
        results = [setup_guide.smoke_step(run, call) for run in runs]
        self.app.call_from_thread(self._tested, results)

    def _tested(self, results: list[tuple[bool | None, str]]) -> None:
        self.working = False
        self.tested = setup_guide.smoke_outcome([passed for passed, _ in results])
        self.report("\n".join(line for _, line in results), error=self.tested is False)
        self._repaint()

    # The last step.

    def _show_done(self, *, focus: bool = True) -> None:
        """The checklist; ``focus`` puts the focus on Quit (Close), off when a refresh comes
        while the person is already somewhere in this step."""
        state, rows = self.manage.state, self._rows()
        if state is None or rows is None:
            return
        summary = Text()
        use = self.answer(state.settings)
        saved = setup_flow.saved_settings(state.settings)
        for row in rows:
            summary.append(f"{row.mark} ", style=_MARK_STYLES[row.mark])
            summary.append(f"{row.label}: ", style="bold")
            summary.append(f"{row.text}\n")
        self.query_one("#setup-summary", Static).update(summary)
        failed = {row.label for row in rows if row.status == setup_guide.FAILED}
        servers = state.report.check("local_servers")
        text = setup_guide.next_step(use, state.triggers, saved, rows, servers)
        if "Settings" in failed:
            text = setup_guide.SETTINGS_FIRST
        elif hint := setup_guide.persona_hint(use, saved, settings_service.legacy_env()):
            text = f"{text}\n{hint}"
        if "Espanso" in failed:
            text = f"{setup_guide.ESPANSO_FIRST}\n{text}"
        self.query_one("#setup-next", Static).update(text)
        if focus:
            # Opened at the top: its first row (Triggers) carries a mismatch, and focusing Quit
            # at the bottom would scroll it away.
            quit_button = self.query_one("#setup-quit")
            self.call_after_refresh(lambda: quit_button.focus(scroll_visible=False))
            self.call_after_refresh(
                self.query_one("#setup-done", VerticalScroll).scroll_home, animate=False
            )

    @on(Button.Pressed, "#setup-open")
    def _open(self) -> None:
        self.dismiss()

    @on(Button.Pressed, "#setup-quit")
    def _quit(self) -> None:
        self._leave()

    def action_quit_setup(self) -> None:
        if self.working:
            return
        self._leave()

    def _leave(self) -> None:
        """Opened by `setup`: the interface exits 0; from Home: back to Home."""
        if self.options.standalone:
            self.app.exit(0)
        else:
            self.dismiss()
