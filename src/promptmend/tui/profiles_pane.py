"""The Profiles tab: the built-in and your own profiles, the default of each tier, creating a
profile and editing one of yours in $EDITOR."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

from textual import on
from textual.app import ComposeResult
from textual.widgets import Button, DataTable, Static

from ..config import Settings
from ..profile_service import create_profile
from ..prompt_builder import ADDED, OVERRIDES, PROFILES, user_profiles_dir
from ..redaction import looks_like_a_key
from . import teach
from .base import Pane, add_row, button_row, error_message
from .modals import Field, FormModal
from .state import State

# What Set default offers: each tier and the setting that names its profile.
TIER_SETTINGS = {
    "standard": "PROMPT_PROFILE",
    "pro": "PROMPT_PRO_PROFILE",
    "local": "PROMPT_LOCAL_PROFILE",
}


def tier_profiles(cfg: Settings) -> dict[str, str]:
    """The profile each tier sends: an empty pro or local setting follows PROMPT_PROFILE."""
    return {
        "standard": cfg.profile,
        "pro": cfg.pro_profile or cfg.profile,
        "local": cfg.local_profile or cfg.profile,
    }


def editor_command(
    environ: Mapping[str, str] = os.environ,
    *,
    windows: bool = os.name == "nt",
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    """$VISUAL or $EDITOR, else (unset or blank) Notepad on Windows and vi elsewhere, as an
    argv; ValueError for an open quote. On Windows the quotes around a token are dropped
    (`"C:\\Program Files\\…\\ed.exe" -w`), and the program is looked up on PATH, so `code`
    finds code.cmd (PATHEXT)."""
    chosen = environ.get("VISUAL", "").strip() or environ.get("EDITOR", "").strip()
    argv = shlex.split(chosen or ("notepad" if windows else "vi"), posix=not windows)
    if windows:
        argv = [
            token[1:-1] if len(token) > 1 and token[0] == token[-1] == '"' else token
            for token in argv
        ]
    return [which(argv[0]) or argv[0], *argv[1:]]


def run_editor(path: Path) -> int:
    """Open ``path`` in the editor and wait for it; tests replace it. No timeout: a person is
    editing."""
    return subprocess.run([*editor_command(), str(path)], check=False).returncode  # noqa: S603


class ProfilesPane(Pane):
    # The row of a profile just created, for the cursor once a State lists it.
    _created = ""

    def compose(self) -> ComposeResult:
        yield Static("", markup=False, id="profile-settings")
        yield DataTable(id="profiles", cursor_type="row", zebra_stripes=True)
        yield button_row(
            ("new-profile", "New"),
            ("set-profile", "Set default"),
            ("edit-profile", "Edit in $EDITOR"),
        )
        yield self.result()

    def setup(self) -> None:
        self.query_one("#profiles", DataTable).add_columns(
            "Profile", "Where", "State", "Default for"
        )

    def show(self, state: State) -> None:
        cfg = state.settings
        in_use = tier_profiles(cfg)
        follows = " is empty: PROMPT_PROFILE"
        self.query_one("#profile-settings", Static).update(
            f"Standard: {cfg.profile} (PROMPT_PROFILE)\n"
            f"Pro: {in_use['pro']} (PROMPT_PRO_PROFILE{'' if cfg.pro_profile else follows})\n"
            f"Local: {in_use['local']} "
            f"(PROMPT_LOCAL_PROFILE{'' if cfg.local_profile else follows})\n"
            f"Your profiles: {user_profiles_dir()}"
        )
        table = self.query_one("#profiles", DataTable)
        # Each stage of a reload refills the table: the cursor stays on its profile.
        kept = self._cursor_key()
        table.clear()
        overridden = {p.name for p in state.profiles if p.status == OVERRIDES}

        def tiers(name: str, *, used: bool) -> str:
            return ", ".join(t for t, profile in in_use.items() if used and profile == name)

        for name in PROFILES:
            add_row(table, name, "built in", "", tiers(name, used=name not in overridden), key=name)
        for profile in state.profiles:
            used = tiers(profile.name, used=profile.status in (ADDED, OVERRIDES))
            add_row(table, profile.name, "yours", profile.status, used, key=f"user:{profile.name}")
        if self._created in table.rows:
            kept, self._created = self._created, ""
        if kept in table.rows:
            table.move_cursor(row=table.get_row_index(kept), animate=False)

    def _cursor_key(self) -> str:
        """The key of the row the cursor is on (`user:NAME` for one of yours); "" for an empty
        table."""
        table = self.query_one("#profiles", DataTable)
        if not table.row_count:
            return ""
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value or ""

    @on(Button.Pressed, "#set-profile")
    def _set_profile(self) -> None:
        if self.state is None:
            return
        own = [p.name for p in self.state.profiles if p.status == ADDED]
        value = self.highlighted(self.state)
        fields = [
            Field(
                "tier",
                "Default for (pro: -ip- and -if-; local: Ollama and LM Studio)",
                list(TIER_SETTINGS),
            ),
            Field("profile", "Profile", [*PROFILES, *own], value=value),
        ]
        self.app.push_screen(FormModal("Default profile", fields, focus="tier"), self._save_profile)

    def highlighted(self, state: State) -> str:
        """The profile the highlighted row names: a built-in one, or one of yours that a
        trigger uses when it is picked (added, or replacing a built-in through
        PROMPT_PROFILE_OVERRIDES). A file of yours that is not used (shadowed, an
        invalid name, an override without its file) names nothing to pick, so it, like an
        empty table, gives the current default."""
        key = self._cursor_key()
        if key in PROFILES:
            return key
        used = {p.name for p in state.profiles if p.status in (ADDED, OVERRIDES)}
        name = key.removeprefix("user:")
        return name if key.startswith("user:") and name in used else state.settings.profile

    def _save_profile(self, values: dict[str, str] | None) -> None:
        if values is not None:
            self.save_setting(TIER_SETTINGS[values["tier"]], values["profile"])

    @on(Button.Pressed, "#new-profile")
    def _new(self) -> None:
        fields = [
            Field("name", "Name (lower-case letters, digits, - and _)"),
            Field("source", "Start from a copy of", list(PROFILES)),
        ]
        self.app.push_screen(
            FormModal("New profile", fields, submit="Create", focus="name"), self._create
        )

    def _create(self, values: dict[str, str] | None) -> None:
        if values is None:
            return
        name, source = values["name"], values["source"]
        shown = teach.WITHHELD if looks_like_a_key(name) else name
        command = teach.equivalent("profiles", "new", shown, "--from", source)
        try:
            path = create_profile(name, source)
        except Exception as exc:
            self.report(error_message(exc), error=True, command=command)
            return
        self.report(f"Created {path}, a copy of {source}.", command=command)
        self._created = f"user:{name}"
        self._open_editor(path)
        self.manage.reload()

    def selected(self) -> Path | None:
        if self.state is None:
            return None
        key = self._cursor_key()
        name = key.removeprefix("user:")
        found = [p.path for p in self.state.profiles if key.startswith("user:") and p.name == name]
        return found[0] if found else None

    @on(Button.Pressed, "#edit-profile")
    def _edit(self) -> None:
        path = self.selected()
        if path is None:
            self.report(
                "Select one of your profiles. Built-in ones ship with the package, and an "
                "upgrade replaces them.",
                error=True,
            )
            return
        self._open_editor(path)
        self.manage.reload()

    def _open_editor(self, path: Path) -> None:
        """Hand the terminal to the editor for ``path`` and report how it ended."""
        from textual.app import SuspendNotSupported

        problem: Exception | None = None
        try:
            with self.app.suspend():
                # Caught in here: Textual resumes the app only when the block ends normally.
                try:
                    code = run_editor(path)
                except (OSError, ValueError) as exc:
                    problem = exc
        except SuspendNotSupported:
            self.report("This terminal cannot hand over to an editor.", error=True)
            return
        if problem is not None:
            self.report(
                f"error: could not start the editor; check $VISUAL and $EDITOR ({problem})",
                error=True,
            )
            return
        self.report(f"{path.name}: the editor exited with {code}", error=code != 0)
