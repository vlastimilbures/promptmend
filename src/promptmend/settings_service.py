"""The settings services every front end shares: what `config set|unset` and `secrets set`
check and save, the repair-mode settings, and the legacy-mode refusal.

The commands (commands/settings.py), setup (setup_flow.py) and the interface (tui/) all go
through these, so a rule about what may be saved lives here once. Nothing here prints or
imports Typer, Click or Textual (tests/test_layering.py checks it): a refusal is a
ServiceError, whose text is this project's own and is shown as it is; commands.common.guard
turns it into `error: …` and an exit code (USAGE when ``usage``, else FAILED), and
tui/base.error_message into a message. Writes go through config_store.py. Never on the
trigger path (tests/test_trigger_contract.py)."""

from __future__ import annotations

import os
from pathlib import Path

from . import config_files, config_store, paths
from .config import ALIASES, ALIASES_REMOVED_IN, ConfigLayers, Settings, env_names, former_names
from .redaction import looks_like_a_key, redact_words, safe_repr

# The user's own credential patterns: its value may match itself, so it is never hidden or
# refused by them.
EXTRA_PATTERNS = "PROMPT_EXTRA_PATTERNS"

KEY_LIKE = (
    "that value looks like a key or password, which never goes in config.toml; use "
    "`promptmend secrets set NAME` for an API key"
)


def key_like(name: str, value: str) -> bool:
    """Whether ``value``, a value of setting ``name``, looks like a key
    (redaction.looks_like_a_key()): the one rule for what is never saved in config.toml or
    shown. PROMPT_EXTRA_PATTERNS' own value is checked without the user's patterns, which may
    match their own text."""
    return looks_like_a_key(value, user_patterns=name != EXTRA_PATTERNS)


class ServiceError(Exception):
    """A refused change; the message says why and never holds a secret value. ``usage``
    marks a refusal of what was given (a secret's name, a key-like value), which a command
    exits 2 for; anything else exits 1."""

    def __init__(self, message: str, *, usage: bool = False) -> None:
        super().__init__(message)
        self.usage = usage


class NotASetting(ServiceError):
    """`config unset` of a name that is no setting and that config.toml does not hold."""

    def __init__(self, name: str) -> None:
        super().__init__(f"{safe_repr(name)} is not a setting; see `config show`", usage=True)


# --- the settings --------------------------------------------------------------------------


def load_layers() -> tuple[ConfigLayers, Settings]:
    """The settings in repair mode: a broken .env or TOML is reported, not raised, and a
    rejected value falls back to the next lower layer, so every command still runs."""
    layers = ConfigLayers.resolve(strict=False)
    # Cannot raise: a rejected value fell back to a lower layer, at worst the default.
    return layers, layers.settings()


def legacy_env() -> str | None:
    """The .env PROMPTMEND_ENV names: then it alone is read, never config.toml
    or the secrets file, so a command that would write them refuses."""
    return paths.env_file_override()


def history_off(*, legacy: bool) -> str:
    """How to switch the usage history off, true in either mode (#396): `config set`, or in
    legacy mode (``legacy``: PROMPTMEND_ENV set), where `config set` refuses, the line to add
    to the file it names (never its path, as factory.key_hint()). The one source of the
    advice for `stats --verbose`, `setup` and the History and setup screens."""
    if legacy:
        return f"add PROMPT_HISTORY=false to the .env that {paths.ENV_FILE_VAR} names"
    return "`promptmend config set PROMPT_HISTORY false`"


def refuse_in_legacy_mode(what: str) -> None:
    """Raise ServiceError when PROMPTMEND_ENV means ``what`` would not be read. Its path
    is quoted as commands.common.redacted() quotes a path (a ServiceError's own text is
    shown unredacted): a key typed into it is described, never echoed (#456)."""
    path = legacy_env()
    if path:
        name = paths.ENV_FILE_VAR
        shown = redact_words(path, secrets_only=True)
        raise ServiceError(
            f"{name} is set ({shown}), so {what} would not be read; edit that file, "
            f"or unset {name} and save the settings with `promptmend setup`"
        )


def refuse_key(value: str | None, option: str) -> None:
    """Refuse a key given to an option or a field that takes a path or a name, before it is
    used or echoed back (a command prints the paths it works on): a usage ServiceError.
    commands.common.no_key() gives the same text as Click's usage error."""
    if value and looks_like_a_key(value):
        raise ServiceError(f"{option} looks like a key; a key is never an argument", usage=True)


def _not_a_secret(name: str, verb: str) -> None:
    refused = config_store.secret_refusal(name, verb)
    if refused:
        raise ServiceError(refused, usage=True)


def check_setting(name: str, value: str) -> None:
    """What `config set` and the Settings dialog check before ``value`` is saved for
    ``name``: not a secret, not a value that looks like a key and not `model@endpoint`
    (ServiceError, usage), and readable as the CLI reads it (the setting's own ValueError)."""
    from .settings_checks import model_problem

    _not_a_secret(name, "set")
    if key_like(name, value):
        raise ServiceError(KEY_LIKE, usage=True)
    config_store.toml_value(name, value)
    if problem := model_problem(name, value):
        raise ServiceError(problem, usage=True)


def current_name(name: str) -> str:
    """``name``, or the new name of a renamed setting (config.ALIASES)."""
    return ALIASES.get(name, name)


