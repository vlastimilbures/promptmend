"""`config` and `secrets`: the settings and API keys, printed over settings_service.py (the
checks and saves setup and the interface share) and config_store.py. A key is read only from
stdin or a hidden prompt, never from an argument, and no command prints one."""

from __future__ import annotations

import typer

from .. import config, config_store, factory, paths, settings_service
from ..config import ConfigLayers, env_names, secret_names
from ..redaction import safe_repr
from . import common
from .common import guard

config_app = typer.Typer(
    name="config",
    no_args_is_help=True,
    add_completion=False,
    help="Show, check and change the settings (config.toml).",
)
secrets_app = typer.Typer(
    name="secrets",
    no_args_is_help=True,
    add_completion=False,
    help="Save, check or remove API keys in the secrets file. Keys are never arguments.",
)

_NAME = typer.Argument(..., help="A setting name, e.g. PROMPT_PROVIDER", show_default=False)
_SECRET = typer.Argument(..., help=", ".join(secret_names()), show_default=False)
_YES = typer.Option(False, "--yes", "-y", help="Do it without asking")


def _setting(name: str) -> str:
    """``name`` checked to be a setting; an old name (config.ALIASES) gives its new one."""
    if name not in env_names() and name not in config.ALIASES:
        raise typer.BadParameter(f"{safe_repr(name)} is not a setting; see `config show`")
    return settings_service.current_name(name)


def _renamed(name: str) -> None:
    if note := settings_service.renamed_note(name):
        typer.echo(note)


def _secret(name: str) -> str:
    try:
        return config_store.secret_name(name)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None


def _warn_after_save(name: str) -> None:
    for note in settings_service.after_save(name):
        common.warn(note)


# --- config -------------------------------------------------------------------------------


def layers_lines(layers: ConfigLayers, raw: bool) -> list[str]:
    lines = ["Read from, lowest precedence first:"]
    for layer in layers.layers:
        label = common.source_label(layer.source)
        if layer.source == config.DEFAULT_SOURCE:
            lines.append(f"  {label}")
            continue
        lines.append(f"  {label} ({len(layer.values)} setting(s))")
        if raw:
            for name in env_names():
                if name in layer.values:
                    entry = config.Entry(layer.values[name], layer.source)
                    lines.append(f"      {name} = {common.shown_value(name, entry)}")
    if settings_service.legacy_env():
        lines.append(
            f"  ({paths.ENV_FILE_VAR} is set: config.toml and the secrets file are not read)"
        )
    return lines


@config_app.command("show", short_help="Each setting's effective value and where it comes from.")
@guard
def config_show(
    raw: bool = typer.Option(False, "--raw", help="Also list what each settings file sets"),
) -> None:
    """Each setting's effective value and where it comes from. Keys and the persona are shown
    only as set or not set; `overrides` names the files whose value lost to it."""
    layers, _ = settings_service.load_layers()
    for line in layers_lines(layers, raw):
        typer.echo(line)
    typer.echo("")
    width = max(len(n) for n in env_names())
    for name in env_names():
        entry = layers.entries[name]
        notes = [common.source_label(entry.source)]
        if entry.shadows:
            notes.append("overrides " + ", ".join(map(common.source_label, entry.shadows)))
        if entry.rejected:
            bad = ", ".join(map(common.source_label, entry.rejected))
            notes.append(f"invalid value in {bad} ignored")
        typer.echo(f"{name:<{width}}  {common.shown_value(name, entry)}  [{'; '.join(notes)}]")
    common.show_findings(layers, warnings=True)


@config_app.command("get")
@guard
def config_get(name: str = _NAME) -> None:
    """Print one setting's effective value (not for keys: see `secrets status`)."""
    name = _setting(name)
    if name in secret_names():
        common.fail(f"{name} is a secret and is never printed; `secrets status` says if it is set")
    layers, _ = settings_service.load_layers()
    common.show_findings(layers)
    value = layers.entries[name].value
    if settings_service.key_like(name, value):
        common.fail(
            f"{name} holds what looks like a key ({len(value)} chars), so it is not printed; "
            "move the key to `promptmend secrets set`"
        )
    typer.echo(value)


@config_app.command("set")
@guard
def config_set(
    name: str = _NAME,
    value: str = typer.Argument(..., help="The new value", show_default=False),
) -> None:
    """Save a setting in config.toml, after checking it as the CLI would read it. A renamed
    setting's old name saves the new one."""
    given, name = name, _setting(name)
    # Before the value is checked: a refusal then names the new name, and this says why.
    _renamed(given)
    recreated = settings_service.recreate_note()
    saved = settings_service.save_setting(name, value)
    typer.echo(f"{name} saved in {saved.path}")
    if recreated:
        common.warn(recreated)
    _warn_after_save(name)


@config_app.command("unset")
@guard
def config_unset(name: str = _NAME) -> None:
    """Remove a setting from config.toml, so its default applies again (or a name there
    that is no setting). A renamed setting goes under both names, its old and its new one."""
    try:
        removed, path = settings_service.unset_setting(name)
    except settings_service.NotASetting as exc:
        raise typer.BadParameter(str(exc)) from None
    _renamed(name)
    name = settings_service.current_name(name)
    if name not in env_names():
        # Not one of ours, so quoted as an error would quote it: a key-like name is not
        # repeated, a control character shows as its escape.
        typer.echo(f"{safe_repr(name)} removed from {path} (not a setting).")
        return
    if not removed:
        typer.echo(f"{name} is not saved in {path}; nothing to do.")
        return
    if name in secret_names():
        # A key saved there by hand (#454); its value is never shown.
        typer.echo(
            f"{name} removed from {path}; save the key with `promptmend secrets set {name}`."
        )
        return
    typer.echo(f"{name} removed from {path}; its default applies.")
    _warn_after_save(name)


@config_app.command("validate")
@guard
def config_validate() -> None:
    """Check the settings as improve reads them. Exit 4 when there is anything to fix (an
    old setting name that still works is a note)."""
    from ..prompt_builder import system_prompt
    from ..settings_checks import gate_packs_note, model_problems, persona_problem

    problems = []
    try:
        ConfigLayers.resolve().settings()
    except ValueError as exc:
        problems.append(f"improve would stop with: {exc}")
    layers, settings = settings_service.load_layers()
    lines = {f: f"{common.source_label(f.source)}: {f.message}" for f in layers.findings}
    problems += [line for f, line in lines.items() if not f.warning]
    for profile in settings.configured_profiles():
        try:
            system_prompt(profile, "", settings.profile_overrides)
        except ValueError as exc:
            problems.append(str(exc))
    problems += model_problems(settings)
    if flagged := persona_problem(settings):
        problems.append(flagged)
    for problem in dict.fromkeys(problems):
        typer.echo(f"problem: {problem}")
    # An old setting name that still works (config.ALIASES): a note, never a problem.
    for line in dict.fromkeys(line for f, line in lines.items() if f.warning):
        typer.echo(f"note: {line}")
    if note := gate_packs_note(settings):
        typer.echo(f"note: {note}")
    if problems:
        raise typer.Exit(common.PROBLEMS)
    typer.echo("The settings are valid.")


# --- secrets ------------------------------------------------------------------------------


@secrets_app.command("set")
@guard
def secrets_set(
    name: str = _SECRET,
    stdin: bool = typer.Option(
        False, "--stdin", help="Read the key from the first line of stdin instead of asking"
    ),
) -> None:
    """Save an API key in the secrets file (asks with hidden input, or reads --stdin)."""
    _secret(name)
    # Before asking for a key it cannot save.
    settings_service.refuse_in_legacy_mode("the secrets file")
    value = common.read_secret(name, from_stdin=stdin)
    typer.echo(settings_service.store_key(name, value))
    _warn_after_save(name)


@secrets_app.command("status")
@guard
def secrets_status() -> None:
    """Whether each key is set and where it comes from; never the value."""
    layers, settings = settings_service.load_layers()
    width = max(len(n) for n in secret_names())
    for name in secret_names():
        entry = layers.entries[name]
        if not entry.value:
            state = factory.key_state(False, hidden=name in settings.hidden_keys)
            typer.echo(f"{name:<{width}}  {state}")
            continue
        where = common.source_label(entry.source)
        below = layers.keys_below(name)
        also = f" (also set in {', '.join(map(common.source_label, below))})" if below else ""
        typer.echo(f"{name:<{width}}  set  from {where}{also}")
    common.show_findings(layers)


@secrets_app.command("remove")
@guard
def secrets_remove(name: str = _SECRET, yes: bool = _YES) -> None:
    """Delete an API key from the secrets file."""
    _secret(name)
    settings_service.refuse_in_legacy_mode("the secrets file")
    if name not in config_store.saved_secret_names():
        typer.echo(f"{name} is not in the secrets file; nothing to do.")
        return
    common.confirm(f"Delete {name} from the secrets file?", yes=yes)
    config_store.delete_secret(name)
    typer.echo(f"{name} removed from the secrets file.")
    layers, _ = settings_service.load_layers()
    entry = layers.entries[name]
    if entry.value:
        typer.echo(f"{name} is still set, from {common.source_label(entry.source)}.")