def renamed_note(name: str) -> str | None:
    """What `config set|unset` of an old name (config.ALIASES) says first, or None."""
    if name not in ALIASES:
        return None
    return f"{name} is now {ALIASES[name]}; the old name works until {ALIASES_REMOVED_IN}"


def save_setting(name: str, value: str) -> config_store.SavedSettings:
    """`config set` without the printing, shared with setup and the interface: check_setting(),
    refuse legacy mode (ServiceError), then save ``value`` in config.toml. An old name
    (config.ALIASES) is saved as its new one."""
    name = current_name(name)
    check_setting(name, value)
    refuse_in_legacy_mode(config_files.SETTINGS_FILE)
    return config_store.save_settings(config_store.read_settings(), {name: value})


def _plain_value(value: object) -> bool:
    """Whether ``value``, read from config.toml, is one value rather than a section: not a
    table, and not an array holding one at any depth (an array of tables, or of inline
    tables, nested arrays included)."""
    if isinstance(value, dict):
        return False
    return not isinstance(value, list) or all(_plain_value(item) for item in value)


def unset_setting(name: str) -> tuple[bool, Path]:
    """`config unset` without the printing, shared with setup and the interface's reset:
    refuse legacy mode (ServiceError), then remove ``name`` from config.toml. Whether it was
    saved there, and the file's path. A name that is no setting (one a release removed,
    PROMPT_UI_INTRO) is removed only when config.toml holds it, else NotASetting (as in
    legacy mode). Whether a setting or not, a name whose value is a section (a table, or an
    array holding one) is a usage error: a table is never removed whole (#454). A secret is
    removed only when config.toml holds it (a key saved there by hand blocks every other
    save, #454); its value is never read out, and the key is saved again with `secrets set`.
    Otherwise a secret is refused, as in legacy mode. A renamed setting is removed under
    both names (config.ALIASES), its old one or its new one given: either left behind would
    keep applying."""
    secret = config_store.secret_refusal(name, "remove")
    if secret and legacy_env():
        raise ServiceError(secret, usage=True)
    known = name in env_names() or name in ALIASES
    if not known and legacy_env():
        raise NotASetting(name)
    refuse_in_legacy_mode(config_files.SETTINGS_FILE)
    snapshot = config_store.read_settings()
    if secret and name not in snapshot.table:
        raise ServiceError(secret, usage=True)
    if not known and (name == config_files.VERSION_KEY or name not in snapshot.table):
        raise NotASetting(name)
    current = current_name(name)
    names = [n for n in (current, *former_names(current)) if n in snapshot.table]
    if section := next((n for n in names if not _plain_value(snapshot.table[n])), None):
        raise ServiceError(
            f"{safe_repr(section)} in {snapshot.path} is a section, not a setting; edit the "
            "file by hand",
            usage=True,
        )
    if not names:
        return False, snapshot.path
    config_store.save_settings(snapshot, dict.fromkeys(names))
    return True, snapshot.path


def store_key(name: str, value: str) -> str:
    """`secrets set` without the printing, shared with setup and the interface: refuse legacy
    mode (ServiceError), save ``value`` in the secrets file and say so. after_save() gives the
    warnings to show with it."""
    refuse_in_legacy_mode("the secrets file")
    config_store.save_secret(name, value)
    return f"{name} saved in the secrets file ({config_store.config_dir()})"


# --- after a save --------------------------------------------------------------------------


def env_override(name: str) -> str | None:
    """The warning to show after saving ``name`` while a real environment variable outranks
    it, or None. A renamed setting's old name (config.ALIASES) in the environment outranks it
    too; the warning names the variable that is set (the new one when both are, since it wins
    there)."""
    name = current_name(name)
    for variable in (name, *former_names(name)):
        if variable in os.environ:
            old = f" (the old name of {name})" if variable != name else ""
            return f"the environment variable {variable}{old} is set and overrides the saved value"
    return None


# The settings settings_checks.persona_problem() reads: saving one can make the persona go out.
_PERSONA_INPUTS = frozenset(
    {
        "PROMPT_PERSONA",
        "PROMPT_PROFILE",
        "PROMPT_PRO_PROFILE",
        "PROMPT_LOCAL_PROFILE",
        "PROMPT_PROFILE_OVERRIDES",
        "PROMPT_EXTRA_PATTERNS",
        "PROMPT_GATE_PACKS",
        "PROMPT_LOCAL_ONLY",
        "PROMPT_GATE_LOCAL",
    }
)


def persona_warning(name: str) -> str | None:
    """The warning to show after saving ``name`` when the effective persona now matches the
    data-protection patterns and is sent (`config validate`'s problem: finding names only,
    never the text), or None. The value stays saved: a persona never blocks a call."""
    if name not in _PERSONA_INPUTS:
        return None
    from .settings_checks import persona_problem

    return persona_problem(load_layers()[1])


def recreate_note() -> str | None:
    """The warning for a save that creates config.toml again behind a link whose target is
    missing, which ends the triggers' stop (config._saved_layer()), or None. Asked before the
    save: after it, the file is there."""
    path = paths.settings_file()
    if not config_files.lexists(path) or os.path.exists(path):
        return None
    return (
        f"{path.name} was missing and was created again; earlier settings, such as "
        "PROMPT_LOCAL_ONLY, are not in it"
    )


def after_save(name: str) -> list[str]:
    """The warnings to show after saving or removing ``name``; setup and the interface show
    them too."""
    return [note for note in (env_override(name), persona_warning(name)) if note]
