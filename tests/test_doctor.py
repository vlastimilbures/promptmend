"""Each doctor check's verdicts (doctor.py), offline: the runner, the clipboard and the
history store are faked; the CLI-level tests are in tests/test_commands.py."""

from __future__ import annotations

import dataclasses
import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from conftest import LAUNCHER, V0_20_0_BLOCKS, resolved_settings

import promptmend
from promptmend import assets, config_files, deploy, doctor, paths, timing, update_check
from promptmend.config import ConfigLayers, Settings
from promptmend.history import Health


def _runner(
    answers: Mapping[str, str | deploy.CommandFailure] | None = None,
) -> deploy.Runner:
    found = answers or {}
    return lambda argv: found.get(" ".join(argv))


def _status(check_id: str, report: doctor.Report) -> doctor.Check:
    return next(c for c in report.checks if c.id == check_id)


@pytest.fixture
def no_clipboard(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyperclip

    from promptmend import clipboard_guard

    monkeypatch.setattr(clipboard_guard, "is_concealed", lambda: None)
    monkeypatch.setattr(pyperclip, "paste", lambda: "")


# --- install ------------------------------------------------------------------------------


def test_install_reports_the_channel(tmp_path: Path) -> None:
    exe = tmp_path / "bin" / f"promptmend{EXE}"
    exe.parent.mkdir()
    exe.write_text("", "utf-8")
    check = doctor._install_check(deploy.Launcher(exe, "uv"), None)
    assert (check.status, check.data["channel"], check.data["launcher"]) == ("ok", "uv", str(exe))


def test_a_uv_install_is_recognised_without_uv_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#315: the tool's own uv receipt names the launcher, so the install check says uv even
    when `uv` is not on PATH (every command answers not found here). Before, it fell back
    to the running console script."""
    prefix = tmp_path / "uv" / "tools" / "promptmend"
    prefix.mkdir(parents=True)
    exe = tmp_path / "bin" / f"promptmend{EXE}"
    exe.parent.mkdir()
    exe.write_text("", "utf-8")
    (prefix / deploy.UV_RECEIPT).write_text(
        f"[tool]\nentrypoints = [{{ name = 'promptmend', install-path = '{exe}' }}]\n", "utf-8"
    )
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "argv", [str(exe)])
    espanso = tmp_path / "espanso"
    (espanso / "match").mkdir(parents=True)
    report = doctor.run(espanso_dir=espanso, clipboard=False, runner=lambda argv: None)
    install = _status("install", report)
    assert (install.data["channel"], install.data["launcher"]) == ("uv", str(exe))


def test_install_without_a_launcher_guesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = doctor._install_check(None, "nothing found")
    assert (check.status, check.data["channel"]) == ("warn", "unknown")
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text("", "utf-8")
    assert doctor._install_check(None, "x").data["channel"] == "editable"


# --- path_shadow --------------------------------------------------------------------------


EXE = ".exe" if os.name == "nt" else ""


@pytest.fixture(autouse=True)
def _lower_case_pathext(monkeypatch: pytest.MonkeyPatch) -> None:
    # Windows which() appends PATHEXT's spelling (`.EXE` by default); keep the paths exact.
    monkeypatch.setenv("PATHEXT", EXE or ".exe")


def _bin(folder: Path, *names: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        exe = folder / (name + EXE)
        exe.write_text("", "utf-8")
        exe.chmod(0o755)
    return folder


def test_path_shadow_ok_with_the_own_launcher(tmp_path: Path) -> None:
    own = _bin(tmp_path / "own", "promptmend")
    found = deploy.Launcher(own / f"promptmend{EXE}", "uv")
    check = doctor._path_shadow_check(found, environ={"PATH": str(own)})
    assert check.status == "ok"
    assert check.data["found"] == str(own / f"promptmend{EXE}")


def test_path_shadow_info_when_not_on_path_or_no_launcher(tmp_path: Path) -> None:
    own = _bin(tmp_path / "own", "promptmend")
    found = deploy.Launcher(own / f"promptmend{EXE}", "uv")
    check = doctor._path_shadow_check(found, environ={"PATH": str(tmp_path / "empty")})
    assert (check.status, check.message) == ("info", "`promptmend` is not on PATH")
    assert doctor._path_shadow_check(None, environ={"PATH": str(own)}).status == "info"


@pytest.mark.parametrize(
    ("folder", "venv", "hint"),
    [
        ("old/bin", None, "uninstall the old CLI, or put {own} earlier on PATH"),
        ("venv/bin", "venv", "a virtual environment is active: run `deactivate`"),
        ("repo/.venv/bin", None, "remove {old} from PATH"),
    ],
)
def test_path_shadow_warns_with_a_hint(
    tmp_path: Path, folder: str, venv: str | None, hint: str
) -> None:
    own = _bin(tmp_path / "own", "promptmend")
    old = _bin(tmp_path / folder, "promptmend")
    environ = {"PATH": os.pathsep.join((str(old), str(own)))}
    if venv:
        environ["VIRTUAL_ENV"] = str(tmp_path / venv)
    check = doctor._path_shadow_check(
        deploy.Launcher(own / f"promptmend{EXE}", "uv"), environ=environ
    )
    assert check.status == "warn"
    assert check.message == (
        f"`promptmend` on PATH is {old / f'promptmend{EXE}'}, not the installed launcher "
        f"{own / f'promptmend{EXE}'}: " + hint.format(own=own, old=old)
    )
    assert check.data == {
        "command": "promptmend",
        "found": str(old / f"promptmend{EXE}"),
        "launcher": str(own / f"promptmend{EXE}"),
    }


# --- version and update (#197) ------------------------------------------------------------


def _install(channel: str, editable: bool = False) -> doctor.Check:
    return doctor.Check("install", "ok", "", {"channel": channel, "editable": editable})


def test_version_with_a_newer_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "installed_version", lambda: "0.21.0")
    update = update_check.UpdateStatus(update_check.AVAILABLE, "0.22.0", "2026-10-07T12:00:00Z")
    check = doctor._version_check(update, _install("homebrew"))
    assert check.status == doctor.INFO
    assert check.message == (
        "promptmend 0.21.0, 0.22.0 available: brew update && brew upgrade promptmend"
    )
    assert {k: check.data[k] for k in ("latest", "update_available", "checked_at")} == {
        "latest": "0.22.0",
        "update_available": True,
        "checked_at": "2026-10-07T12:00:00Z",
    }
    assert set(check.data) == set(doctor.DATA_KEYS["version"])
    # A checkout's own update wins over its uv launcher.
    editable = doctor._version_check(update, _install("uv", editable=True))
    assert editable.message.endswith(f"available: {doctor.upgrade_hint({'editable': True})}")
    assert doctor._version_check(update, None).message.endswith("see docs/install.md")


# On Windows, uv cannot update a tool a running promptmend holds and leaves none (#356): a
# uv-backed hint says to close it first, ahead of the command, which stays whole.
@pytest.mark.parametrize("channel", ["uv", "editable"])
def test_a_windows_uv_hint_says_close_first(channel: str) -> None:
    install = {"channel": "uv", "editable": channel == "editable"}
    command = update_check.upgrade_command(channel, "win32")
    assert doctor.upgrade_hint(install, "win32") == doctor.CLOSE_FIRST + command
    assert doctor.upgrade_hint(install, "darwin") == update_check.upgrade_command(channel, "darwin")


@pytest.mark.parametrize("channel", ["homebrew", "installer", "winget", "script"])
def test_other_hints_are_the_command(channel: str) -> None:
    install = {"channel": channel, "editable": False}
    assert doctor.upgrade_hint(install, "win32") == update_check.upgrade_command(channel)


@pytest.mark.parametrize(
    ("state", "available"),
    [(update_check.LATEST, False), (update_check.UNKNOWN, None), (update_check.OFF, None)],
)
def test_version_without_a_newer_release(
    monkeypatch: pytest.MonkeyPatch, state: str, available: bool | None
) -> None:
    monkeypatch.setattr(doctor, "installed_version", lambda: "0.21.0")
    check = doctor._version_check(update_check.UpdateStatus(state), _install("uv"))
    assert (check.status, check.message) == (doctor.INFO, "promptmend 0.21.0")
    assert check.data["update_available"] is available


def test_run_checks_for_an_update_unless_given_one(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[bool] = []

    def fake_check(on: bool, now: object) -> update_check.UpdateStatus:
        asked.append(on)
        return update_check.UpdateStatus(update_check.AVAILABLE, "99.0.0", "now")

    monkeypatch.setattr(update_check, "_check", fake_check)
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    version = _status("version", report)
    assert asked == [True]
    assert (version.status, version.data["latest"]) == (doctor.INFO, "99.0.0")
    assert "99.0.0 available" in version.message
    assert [c.id for c in report.checks] == list(doctor.CHECK_IDS)
    given = update_check.UpdateStatus(update_check.LATEST, "1.0.0", "then")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner(), update=given)
    assert asked == [True]
    assert _status("version", report).data["latest"] == "1.0.0"


def test_run_asks_nothing_when_the_setting_is_bad(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed: a rejected PROMPT_UPDATE_CHECK may have meant off, so nothing is asked,
    although repair mode falls back to the default (on) for the rest of the report."""
    monkeypatch.setenv("PROMPT_UPDATE_CHECK", "maybe")
    asked: list[bool] = []

    def fake_fetch() -> str:
        asked.append(True)
        return "99.0.0"

    monkeypatch.setattr(update_check, "_fetch", fake_fetch)
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    assert asked == []
    version = _status("version", report)
    assert (version.message, version.data["update_available"]) == (
        f"promptmend {promptmend.__version__}",
        None,
    )


# --- config and keys ----------------------------------------------------------------------


def _config(**changes: Any) -> doctor.Check:
    layers = ConfigLayers.resolve(strict=False)
    return doctor._config_check(layers, changes.get("strict"))


def test_config_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _config().data["mode"] == "legacy"
    monkeypatch.delenv("PROMPTMEND_ENV")
    assert _config().data["mode"] == "defaults"
    assert _config().status == "ok"
    env = paths.user_config_dir() / ".env"
    env.parent.mkdir(parents=True)
    env.write_text("PROMPT_PROFILE=general\n", "utf-8")
    # A .env that PROMPTMEND_ENV does not name is ignored without a finding.
    assert (_config().data["mode"], _config().status) == ("defaults", "ok")
    paths.settings_file().write_text('config_version = 1\nNO_SETTING = "x"\n', "utf-8")
    check = _config()
    assert (check.data["mode"], check.status) == ("saved", "warn")
    assert check.data["findings"][0]["source"] == f"file:{paths.settings_file()}"
    # Each finding says whether it is only a warning (an old setting name, #403): this one is not.
    assert check.data["findings"][0]["warning"] is False


def test_config_strict_error_fails() -> None:
    check = _config(strict="PROMPT_LOCAL_ONLY must be true or false")
    assert (check.status, check.data["valid"]) == ("fail", False)


def _keys(
    monkeypatch: pytest.MonkeyPatch,
    provider: str = "openrouter",
    local_only: bool = False,
    triggers: list[assets.Trigger] | None = None,
    deployed: bool = True,
    **env: str,
) -> doctor.Check:
    monkeypatch.setenv("PROMPT_PROVIDER", provider)
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true" if local_only else "false")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    layers = ConfigLayers.resolve(strict=False)
    shipped = assets.triggers() if triggers is None else triggers
    return doctor._keys_check(layers, layers.settings(), shipped, deployed)


# -ip- names no provider, so it needs PROMPT_PRO_PROVIDER's key; -if- stays on OpenRouter.
def test_keys_follow_the_pro_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    check = _keys(monkeypatch, PROMPT_PRO_PROVIDER="openai", OPENROUTER_API_KEY="k")
    assert check.status == "fail"
    assert check.data["triggers"] == {"OPENAI_API_KEY": ["-ip-"]}
    assert check.message == f"-ip- uses OpenAI, but OPENAI_API_KEY is not set: {IN_LEGACY}"


# In legacy mode (PROMPTMEND_ENV, the conftest default) `secrets set` refuses, so a missing
# key's message names the .env, never its path; in saved mode it names the command (#456).
IN_LEGACY = "add it to the .env that PROMPTMEND_ENV names"


def test_keys_name_the_triggers_that_need_them(monkeypatch: pytest.MonkeyPatch) -> None:
    check = _keys(monkeypatch)
    assert check.status == "fail"
    assert check.message == (
        f"-i-, -iok-, -ip-, -if- use OpenRouter, but OPENROUTER_API_KEY is not set: {IN_LEGACY}"
    )
    assert check.data["triggers"] == {"OPENROUTER_API_KEY": ["-i-", "-iok-", "-ip-", "-if-"]}
    assert "PROMPT_PROVIDER" not in check.message
    # Before a deploy: what one would write, as a warning.
    check = _keys(monkeypatch, deployed=False)
    assert check.status == "warn"
    assert "will use OpenRouter once deployed" in check.message
    # PROMPT_LOCAL_ONLY refuses OpenRouter, so its key is never needed.
    assert _keys(monkeypatch, local_only=True).status == "ok"


def test_keys_only_count_active_rewrite_triggers(monkeypatch: pytest.MonkeyPatch) -> None:
    local = [
        assets.Trigger("-il-", "prompts-llm.yml", True, "improve", "ollama"),
        assets.Trigger("-ic-", "prompts-llm.yml", False, "improve", "anthropic"),
        assets.Trigger("-p-", "prompts-template.yml", True, "persona"),
    ]
    assert _keys(monkeypatch, "ollama", triggers=local).status == "ok"
    # A trigger naming no provider runs on PROMPT_PROVIDER.
    bare = [assets.Trigger("-x-", "prompts-llm.yml", True, "improve")]
    check = _keys(monkeypatch, "anthropic", triggers=bare)
    assert check.message == f"-x- uses Anthropic, but ANTHROPIC_API_KEY is not set: {IN_LEGACY}"


def test_keys_mention_prompt_provider_only_for_a_bare_improve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "-".join(("test", "key"))
    check = _keys(monkeypatch, "anthropic", OPENROUTER_API_KEY=key)
    assert check.status == "warn"
    assert check.message == (
        "PROMPT_PROVIDER (a bare `promptmend improve`, the Try tab) is anthropic, "
        f"but ANTHROPIC_API_KEY is not set: {IN_LEGACY}"
    )
    check = _keys(monkeypatch, OPENROUTER_API_KEY=key)
    assert check.status == "ok"
    assert check.data["keys"]["OPENROUTER_API_KEY"] == {
        "set": True,
        "source": "env",
        "empty_in_environment": False,
    }
    assert key not in check.message


# The message names the command that sets a missing key (#456): `secrets set`, never the
# variable alone; a key is never an argument, so it takes no value.
def test_keys_name_the_command_that_sets_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PROMPTMEND_ENV")
    check = _keys(monkeypatch)
    assert check.message == (
        "-i-, -iok-, -ip-, -if- use OpenRouter, but OPENROUTER_API_KEY is not set: "
        "run `promptmend secrets set OPENROUTER_API_KEY` in a terminal"
    )


# An empty environment variable outranks the saved key (the documented layering, kept), so
# `secrets set` would not help: the check says the variable is set and empty and overrides
# the saved key, in either mode, and never shows the key (#456). A value of only whitespace
# counts as empty, as the key setting parses it (str.strip).
@pytest.mark.parametrize("blank", ["", "   ", "\t"])
@pytest.mark.parametrize("legacy", [False, True])
def test_keys_name_an_empty_environment_variable_over_a_saved_key(
    monkeypatch: pytest.MonkeyPatch, legacy: bool, blank: str
) -> None:
    from promptmend import config_store, settings_service

    if legacy:
        Path(os.environ["PROMPTMEND_ENV"]).write_text(f"OPENROUTER_API_KEY={KEY}\n", "utf-8")
    else:
        monkeypatch.delenv("PROMPTMEND_ENV")
        settings_service.store_key("OPENROUTER_API_KEY", KEY)
    hidden = (
        "OPENROUTER_API_KEY is set and empty in the environment and overrides the saved key: "
        "unset OPENROUTER_API_KEY there"
    )
    check = _keys(monkeypatch, OPENROUTER_API_KEY=blank)
    assert check.status == "fail"
    assert check.message == f"-i-, -iok-, -ip-, -if- use OpenRouter, but {hidden}"
    assert KEY not in check.message
    # doctor --json: the one added key says why (schema_version stays 1).
    assert check.data["keys"]["OPENROUTER_API_KEY"] == {
        "set": False,
        "source": None,
        "empty_in_environment": True,
    }
    assert check.data["keys"]["OPENAI_API_KEY"]["empty_in_environment"] is False
    # Not needed by any trigger: the listing says so too.
    check = _keys(monkeypatch, "ollama", triggers=[], OPENROUTER_API_KEY=blank)
    assert check.status == "ok"
    assert "OPENROUTER_API_KEY: empty in the environment, over the saved key" in check.message
    # The bare provider's warning.
    check = _keys(monkeypatch, triggers=[], OPENROUTER_API_KEY=blank)
    assert check.message.endswith(f"is openrouter, but {hidden}")
    # Without a saved key an empty variable is only a missing key.
    monkeypatch.delenv("OPENROUTER_API_KEY")
    if legacy:
        Path(os.environ["PROMPTMEND_ENV"]).write_text("", "utf-8")
    else:
        config_store.delete_secret("OPENROUTER_API_KEY")
    check = _keys(monkeypatch, OPENROUTER_API_KEY=blank)
    assert "is not set:" in check.message
    assert check.data["keys"]["OPENROUTER_API_KEY"]["empty_in_environment"] is False


# A key of only whitespace is no key (the setting strips it, so every trigger that needs it
# fails): doctor reports it not set, as a missing key, never set (#456).
@pytest.mark.parametrize("blank", ["   ", "\t"])
def test_a_blank_key_is_not_set(monkeypatch: pytest.MonkeyPatch, blank: str) -> None:
    check = _keys(monkeypatch, OPENROUTER_API_KEY=blank)
    assert check.status == "fail"
    assert check.message == (
        f"-i-, -iok-, -ip-, -if- use OpenRouter, but OPENROUTER_API_KEY is not set: {IN_LEGACY}"
    )
    assert check.data["keys"]["OPENROUTER_API_KEY"] == {
        "set": False,
        "source": None,
        "empty_in_environment": False,
    }
    check = _keys(monkeypatch, "ollama", triggers=[], OPENROUTER_API_KEY=blank)
    assert "OPENROUTER_API_KEY: not set" in check.message


def _deploy(espanso: Path, name: str, text: str) -> None:
    (espanso / "match").mkdir(parents=True, exist_ok=True)
    (espanso / "match" / name).write_text(text, "utf-8")


def test_deployed_triggers_read_the_files_espanso_has(tmp_path: Path) -> None:
    shipped, deployed = doctor.deployed_triggers(tmp_path)
    assert (shipped, deployed) == (assets.triggers(), False)
    text = deploy.render(assets.read_match("prompts-llm.yml"), LAUNCHER)
    # A user who commented out -ip- in the deployed file.
    _deploy(tmp_path, "prompts-llm.yml", text.replace('- trigger: "-ip-"', '# - trigger: "-ip-"'))
    found, deployed = doctor.deployed_triggers(tmp_path)
    assert deployed
    active = [t.trigger for t in found if t.active and t.command == "improve"]
    assert active == ["-i-", "-iok-", "-if-", "-il-", "-ilm-"]
    assert {t.provider for t in found if t.trigger == "-il-"} == {"ollama"}


def _older_ip(tmp_path: Path) -> list[assets.Trigger]:
    """The triggers of a deployed prompts-llm.yml from before #278: -ip- names OpenRouter."""
    text = deploy.render(assets.read_match("prompts-llm.yml"), LAUNCHER)
    old = '"--trigger-id", "ip", "--provider", "openrouter", "--tier"'
    _deploy(tmp_path, "prompts-llm.yml", text.replace('"--trigger-id", "ip", "--tier"', old))
    found, deployed = doctor.deployed_triggers(tmp_path)
    assert deployed
    return found


# An older deployed -ip- still names OpenRouter: a PROMPT_PRO_PROVIDER set to another provider
# does not reach it until a deploy, which pro_provider says (#278). -if- never counts.
def test_pro_provider_warns_about_an_older_deployed_ip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    found = _older_ip(tmp_path)
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", "anthropic")
    settings = resolved_settings()
    assert doctor.stale_pro_pins(found, settings) == {"-ip-": "openrouter"}
    check = doctor._pro_provider_check(settings, found, True)
    assert check.status == "warn"
    assert check.data == {
        "pro_provider": "anthropic",
        "deployed": True,
        "stale": {"-ip-": "openrouter"},
    }
    assert check.message.startswith(
        "the deployed -ip- is from an older release and still names openrouter, so "
        "PROMPT_PRO_PROVIDER=anthropic does not apply to it; redeploy to apply it "
        "(`promptmend espanso deploy`, "
    )
    assert "`promptmend espanso deploy --on-conflict ours`" in check.message
    # The keys check follows the deployed file: OpenRouter's key, not Anthropic's.
    keys = doctor._keys_check(ConfigLayers.resolve(strict=False), settings, found, True)
    assert keys.data["triggers"] == {"OPENROUTER_API_KEY": ["-i-", "-iok-", "-ip-", "-if-"]}
    # Not deployed yet, the default, or the current file: nothing to warn about.
    assert doctor._pro_provider_check(settings, found, False).status == "ok"
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", "openrouter")
    assert doctor._pro_provider_check(resolved_settings(), found, True).status == "ok"
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", "openai")
    current = assets.triggers()
    check = doctor._pro_provider_check(resolved_settings(), current, True)
    assert (check.status, check.message) == ("ok", "the pro tier runs on openai")
    inactive = [dataclasses.replace(t, active=False) for t in found]
    assert doctor.stale_pro_pins(inactive, resolved_settings()) == {}


# A file deployed by v0.7.0 to v0.20.0 is no longer read for its triggers (#414): each reads
# as one with no command line, so the keys check names none of them and no old -ip- pin is
# reported. match_files still fails it as stale and names the deploy, which replaces it
# (tests/test_deploy.py, the 0.20.0 cases).
def test_shell_form_triggers_read_as_static(monkeypatch: pytest.MonkeyPatch, espanso: Path) -> None:
    found = assets.triggers_in(V0_20_0_BLOCKS, "prompts-llm.yml")
    assert [(t.trigger, t.active, t.command, t.provider, t.tier) for t in found] == [
        ("-i-", True, None, None, None),
        ("-ip-", True, None, None, None),
    ]
    monkeypatch.setenv("PROMPT_PROVIDER", "ollama")
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", "openai")
    settings = resolved_settings()
    assert doctor.stale_pro_pins(found, settings) == {}
    keys = doctor._keys_check(ConfigLayers.resolve(strict=False), settings, found, True)
    assert keys.data["triggers"] == {}
    manifest = deploy.Manifest.load()
    deploy.apply(deploy.plan(espanso, LAUNCHER, manifest))
    old = (Path(__file__).parent / "golden" / "match-0.20.0" / "prompts-llm.yml").read_text("utf-8")
    target = espanso / "match" / "prompts-llm.yml"
    target.write_text(old.replace(deploy.PLACEHOLDER, LAUNCHER), "utf-8")
    deployed, read = doctor.deployed_triggers(espanso)
    assert read
    assert all(t.command is None for t in deployed if t.file == "prompts-llm.yml")
    check = doctor._match_check(espanso, LAUNCHER, deploy.Manifest.load())
    assert (check.status, check.message) == (
        "fail",
        "prompts-llm.yml: stale; run `promptmend espanso deploy`",
    )


# A deployed pin that names no provider is never counted, so its text is never echoed.
def test_stale_pro_pins_ignore_unknown_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", "openai")
    odd = [assets.Trigger("-ip-", "prompts-llm.yml", True, "improve", "sk-secret", None, "pro")]
    assert doctor.stale_pro_pins(odd, resolved_settings()) == {}


# The fallback espanso check, when the check itself raises, still names the folder read.
def test_espanso_check_failure_keeps_the_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(doctor, "espanso_check", broken)
    report = doctor.run(clipboard=False, espanso_dir=tmp_path, runner=lambda argv: None)
    check = next(c for c in report.checks if c.id == "espanso")
    assert (check.status, check.data["config_dir"]) == ("fail", str(tmp_path))


# A pin other than OpenRouter was written in by hand: the message says so, not "older".
def test_pro_provider_names_a_hand_written_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", "openai")
    edited = [assets.Trigger("-ip-", "prompts-llm.yml", True, "improve", "anthropic", None, "pro")]
    check = doctor._pro_provider_check(resolved_settings(), edited, True)
    assert check.status == "warn"
    assert check.message.startswith("the deployed -ip- names anthropic itself, so ")


# --- local servers (#220) -----------------------------------------------------------------


def _servers(monkeypatch: pytest.MonkeyPatch, answering: set[str]) -> doctor.Check:
    from promptmend import local_probe

    asked: list[str] = []

    def get(url: str) -> None:
        asked.append(url)
        if not any(port in url for port in answering):
            raise OSError("refused")

    monkeypatch.setattr(local_probe, "_get", get)
    layers = ConfigLayers.resolve(strict=False)
    settings = layers.settings()
    check = doctor.local_servers_check(layers, settings, assets.triggers(), True)
    # Asked at the same time (#315), so in either order.
    assert sorted(asked) == ["http://127.0.0.1:11434/api/tags", "http://127.0.0.1:1234/v1/models"]
    return check


def test_local_servers_say_what_a_local_trigger_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    check = _servers(monkeypatch, set())
    assert check.status == "info"
    assert check.message == (
        "-il- needs Ollama (no answer at OLLAMA_BASE_URL): start it, or install it from "
        "https://ollama.com and run `ollama pull qwen3:8b`; "
        "-ilm- needs LM Studio (no answer at LMSTUDIO_BASE_URL): start it, or install it from "
        "https://lmstudio.ai, load a model and start its server"
    )
    assert check.data["servers"]["ollama"] == {
        "answers": False,
        "triggers": ["-il-"],
        "missing_model": None,
    }
    check = _servers(monkeypatch, {"11434", "1234"})
    assert check.message == "Ollama answers (-il-); LM Studio answers (-ilm-)"


def test_local_servers_name_a_model_ollama_does_not_have(
    monkeypatch: pytest.MonkeyPatch, ollama_models: list[str]
) -> None:
    def check() -> doctor.Check:
        layers = ConfigLayers.resolve(strict=False)
        return doctor.local_servers_check(layers, layers.settings(), assets.triggers(), True)

    assert check().message.startswith("Ollama answers (-il-); ")
    ollama_models.clear()
    missing = check()
    assert missing.status == "info"
    assert missing.message.startswith(
        "-il- needs a model that Ollama does not have: `ollama pull qwen3:8b`; "
    )
    assert missing.data["servers"]["ollama"] == {
        "answers": True,
        "triggers": ["-il-"],
        "missing_model": "qwen3:8b",
    }
    monkeypatch.setenv("OLLAMA_MODEL", "gpt-oss:120b-cloud")  # runs on ollama.com
    assert check().data["servers"]["ollama"]["missing_model"] is None


def test_local_servers_are_asked_at_the_same_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """#315: neither probe waits for the other. Each waits at a barrier both must reach, so
    asking in turn would break it (the timeout only guards against a hang)."""
    import threading

    from promptmend import local_probe

    barrier = threading.Barrier(2, timeout=10)

    def get(url: str) -> None:
        barrier.wait()

    monkeypatch.setattr(local_probe, "_get", get)
    layers = ConfigLayers.resolve(strict=False)
    settings = layers.settings()
    check = doctor.local_servers_check(layers, settings, assets.triggers(), True)
    assert check.message == "Ollama answers (-il-); LM Studio answers (-ilm-)"


def test_a_probe_that_raises_never_stops_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both run to their end; the check then fails as one raising probe always made it."""
    from promptmend import local_probe

    asked: list[str] = []

    def ask(url: str) -> tuple[bool, None]:
        asked.append(url)
        if "11434" in url:
            raise RuntimeError("probe bug")
        return True, None

    monkeypatch.setattr(local_probe, "ask", ask)
    layers = ConfigLayers.resolve(strict=False)
    settings = layers.settings()
    check = doctor._safely(
        "local_servers",
        lambda: doctor.local_servers_check(layers, settings, assets.triggers(), True),
    )
    assert (check.status, check.message) == ("fail", "check failed: RuntimeError: probe bug")
    assert len(asked) == 2


def test_with_update_remakes_only_the_version_check(tmp_path: Path) -> None:
    """The interface's late update check (#315): the version check as doctor makes it for
    that answer, every other check the same."""
    espanso = tmp_path / "espanso"
    (espanso / "match").mkdir(parents=True)
    newer = update_check.UpdateStatus(update_check.AVAILABLE, "99.0.0", "2026-11-15T09:00:00+00:00")
    checking = update_check.UpdateStatus(update_check.CHECKING)
    kwargs: dict[str, Any] = {"espanso_dir": espanso, "launcher": LAUNCHER, "clipboard": False}
    early = doctor.run(runner=_runner(), update=checking, **kwargs)
    assert _status("version", early).data["update_available"] is None
    late = doctor.with_update(early, newer)
    direct = doctor.run(runner=_runner(), update=newer, **kwargs)
    assert late.to_json() == direct.to_json()
    assert [c for c in late.checks if c.id != "version"] == [
        c for c in early.checks if c.id != "version"
    ]


def test_a_given_plan_counts_only_for_the_same_comparison(tmp_path: Path) -> None:
    """#315: doctor takes the interface's plan only when it compares the same folder,
    launcher and manifest; otherwise it makes its own. The same folder once resolved
    (#339): a linked one shares the interface's plan of the folder it points to."""
    espanso = tmp_path / "espanso"
    (espanso / "match").mkdir(parents=True)
    manifest = deploy.Manifest(tmp_path / "manifest.json")
    found = doctor.Lookups(deploy.Launcher(Path(LAUNCHER), "uv"), None, manifest, None)
    text = deploy.launcher_text(LAUNCHER)

    def files(plan: deploy.Plan, where: Path = espanso) -> list[str]:
        report = doctor.run(
            espanso_dir=where, clipboard=False, runner=_runner(), found=found, plan=plan
        )
        return [f["state"] for f in _status("match_files", report).data["files"]]

    for planned in (deploy.plan(espanso, text, manifest), deploy.plan(tmp_path, text, manifest)):
        planned.steps[0].state = "marked"
        assert ("marked" in files(planned)) == (planned.espanso_dir == espanso)
    # A linked folder: the interface's plan is of the resolved one, so it is shared.
    link = tmp_path / "linked-espanso"
    try:
        link.symlink_to(espanso, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here (Windows without the privilege)")
    planned = deploy.plan(deploy.resolved(link), text, manifest)
    planned.steps[0].state = "marked"
    assert "marked" in files(planned, link)
    # ...but not a plan of another folder the link does not point to.
    other = deploy.plan(tmp_path, text, manifest)
    other.steps[0].state = "marked"
    assert "marked" not in files(other, link)


def test_local_servers_never_ask_another_host(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import local_probe

    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.example.com")
    monkeypatch.setattr(local_probe, "_get", lambda url: pytest.fail(f"asked {url}"))
    layers = ConfigLayers.resolve(strict=False)
    settings = layers.settings()
    only = [t for t in assets.triggers() if t.trigger == "-il-"]
    check = doctor.local_servers_check(layers, settings, only, True)
    assert check.message == "Ollama (-il-) is not on this machine; not asked"
    assert check.data["servers"]["ollama"]["answers"] is None
    none = doctor.local_servers_check(layers, settings, [], False)
    assert none.message == "no trigger uses Ollama or LM Studio"


def test_local_servers_on_localhost_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """#365: Windows tries localhost as ::1 first, about 2 s per call to a server on 127.0.0.1
    only; the check says so, and how to set the URL, without warning."""
    from promptmend import local_probe

    monkeypatch.setattr(local_probe, "_get", lambda url: None)
    triggers = assets.triggers()

    def check(plat: str = "win32") -> doctor.Check:
        layers = ConfigLayers.resolve(strict=False)
        return doctor.local_servers_check(layers, layers.settings(), triggers, True, plat)

    quiet = check()
    assert quiet.message == "Ollama answers (-il-); LM Studio answers (-ilm-)"
    assert quiet.data["slow_localhost"] == []
    # Set in the real environment: `config set` would not override it.
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434/")
    monkeypatch.setenv("LMSTUDIO_BASE_URL", "http://user:pw@LOCALHOST:1234/v1")
    slow = check()
    assert slow.status == doctor.INFO
    assert slow.message == (
        "Ollama answers (-il-); on Windows each -il- call may wait about 2 s for ::1 at "
        "localhost: set OLLAMA_BASE_URL to http://127.0.0.1:11434/ in the environment; "
        "LM Studio answers (-ilm-); on Windows each -ilm- call may wait about 2 s for ::1 at "
        "localhost: use 127.0.0.1 for localhost in LMSTUDIO_BASE_URL, set in the environment"
    )
    assert "pw" not in slow.message
    assert slow.data["slow_localhost"] == ["OLLAMA_BASE_URL", "LMSTUDIO_BASE_URL"]
    assert doctor.Report((slow,)).to_json()["checks"]["local_servers"]["data"][
        "slow_localhost"
    ] == ["OLLAMA_BASE_URL", "LMSTUDIO_BASE_URL"]
    # Elsewhere localhost costs nothing.
    other = check("darwin")
    assert other.message == "Ollama answers (-il-); LM Studio answers (-ilm-)"
    assert other.data["slow_localhost"] == []


def test_localhost_note_says_where_to_change_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Legacy mode's .env is edited (`config set` refuses there); only a config.toml value
    gets the `config set` command."""
    from promptmend import local_probe

    monkeypatch.setattr(local_probe, "_get", lambda url: None)
    only = [t for t in assets.triggers() if t.trigger == "-il-"]

    def message() -> str:
        layers = ConfigLayers.resolve(strict=False)
        return doctor.local_servers_check(layers, layers.settings(), only, True, "win32").message

    legacy = Path(os.environ["PROMPTMEND_ENV"])
    legacy.write_text("OLLAMA_BASE_URL=http://localhost:11434\n", "utf-8")
    assert message().endswith(
        f"set OLLAMA_BASE_URL to http://127.0.0.1:11434 in {legacy.expanduser()}"
    )
    monkeypatch.delenv("PROMPTMEND_ENV")
    paths.settings_file().parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file().write_text(
        'config_version = 1\nOLLAMA_BASE_URL = "http://localhost:11434"\n', "utf-8"
    )
    assert message().endswith(
        "set OLLAMA_BASE_URL to http://127.0.0.1:11434 "
        "(`promptmend config set OLLAMA_BASE_URL http://127.0.0.1:11434`)"
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:99999",
        "http://localhost:11434/?k=v",
        "http://localhost:11434/#frag",
        "http://localhost:11434/api",
        # #365 review: a token in the path is never quoted back.
        "http://localhost:11434/sk-or-v1-0123456789abcdef0123456789abcdef",
    ],
)
def test_localhost_note_quotes_no_odd_url(url: str) -> None:
    note = doctor._localhost_note("OLLAMA_BASE_URL", url, ["-il-"], "file:x.toml")
    assert note.endswith(": use 127.0.0.1 for localhost in OLLAMA_BASE_URL, set in x.toml")
    assert "sk-or" not in note


def test_localhost_note_quotes_the_default_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    toml = f"file:{paths.settings_file()}"
    ollama = doctor._localhost_note("OLLAMA_BASE_URL", "http://localhost", ["-il-"], toml)
    assert ollama.endswith(
        "set OLLAMA_BASE_URL to http://127.0.0.1 "
        "(`promptmend config set OLLAMA_BASE_URL http://127.0.0.1`)"
    )
    lmstudio = doctor._localhost_note(
        "LMSTUDIO_BASE_URL", "http://localhost:4321/v1/", ["-ilm-"], toml
    )
    assert lmstudio.endswith(
        "set LMSTUDIO_BASE_URL to http://127.0.0.1:4321/v1/ (`promptmend "
        "config set LMSTUDIO_BASE_URL http://127.0.0.1:4321/v1/`)"
    )
    # A URL the gate would call a key (a user pattern, say) is never quoted, whatever its shape.
    from promptmend import redaction

    monkeypatch.setattr(redaction, "looks_like_a_key", lambda value: True)
    keyish = doctor._localhost_note(
        "LMSTUDIO_BASE_URL", "http://localhost:1234/v1", ["-ilm-"], toml
    )
    assert keyish.endswith(": use 127.0.0.1 for localhost in LMSTUDIO_BASE_URL")


def test_cli_path_names_the_windows_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "promptmend.exe"
    exe.write_text("", "utf-8")
    monkeypatch.setattr(sys, "argv", [str(tmp_path / f"promptmend{EXE}")])
    monkeypatch.setattr(sys, "platform", "win32")
    assert doctor._cli_check().data["path"] == str(exe)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert doctor._cli_check().data["path"] == str(tmp_path / f"promptmend{EXE}")


# --- Espanso, match files, launcher -------------------------------------------------------


def test_espanso_not_found_and_not_running(tmp_path: Path) -> None:
    check, target = doctor.espanso_check(_runner(), None)
    assert (check.status, check.data["found"], check.data["running"]) == ("warn", False, None)
    assert target == deploy.default_espanso_dir()
    path, status = {"espanso path config": str(tmp_path)}, "espanso status"
    stopped = deploy.CommandFailure(found=True, returncode=1)
    check, _ = doctor.espanso_check(_runner({**path, status: stopped}), None)
    assert (check.status, check.data["running"]) == ("warn", False)
    # `espanso status` gave no answer: not known, never "not running".
    for failure, why in (
        (deploy.CommandFailure(found=True, timed_out=True), "timed out"),
        (deploy.CommandFailure(found=True, error="no permission"), "no permission"),
    ):
        check, _ = doctor.espanso_check(_runner({**path, status: failure}), None)
        assert (check.status, check.data["running"]) == ("warn", None)
        assert check.message.startswith("cannot tell whether Espanso runs: ")
        assert why in check.message
    answers = {"espanso path config": str(tmp_path), "espanso status": "espanso is not running"}
    assert doctor.espanso_check(_runner(answers), None)[0].data["running"] is False


def test_match_files_in_sync_edited_and_unknown(espanso: Path) -> None:
    manifest = deploy.Manifest.load()
    check = doctor._match_check(espanso, LAUNCHER, manifest)
    assert check.status == "fail"  # all missing
    deploy.apply(deploy.plan(espanso, LAUNCHER, manifest))
    assert doctor._match_check(espanso, LAUNCHER, deploy.Manifest.load()).status == "ok"
    target = espanso / "match" / "prompts-core.yml"
    target.write_text(target.read_text("utf-8") + "# mine\n", "utf-8")
    check = doctor._match_check(espanso, LAUNCHER, deploy.Manifest.load())
    assert check.status == "warn"
    assert {"name": "prompts-core.yml", "state": "modified"} in check.data["files"]
    assert "no launcher" in doctor._match_check(espanso, None, deploy.Manifest.load()).message
    assert "manifest" in doctor._match_check(espanso, LAUNCHER, None).message


def test_match_files_through_a_linked_espanso_folder(
    tmp_path: Path, espanso: Path, no_clipboard: None
) -> None:
    """#339: a deploy keys its manifest by the resolved folder, and doctor given the linked
    folder (as `espanso path config` prints it) keeps the folder as printed. The edited
    file is the regression check: before, doctor missed its manifest entry and called it
    `foreign`, not `modified` (unedited files were `in sync` either way)."""
    link = tmp_path / "linked-espanso"
    try:
        link.symlink_to(espanso, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here (Windows without the privilege)")
    deploy.apply(deploy.plan(deploy.resolved(link), LAUNCHER, deploy.Manifest.load()))
    report = doctor.run(espanso_dir=link, launcher=LAUNCHER, runner=_runner())
    check = _status("match_files", report)
    assert check.status == "ok"
    assert check.data["espanso_dir"] == str(link)
    assert {f["state"] for f in check.data["files"]} == {deploy.IN_SYNC}
    target = link / "match" / "prompts-core.yml"
    target.write_text(target.read_text("utf-8") + "# mine\n", "utf-8")
    report = doctor.run(espanso_dir=link, launcher=LAUNCHER, runner=_runner())
    states = {f["name"]: f["state"] for f in _status("match_files", report).data["files"]}
    assert states.pop("prompts-core.yml") == deploy.MODIFIED
    assert set(states.values()) == {deploy.IN_SYNC}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths ignore case")
def test_match_files_through_another_spelling_on_windows(espanso: Path, no_clipboard: None) -> None:
    """#339: the Espanso folder spelled in another case still finds the manifest entries a
    deploy keyed by the resolved folder, so an edited file is `modified`, not `foreign`."""
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    target = espanso / "match" / "prompts-core.yml"
    target.write_text(target.read_text("utf-8") + "# mine\n", "utf-8")
    spelled = Path(str(espanso).upper())
    report = doctor.run(espanso_dir=spelled, launcher=LAUNCHER, runner=_runner())
    check = _status("match_files", report)
    assert check.data["espanso_dir"] == str(spelled)
    states = {f["name"]: f["state"] for f in check.data["files"]}
    assert states.pop("prompts-core.yml") == deploy.MODIFIED
    assert set(states.values()) == {deploy.IN_SYNC}


def test_launcher_checks(tmp_path: Path, espanso: Path) -> None:
    assert doctor._launcher_check(LAUNCHER, None).status == "warn"
    assert doctor._launcher_check(LAUNCHER, deploy.Manifest.load()).status == "info"
    exe = tmp_path / f"promptmend{EXE}"
    exe.write_text("", "utf-8")
    deploy.apply(deploy.plan(espanso, str(exe), deploy.Manifest.load()))
    check = doctor._launcher_check(str(exe), deploy.Manifest.load())
    assert (check.status, check.data["drift"]) == ("ok", False)


def test_launcher_check_warns_about_another_launcher(tmp_path: Path, espanso: Path) -> None:
    other = tmp_path / "other" / f"promptmend{EXE}"
    other.parent.mkdir()
    other.write_text("", "utf-8")
    deploy.apply(deploy.plan(espanso, str(other), deploy.Manifest.load()))
    check = doctor._launcher_check(str(tmp_path / f"promptmend{EXE}"), deploy.Manifest.load())
    assert (check.status, check.data["drift"]) == ("warn", True)
    assert "redeploy" not in check.message


# #212: the match files hold a Windows launcher with `/`; the same path is no drift.
def test_same_launcher_ignores_slashes_and_case_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ntpath
    import types

    monkeypatch.setattr(doctor, "os", types.SimpleNamespace(path=ntpath))
    deployed = "C:/Users/me/.local/bin/promptmend.exe"
    assert doctor._same_launcher(deployed, r"C:\Users\me\.local\bin\promptmend.exe")
    assert doctor._same_launcher(deployed, r"c:\users\me\.local\bin\PROMPTMEND.EXE")
    assert not doctor._same_launcher(deployed, r"C:\Users\me\other\promptmend.exe")
    assert not doctor._same_launcher(deployed, None)


def test_same_launcher_keeps_case_on_posix() -> None:
    assert doctor._same_launcher(LAUNCHER, LAUNCHER)
    assert doctor._same_launcher("/Users/me/.local/bin/../bin/promptmend", LAUNCHER)
    if os.name != "nt":
        assert not doctor._same_launcher(LAUNCHER.upper(), LAUNCHER)


def test_launcher_check_skips_entries_whose_file_is_gone(tmp_path: Path, espanso: Path) -> None:
    """A deleted folder (or another Espanso config folder) leaves manifest entries behind:
    their launcher calls nothing, so a gone one is no FAIL; a live file's gone launcher is."""
    exe = tmp_path / f"promptmend{EXE}"
    exe.write_text("", "utf-8")
    old = tmp_path / "old-espanso"
    (old / "match").mkdir(parents=True)
    deploy.apply(
        deploy.plan(old, str(tmp_path / "gone" / f"promptmend{EXE}"), deploy.Manifest.load())
    )
    deploy.apply(deploy.plan(espanso, str(exe), deploy.Manifest.load()))
    for path in (old / "match").iterdir():
        path.unlink()
    (old / "match").rmdir()
    check = doctor._launcher_check(str(exe), deploy.Manifest.load())
    assert check.status == "ok"
    assert check.data["missing"] == []
    assert check.data["deployed"] == [str(exe)]
    assert check.data["orphans"] == sorted(str(old / "match" / n) for n in assets.match_names())
    assert "no longer exist" in check.message
    exe.unlink()  # a live file's launcher gone still fails
    check = doctor._launcher_check(str(exe), deploy.Manifest.load())
    assert (check.status, check.data["missing"]) == ("fail", [str(exe)])
    for path in (espanso / "match").iterdir():
        path.unlink()
    assert doctor._launcher_check(None, deploy.Manifest.load()).status == "info"


def test_launcher_check_does_not_judge_an_offline_drive(
    tmp_path: Path, espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Files on a drive that is not connected may never come back: their launcher is no FAIL,
    and they are no orphans, since a deploy keeps them on record."""
    exe = tmp_path / f"promptmend{EXE}"
    exe.write_text("", "utf-8")
    offline = tmp_path / "offline"
    (offline / "match").mkdir(parents=True)
    launcher = deploy.launcher_text(exe)
    gone = deploy.launcher_text(tmp_path / "gone" / f"promptmend{EXE}")  # sorts before exe
    deploy.apply(deploy.plan(offline, gone, deploy.Manifest.load()))
    deploy.apply(deploy.plan(espanso, launcher, deploy.Manifest.load()))
    shutil.rmtree(offline)
    monkeypatch.setattr(config_files, "lexists", lambda p: Path(p).is_relative_to(espanso))
    check = doctor._launcher_check(str(exe), deploy.Manifest.load())
    assert (check.status, check.data["deployed"]) == ("ok", [launcher])
    assert (check.data["missing"], check.data["orphans"]) == ([], [])
    # Nor are the live files compared with it when no launcher is found.
    report = doctor.run(espanso_dir=espanso, runner=_runner())
    files = _status("match_files", report).data["files"]
    assert {f["state"] for f in files} == {deploy.IN_SYNC}


def test_run_compares_with_the_deployed_launcher(espanso: Path, no_clipboard: None) -> None:
    """With no launcher found or given, the files are compared with what was deployed."""
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    report = doctor.run(espanso_dir=espanso, runner=_runner())
    files = _status("match_files", report).data["files"]
    assert {f["state"] for f in files} == {deploy.IN_SYNC}
    assert _status("launcher", report).data["missing"] == [LAUNCHER]


def test_run_compares_with_a_live_entry_not_an_orphan(
    tmp_path: Path, espanso: Path, no_clipboard: None
) -> None:
    """With no launcher found, a gone file's launcher (here sorting first) is not the one the
    live files are compared with."""
    old = tmp_path / "old-espanso"
    (old / "match").mkdir(parents=True)
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    deploy.apply(deploy.plan(old, "/A/gone/promptmend", deploy.Manifest.load()))
    for path in (old / "match").iterdir():
        path.unlink()
    report = doctor.run(espanso_dir=espanso, runner=_runner())
    files = _status("match_files", report).data["files"]
    assert {f["state"] for f in files} == {deploy.IN_SYNC}


def test_run_with_a_damaged_manifest(espanso: Path, no_clipboard: None) -> None:
    path = paths.user_data_dir() / deploy.MANIFEST_NAME
    path.parent.mkdir(parents=True)
    path.write_text("{not json", "utf-8")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    assert _status("launcher", report).status == "warn"
    assert "manifest" in _status("match_files", report).message


def test_run_survives_a_failing_espanso_probe(espanso: Path, no_clipboard: None) -> None:
    def runner(argv: Sequence[str]) -> None:
        if argv[0] == "espanso":
            raise RuntimeError("probe broke")

    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=runner)
    assert _status("espanso", report).status == "fail"
    assert [c.id for c in report.checks] == list(doctor.CHECK_IDS)


def test_every_data_key_is_in_the_json_schema(espanso: Path, no_clipboard: None) -> None:
    """to_json() keeps only DATA_KEYS, so a key a check sets but the schema lacks is
    silently dropped (as launcher's orphans was)."""
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    for check in report.checks:
        assert set(check.data) <= set(doctor.DATA_KEYS[check.id]), check.id


# --- the verdict (#402) -------------------------------------------------------------------


def _verdict(*checks: tuple[str, str, str], **data: dict[str, Any]) -> doctor.Verdict:
    """The verdict of a report of ``checks`` (id, status, message), each check's data from
    ``data`` by id: saved settings and deployed match files unless given."""
    data = {"config": {"mode": "saved"}, "pro_provider": {"deployed": True}, **data}
    ids = [c[0] for c in checks]
    rows = [doctor.Check(i, s, m, data.get(i, {})) for i, s, m in checks]
    rows += [doctor.Check(i, doctor.OK, "fine", d) for i, d in data.items() if i not in ids]
    return doctor.verdict(doctor.Report(tuple(rows)))


def test_a_never_set_up_machine_is_told_to_run_setup(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The issue's "done when": no config.toml, nothing deployed, so the report ends with one
    line that names `promptmend setup`."""
    monkeypatch.delenv("PROMPTMEND_ENV")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    assert report.status == doctor.FAIL  # the match files are missing
    found = doctor.verdict(report)
    assert (found.setup, found.first) == (True, None)
    assert found.problems == sum(c.status == doctor.FAIL for c in report.checks) > 0
    assert found.warnings == sum(c.status == doctor.WARN for c in report.checks)
    assert found.line.endswith(": nothing is set up yet. Next: `promptmend setup`")
    assert found.line.startswith(f"{found.problems} problem")
    assert "\n" not in found.line
    assert report.to_json()["verdict"] == found.to_json()


KEY = "sk-or-v1-" + "ab12" * 16


def _stale_deploy(espanso: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The match files deployed, then made stale: this release would write another
    prompts-template.yml than the one deployed."""
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    real = assets.read_match

    def newer(name: str) -> str:
        return real(name) + ("# newer\n" if name == "prompts-template.yml" else "")

    monkeypatch.setattr(assets, "read_match", newer)


@pytest.mark.parametrize("key_in", ["secrets file", "environment"])
def test_a_set_up_machine_without_config_toml_is_told_the_fix(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch, key_in: str
) -> None:
    """Setup with the default answers writes no config.toml (the key goes to the secrets
    file), and an environment-only user has none either: with the match files deployed, a
    stale one is fixed by its own row's hint, never by `promptmend setup`."""
    from promptmend import settings_service

    monkeypatch.delenv("PROMPTMEND_ENV")
    if key_in == "environment":
        monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    else:
        settings_service.store_key("OPENROUTER_API_KEY", KEY)
    _stale_deploy(espanso, monkeypatch)
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    assert _status("config", report).data["mode"] == "defaults"
    assert _status("keys", report).status == doctor.OK
    found = doctor.verdict(report)
    assert (found.setup, found.first) == (False, "match_files")
    hint = "Fix first: match_files: prompts-template.yml: stale; run `promptmend espanso deploy`"
    assert hint in found.line
    assert "promptmend setup" not in found.line
    assert KEY not in found.line


def _deployed(espanso: Path) -> str:
    """A launcher file that exists, with the match files deployed for it, in sync. Planned
    with deploy.launcher_text(), as `espanso deploy` and setup do: on Windows it writes the
    path with `/`, which doctor's own comparison renders too."""
    launcher = espanso.parent / "bin" / f"promptmend{EXE}"
    launcher.parent.mkdir()
    launcher.write_text("", "utf-8")
    deploy.apply(deploy.plan(espanso, deploy.launcher_text(launcher), deploy.Manifest.load()))
    report = doctor.run(espanso_dir=espanso, launcher=str(launcher), runner=_runner())
    assert _status("match_files", report).status == doctor.OK
    assert _status("launcher", report).status == doctor.OK
    return str(launcher)


def _fail_profiles(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    def broken(settings: Settings) -> doctor.Check:
        raise RuntimeError(text)

    monkeypatch.setattr(doctor, "_profiles_check", broken)


def test_a_failure_setup_cannot_fix_comes_before_setup(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never set up, and a check outside setup's reach failed: that one first, setup on the
    next run, even though match_files (which setup fixes) fails earlier in the report."""
    monkeypatch.delenv("PROMPTMEND_ENV")
    _fail_profiles(monkeypatch, "no such profile")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    assert _status("match_files", report).status == doctor.FAIL
    found = doctor.verdict(report)
    assert (found.setup, found.first, found.problems) == (False, "profiles", 2)
    assert found.line.startswith("2 problems, ")
    assert found.line.endswith(". Fix first: profiles: check failed: RuntimeError: no such profile")


def test_a_history_failure_also_comes_before_setup(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(settings: Settings) -> None:
        raise OSError("disk")

    monkeypatch.delenv("PROMPTMEND_ENV")
    monkeypatch.setattr(doctor, "_history_checks", broken)
    found = doctor.verdict(doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner()))
    assert (found.setup, found.first) == (False, "history")
    assert found.line.endswith("Fix first: history: check failed: OSError")


def test_warnings_outside_setup_never_hold_it_back(
    tmp_path: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No Espanso folder at all (the CI runner of install.ps1): every wrong check only warns,
    and setup is next."""
    monkeypatch.delenv("PROMPTMEND_ENV")
    report = doctor.run(espanso_dir=tmp_path / "none", launcher=LAUNCHER, runner=_runner())
    assert report.status == doctor.WARN
    found = doctor.verdict(report)
    assert found.setup
    assert (
        found.line == f"{found.warnings} warnings: nothing is set up yet. Next: `promptmend setup`"
    )


def test_no_match_files_with_a_config_toml_says_so(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PROMPTMEND_ENV")
    paths.settings_file().parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file().write_text("config_version = 1\n", "utf-8")
    found = doctor.verdict(doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner()))
    assert found.setup
    assert found.line.endswith(": no match files are deployed yet. Next: `promptmend setup`")


def test_no_espanso_folder_after_setup_is_not_sent_to_setup(
    tmp_path: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wizard ran with the default answers (the key in the secrets file, no config.toml),
    but Espanso is not there: setup cannot deploy, so the line points at the first warning
    (espanso on a real install, where the install check is fine; install here)."""
    from promptmend import settings_service

    monkeypatch.delenv("PROMPTMEND_ENV")
    settings_service.store_key("OPENROUTER_API_KEY", KEY)
    report = doctor.run(espanso_dir=tmp_path / "none", launcher=LAUNCHER, runner=_runner())
    assert _status("keys", report).status == doctor.OK
    assert _status("match_files", report).status == doctor.WARN
    found = doctor.verdict(report)
    warns = [c for c in report.checks if c.status == doctor.WARN]
    assert "espanso" in [c.id for c in warns]
    assert (found.setup, found.first) == (False, warns[0].id)
    assert found.line.startswith(f"{len(warns)} warnings. Check first: ")
    assert "promptmend setup" not in found.line


def test_a_detached_machine_with_a_key_has_no_match_files(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wizard defaults, then `espanso detach`: the key is still saved, so something is set up."""
    from promptmend import settings_service

    monkeypatch.delenv("PROMPTMEND_ENV")
    settings_service.store_key("OPENROUTER_API_KEY", KEY)
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    assert _status("config", report).data["mode"] == "defaults"
    found = doctor.verdict(report)
    assert found.setup
    assert found.line.endswith(": no match files are deployed yet. Next: `promptmend setup`")


def test_without_pro_provider_data_setup_is_never_named(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether match files are deployed comes from pro_provider: crashed or absent, it is
    unknown, so the line names the first failure, never setup."""

    def broken(*args: object) -> doctor.Check:
        raise RuntimeError("broke")

    monkeypatch.delenv("PROMPTMEND_ENV")
    fresh = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    absent = doctor.Report(tuple(c for c in fresh.checks if c.id != "pro_provider"))
    found = doctor.verdict(absent)
    assert (found.setup, found.first) == (False, "match_files")
    assert ". Fix first: match_files: " in found.line
    monkeypatch.setattr(doctor, "_pro_provider_check", broken)
    crashed = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    found = doctor.verdict(crashed)
    assert (found.setup, found.first) == (False, "pro_provider")
    assert found.line.endswith("Fix first: pro_provider: check failed: RuntimeError: broke")


def test_the_verdict_is_one_line(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_safely() puts an exception's text in the message, newlines and all."""
    _fail_profiles(monkeypatch, "first line\n\tsecond   line\r\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    launcher = _deployed(espanso)
    found = doctor.verdict(doctor.run(espanso_dir=espanso, launcher=launcher, runner=_runner()))
    assert found.first == "profiles"
    end = "Fix first: profiles: check failed: RuntimeError: first line second line"
    assert found.line.endswith(end)
    assert len(found.line.splitlines()) == 1


def test_warnings_only_point_at_the_first(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deployed and in sync, the key set, the launcher there: what is left only warns
    (Espanso not found here)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    launcher = _deployed(espanso)
    report = doctor.run(espanso_dir=espanso, launcher=launcher, runner=_runner())
    assert report.status == doctor.WARN
    found = doctor.verdict(report)
    warns = [c for c in report.checks if c.status == doctor.WARN]
    assert (found.problems, found.warnings, found.first) == (0, len(warns), warns[0].id)
    plural = "" if len(warns) == 1 else "s"
    assert found.line == (
        f"{len(warns)} warning{plural}. Check first: {warns[0].id}: {warns[0].message}"
    )
    assert not found.setup


# One builder counts the problems and warnings, in one wording, for every verdict line and
# the interface's header (#456): no "No problems, " before warnings alone on one line only.
def test_the_counts_have_one_wording() -> None:
    def report(*statuses: str) -> doctor.Report:
        return doctor.Report(tuple(doctor.Check(f"c{i}", s, "m") for i, s in enumerate(statuses)))

    assert doctor.counts(report(doctor.OK, doctor.INFO)) == ""
    assert doctor.counts(report(doctor.WARN)) == "1 warning"
    assert doctor.counts(report(doctor.FAIL, doctor.FAIL)) == "2 problems"
    assert doctor.counts(report(doctor.FAIL, doctor.WARN, doctor.WARN)) == "1 problem, 2 warnings"
    warned = _verdict(("espanso", doctor.WARN, "Espanso is not running"))
    assert warned.line == "1 warning. Check first: espanso: Espanso is not running"


def test_one_failure_is_fixed_first() -> None:
    found = _verdict(
        ("espanso", doctor.WARN, "Espanso is not running"),
        ("launcher", doctor.FAIL, "the deployed matches call /x/promptmend, which is gone"),
    )
    assert found.line == (
        "1 problem, 1 warning. Fix first: launcher: the deployed matches call /x/promptmend, "
        "which is gone"
    )
    assert (found.problems, found.warnings, found.first, found.setup) == (1, 1, "launcher", False)


def test_a_failing_config_comes_first_on_a_fresh_machine(
    espanso: Path, no_clipboard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bad setting in the environment: a trigger stops on it first, so it beats setup."""
    monkeypatch.delenv("PROMPTMEND_ENV")
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "maybe")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    found = doctor.verdict(report)
    assert (found.first, found.setup) == ("config", False)
    assert "Fix first: config: improve would stop with" in found.line


def test_a_missing_env_file_fails_the_config_check(
    espanso: Path, no_clipboard: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = tmp_path / "gone.env"
    monkeypatch.setenv("PROMPTMEND_ENV", str(named))
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    check = report.check("config")
    assert check is not None
    assert check.status == doctor.FAIL
    assert "variable PROMPTMEND_ENV is missing" in check.message
    assert (check.data["mode"], check.data["valid"]) == ("legacy", False)
    assert [f["source"] for f in check.data["findings"]] == [f"file:{named}"]
    assert doctor.verdict(report).first == "config"


def test_a_clean_report_says_so() -> None:
    found = _verdict(("version", doctor.INFO, "promptmend 1.0.0"))
    assert found == doctor.Verdict(0, 0, None, False, "No problems found.")
    assert doctor.verdict(doctor.Report(())).line == "No problems found."


def test_the_verdict_json_key_keeps_schema_version_1(espanso: Path, no_clipboard: None) -> None:
    data = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner()).to_json()
    assert data["schema_version"] == doctor.SCHEMA_VERSION == 1
    assert list(data) == ["schema_version", "version", "status", "checks", "verdict"]
    assert set(data["verdict"]) == {"problems", "warnings", "first", "setup", "line"}


# --- history and SQLite -------------------------------------------------------------------


def _health(**changes: Any) -> Health:
    values: dict[str, Any] = {
        "path": "/x/history.sqlite3",
        "exists": True,
        "schema_version": 1,
        "operations": 3,
        "attempts": 3,
        "lost_writes": 0,
        "last_lost_utc": None,
        "tracking_incomplete": False,
        "writable": True,
        "sqlite_version": "3.51.3",
        **changes,
    }
    return Health(**values)


@pytest.mark.parametrize(
    ("history_on", "health", "status", "words"),
    [
        (True, {}, "ok", "3 call(s)"),
        (True, {"exists": False, "operations": None}, "ok", "no calls yet (/x/history.sqlite3"),
        (False, {}, "info", "off"),
        (True, {"lost_writes": 2, "tracking_incomplete": True}, "warn", "2 write(s) lost"),
        (True, {"writable": False, "tracking_incomplete": True}, "warn", "not writable"),
        (True, {"error": "corrupt"}, "warn", "corrupt"),
        (True, {"lost_writes": 1, "tracking_incomplete": True}, "warn", "every recorded run"),
        (True, {"lost_writes": 1}, "info", "1 write(s) lost"),
        (True, {"spooled": 2}, "warn", "2 record(s) waiting in history.spool"),
        (True, {"error": "locked", "spooled": 1}, "warn", "locked; 1 record(s) waiting"),
        (True, {"tracking_incomplete": True}, "warn", "cannot be read"),
    ],
)
def test_history_check(
    monkeypatch: pytest.MonkeyPatch,
    history_on: bool,
    health: dict[str, Any],
    status: str,
    words: str,
) -> None:
    from promptmend import history

    monkeypatch.setattr(history.HistoryStore, "health", lambda self: _health(**health))
    check, sqlite = doctor._history_checks(Settings(history=history_on))
    assert check.status == status
    assert words in check.message
    assert sqlite.status == "ok"


@pytest.mark.parametrize(
    ("version", "journal", "status", "bug", "words"),
    [
        ("3.45.1", "wal", "warn", True, "still in WAL"),
        ("3.45.1", "delete", "ok", True, "rollback journal"),
        ("3.45.1", None, "ok", True, "rollback journal"),
        ("3.51.3", "wal", "ok", False, "SQLite 3.51.3"),
        ("unknown", None, "info", False, "version unknown"),
    ],
)
def test_sqlite_check(
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    journal: str | None,
    status: str,
    bug: bool,
    words: str,
) -> None:
    from promptmend import history

    monkeypatch.setattr(
        history.HistoryStore,
        "health",
        lambda self: _health(sqlite_version=version, journal_mode=journal),
    )
    sqlite = doctor._history_checks(resolved_settings())[1]
    assert (sqlite.status, sqlite.data["wal_reset_bug"]) == (status, bug)
    assert sqlite.data["journal_mode"] == journal
    assert words in sqlite.message


# --- clipboard and profiles ---------------------------------------------------------------


def test_clipboard_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyperclip

    from promptmend import clipboard_guard

    def broken() -> None:
        raise pyperclip.PyperclipException("no copy/paste mechanism")

    monkeypatch.setattr(clipboard_guard, "is_concealed", lambda: None)
    monkeypatch.setattr(pyperclip, "paste", broken)
    check = doctor._clipboard_check(True)
    assert (check.status, check.data["error"]) == ("warn", "PyperclipException")


# --- persona (#29 B) -----------------------------------------------------------------------


def test_persona_check_without_a_persona() -> None:
    check = doctor._persona_check(resolved_settings())
    assert (check.status, check.message) == ("ok", "PROMPT_PERSONA is not set")
    assert check.data == {"set": False, "local_only": False, "findings": []}


def test_persona_check_clean_persona() -> None:
    check = doctor._persona_check(Settings(persona="I am a data engineer at Example Corp."))
    assert (check.status, check.data["findings"]) == ("ok", [])
    # bare_token is the gate's rule for a one-word draft, not for a persona.
    assert doctor._persona_check(Settings(persona="DataOps2Lead")).status == "ok"


def test_persona_check_warns_with_labels_only() -> None:
    address = "jane.doe" + "@" + "example.com"
    persona = f"I am a falcon analyst, mail {address}."
    check = doctor._persona_check(Settings(persona=persona, extra_patterns="falcon"))
    assert check.status == "warn"
    assert check.message == (
        "PROMPT_PERSONA matches the data-protection patterns: email, custom_1; it is sent "
        "unscanned with every cloud call"
    )
    assert check.data == {"set": True, "local_only": False, "findings": ["email", "custom_1"]}
    shown = str(check.message) + str(check.data)
    assert "falcon" not in shown
    assert address not in shown
    local = doctor._persona_check(
        Settings(persona=persona, extra_patterns="falcon", local_only=True)
    )
    assert (local.status, local.message) == (
        "info",
        "matches email, custom_1; not sent (PROMPT_LOCAL_ONLY=true)",
    )
    # A loopback server that may relay to a cloud API (PROMPT_GATE_LOCAL) can send it on.
    relay = Settings(persona=persona, local_only=True, gate_local=True)
    assert (doctor._persona_check(relay).status, doctor._persona_check(relay).message) == (
        "warn",
        "PROMPT_PERSONA matches the data-protection patterns: email; it is sent unscanned "
        "with every call through a local relay (PROMPT_GATE_LOCAL=true)",
    )


# Flagged only when a configured profile sends it: `general` has no {{PERSONA_RULE}}.
def test_persona_check_only_when_a_profile_sends_it() -> None:
    address = "jane.doe" + "@" + "example.com"
    unused = doctor._persona_check(Settings(persona=f"Mail {address}", profile="general"))
    assert (unused.status, unused.message) == (
        "info",
        "matches email; not used by the configured profiles",
    )
    pro = Settings(persona=f"Mail {address}", profile="general", pro_profile="default")
    assert doctor._persona_check(pro).status == "warn"
    folder = paths.user_config_dir() / "profiles"
    folder.mkdir(parents=True)
    (folder / "mine.md").write_text("Rewrite it. {{PERSONA_RULE}}", "utf-8")
    (folder / "plain.md").write_text("Rewrite it.", "utf-8")
    assert doctor._persona_check(Settings(persona=address, profile="mine")).status == "warn"
    assert doctor._persona_check(Settings(persona=address, profile="plain")).status == "info"
    # A profile that cannot load sends nothing; the profiles check reports it.
    assert doctor._persona_check(Settings(persona=address, profile="nosuch")).status == "info"


def test_persona_check_when_the_persona_cannot_be_read(
    tmp_path: Path, espanso: Path, no_clipboard: None
) -> None:
    # A merged line: the value holds another setting's NAME=, so it is rejected.
    (tmp_path / ".env").write_text("PROMPT_PERSONA=I am Jane OLLAMA_MODEL=qwen3:8b\n", "utf-8")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    check = _status("persona", report)
    assert (check.status, check.message) == ("info", "PROMPT_PERSONA could not be read; see config")
    assert "Jane" not in str(report.to_json())


def test_persona_check_in_the_report(
    monkeypatch: pytest.MonkeyPatch, espanso: Path, no_clipboard: None
) -> None:
    monkeypatch.setenv("PROMPT_PERSONA", "Reach me at " + "jane" + "@" + "example.com")
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    check = _status("persona", report)
    assert check.status == "warn"
    assert report.to_json()["checks"]["persona"]["data"]["findings"] == ["email"]


def test_profiles_check(monkeypatch: pytest.MonkeyPatch) -> None:
    assert doctor._profiles_check(Settings(profile="nosuch")).status == "fail"
    folder = paths.user_config_dir() / "profiles"
    folder.mkdir(parents=True)
    (folder / "general.md").write_text("x", "utf-8")
    check = doctor._profiles_check(resolved_settings())
    hint = (
        "Your general.md replaces the built-in only once PROMPT_PROFILE_OVERRIDES lists it: "
        "`promptmend config set PROMPT_PROFILE_OVERRIDES general`."
    )
    assert (check.status, check.message) == ("warn", f"general: shadowed; {hint}")
    assert {"name": "general", "status": "shadowed"} in check.data["user"]


# PROMPT_LOCAL_PROFILE (#404) is checked as PROMPT_PROFILE is, and doctor --json carries it as
# the profiles check's new key local_profile (schema_version stays 1).
def test_profiles_check_reads_the_local_profile() -> None:
    check = doctor._profiles_check(Settings())
    assert (check.status, check.data["local_profile"]) == ("ok", "general")
    assert doctor.DATA_KEYS["profiles"] == ("profile", "pro_profile", "user", "local_profile")
    bad = doctor._profiles_check(Settings(local_profile="nosuch"))
    assert bad.status == "fail"
    assert bad.message.startswith("Unknown profile: 'nosuch'")
    assert bad.data["local_profile"] == "nosuch"
    assert doctor._profiles_check(Settings(local_profile="")).status == "ok"


# The persona check reads PROMPT_LOCAL_PROFILE too: a local profile that sends the persona
# flags it (an Ollama cloud model or a remote server passes it on).
def test_persona_check_reads_the_local_profile() -> None:
    address = "jane.doe" + "@" + "example.com"
    plain = Settings(persona=f"Mail {address}", profile="general", local_profile="general")
    assert doctor._persona_check(plain).status == "info"
    local = Settings(persona=f"Mail {address}", profile="general", local_profile="default")
    assert doctor._persona_check(local).status == "warn"


def test_a_check_that_raises_is_reported(
    no_clipboard: None, espanso: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(doctor, "_cli_check", boom)
    report = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    check = _status("cli", report)
    assert (check.status, check.message) == ("fail", "check failed: RuntimeError: boom")
    assert report.status == "fail"


def test_overrides_hint_keeps_the_names_already_listed() -> None:
    from promptmend.prompt_builder import overrides_hint

    assert overrides_hint(["mine", "default-pro"]) is None  # not a built-in
    assert overrides_hint(["general"], ("general",)) is None
    hint = overrides_hint(["mine", "general"], ("default",))
    assert hint is not None
    assert hint.startswith("Your general.md replaces")
    assert hint.endswith("`promptmend config set PROMPT_PROFILE_OVERRIDES default,general`.")


# --- --timing (#305) -------------------------------------------------------------------------


def test_run_measures_each_check_only_into_the_given_dict(
    espanso: Path, no_clipboard: None
) -> None:
    durations: dict[str, float] = {}
    report = doctor.run(
        espanso_dir=espanso, launcher=LAUNCHER, runner=_runner(), durations=durations
    )
    # sqlite comes from the same read as history, so it has no entry of its own.
    assert set(durations) == set(doctor.CHECK_IDS) - {"sqlite"}
    assert all(seconds >= 0 for seconds in durations.values())
    plain = doctor.run(espanso_dir=espanso, launcher=LAUNCHER, runner=_runner())
    keys = {"schema_version", "version", "status", "checks", "verdict"}
    assert set(report.to_json()) == set(plain.to_json()) == keys


class FakeTimer:
    """Stands in for smoke.time_runs: records each argv and env, answers 0.1 s a run, and
    fails the argv that contains ``fail``."""

    def __init__(self, fail: str | None = None, fail_argv: list[str] | None = None) -> None:
        self.fail = fail
        self.fail_argv = fail_argv
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def __call__(
        self, argv: Sequence[str], env: dict[str, str], runs: int, expect: Any
    ) -> tuple[list[float], str | None]:
        self.calls.append(list(argv))
        self.envs.append(dict(env))
        if (self.fail and self.fail in argv) or list(argv) == self.fail_argv:
            return [0.2], "exit code 3"
        return [0.2] + [0.1] * runs, None


def _report(current: str | None, **data: Any) -> doctor.Report:
    return doctor.Report((doctor.Check("launcher", doctor.OK, "", {"current": current, **data}),))


def test_timing_runs_each_command_through_the_launcher_and_the_interpreter(
    tmp_path: Path,
) -> None:
    launcher = tmp_path / "promptmend"
    launcher.write_text("#!/bin/sh\n", "utf-8")
    timer = FakeTimer()
    timed = timing.timing(_report(str(launcher)), {"version": 0.01, "cli": 0.002}, 3, timer=timer)
    data = timed.to_json()
    assert data["launcher"] == str(launcher)
    assert data["launcher_note"] is None
    assert data["warm_runs"] == 3
    interpreter = [sys.executable, "-P", "-m", "promptmend.entry"]
    assert data["interpreter"] == interpreter
    assert [(r["command"], r["via"]) for r in data["runs"]] == [
        ("--version", "launcher"),
        ("--version", "interpreter"),
        ("persona", "launcher"),
        ("persona", "interpreter"),
        ("improve (-i-)", "launcher"),
        ("improve (-i-)", "interpreter"),
        ("import promptmend.tui.app", "interpreter"),
    ]
    first = data["runs"][0]
    assert first == {
        "command": "--version",
        "via": "launcher",
        "status": "ok",
        "cold_ms": 200.0,
        "warm_median_ms": 100.0,
        "warm_runs": 3,
        "message": None,
    }
    assert data["checks_ms"] == {"version": 10.0, "cli": 2.0}
    assert timer.calls[0] == [str(launcher), "--version"]
    assert timer.calls[1] == [*interpreter, "--version"]
    assert timer.calls[4][:4] == [str(launcher), "improve", "--trigger-id", "i"]
    assert timer.calls[-1] == [sys.executable, "-P", "-c", "import promptmend.tui.app"]
    # Every child gets the stub, the placeholder key, no history, no persona, paste output.
    from promptmend import smoke

    env = timer.envs[0]
    assert env["OPENROUTER_API_KEY"] == smoke.PLACEHOLDER_KEY
    assert env["OPENROUTER_BASE_URL"].startswith("http://127.0.0.1:")
    assert (env["PROMPT_HISTORY"], env["PROMPT_PERSONA"], env["PROMPT_OUTPUT"]) == (
        "false",
        "",
        "paste",
    )


@pytest.mark.parametrize("current", [None, "/nowhere/promptmend"])
def test_timing_without_a_launcher_times_the_interpreter_only(current: str | None) -> None:
    timer = FakeTimer()
    timed = timing.timing(_report(current), {}, 1, timer=timer)
    assert timed.launcher is None
    assert timed.launcher_note
    assert "interpreter only" in timed.launcher_note
    assert {r.via for r in timed.runs} == {"interpreter"}
    assert len(timer.calls) == 4


def test_timing_a_frozen_exe_that_is_its_own_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = tmp_path / "promptmend.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    timer = FakeTimer()
    timed = timing.timing(_report(str(exe)), {}, 1, timer=timer)
    assert timed.launcher is None
    assert timed.launcher_note == f"the launcher is this executable ({exe}); timed once"
    assert timer.calls[0] == [str(exe), "--version"]
    interface = timed.runs[-1]
    assert (interface.status, interface.cold, interface.warm) == ("skipped", None, None)
    assert len(timer.calls) == 3  # no interpreter to import the interface with


def test_a_failing_run_is_reported_not_raised() -> None:
    timed = timing.timing(_report(None), {}, 2, timer=FakeTimer(fail="persona"))
    persona = next(r for r in timed.runs if r.command == "persona")
    assert persona.to_json() == {
        "command": "persona",
        "via": "interpreter",
        "status": "failed",
        "cold_ms": 200.0,
        "warm_median_ms": None,
        "warm_runs": 0,
        "message": "exit code 3",
    }
    assert {r.status for r in timed.runs if r.command != "persona"} == {"ok"}


def test_unreadable_trigger_args_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import smoke

    def missing() -> list[str]:
        raise LookupError("no script var runs the CLI for -i-")

    monkeypatch.setattr(smoke, "trigger_args", missing)
    timer = FakeTimer()
    timed = timing.timing(_report(None), {}, 1, timer=timer)
    improve = next(r for r in timed.runs if r.command.startswith("improve"))
    assert improve.status == "failed"
    assert improve.message
    assert "cannot be read" in improve.message
    assert not any("improve" in call for call in timer.calls)


def test_timing_against_the_real_cli() -> None:
    """The expected outputs hold for the real children (the interpreter, one warm run)."""
    timed = timing.timing(_report(None), {}, 1)
    assert [(r.command, r.status, r.message) for r in timed.runs] == [
        ("--version", "ok", None),
        ("persona", "ok", None),
        ("improve (-i-)", "ok", None),
        ("import promptmend.tui.app", "ok", None),
    ]
    assert all(r.cold and r.warm for r in timed.runs)


# One default for the warm runs, timing.WARM_RUNS: the 5 docs/commands.md and CONTRIBUTING.md
# name. The command's own default is pinned by
# tests/test_commands.py::test_doctor_timing_json_is_additive.
def test_timing_defaults_to_five_warm_runs() -> None:
    assert timing.timing(_report(None), {}, timer=FakeTimer()).warm_runs == 5


def test_timing_without_a_launcher_check_times_the_interpreter_only() -> None:
    timed = timing.timing(doctor.Report(()), {}, 1, timer=FakeTimer())
    assert timed.launcher is None
    assert timed.launcher_note == "no launcher found; timed through the interpreter only"


def test_a_relative_launcher_is_timed_by_its_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "promptmend").write_text("#!/bin/sh\n", "utf-8")
    monkeypatch.chdir(tmp_path)
    timer = FakeTimer()
    timed = timing.timing(_report("promptmend"), {}, 1, timer=timer)
    assert timed.launcher == str(tmp_path / "promptmend")
    assert timer.calls[0] == [str(tmp_path / "promptmend"), "--version"]


def _frozen_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    exe = tmp_path / "Programs" / "promptmend.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    return exe


def test_a_frozen_exe_with_another_launcher_times_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = _frozen_exe(tmp_path, monkeypatch)
    alias = tmp_path / "Links" / "promptmend.exe"
    alias.parent.mkdir()
    alias.write_bytes(b"MZ")  # another file, as WinGet's alias can be
    timer = FakeTimer()
    timed = timing.timing(_report(str(alias)), {}, 1, timer=timer)
    assert timed.launcher == str(alias)
    assert timer.calls[:2] == [[str(alias), "--version"], [str(exe), "--version"]]
    assert [r.via for r in timed.runs[:6]] == ["launcher", "interpreter"] * 3


def test_a_launcher_samefile_cannot_compare_is_timed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = _frozen_exe(tmp_path, monkeypatch)

    def unreadable(a: object, b: object) -> bool:
        raise OSError("cannot stat")

    monkeypatch.setattr(os.path, "samefile", unreadable)
    timed = timing.timing(_report(str(exe)), {}, 1, timer=FakeTimer())
    assert timed.launcher == str(exe)
    assert timed.launcher_note is None


def test_a_launcher_whose_version_fails_runs_nothing_else(tmp_path: Path) -> None:
    launcher = tmp_path / "promptmend"
    launcher.write_text("#!/bin/sh\n", "utf-8")
    timer = FakeTimer(fail_argv=[str(launcher), "--version"])
    timed = timing.timing(_report(str(launcher)), {}, 1, timer=timer)
    rows = {(r.command, r.via): r for r in timed.runs}
    assert rows[("--version", "launcher")].status == "failed"
    for command in ("persona", "improve (-i-)"):
        skipped = rows[(command, "launcher")]
        assert (skipped.status, skipped.message) == (
            "skipped",
            "not run: --version through the launcher failed",
        )
        assert rows[(command, "interpreter")].status == "ok"
    assert [c for c in timer.calls if c[0] == str(launcher)] == [[str(launcher), "--version"]]


def test_timing_names_a_drift_from_the_deployed_launcher(tmp_path: Path) -> None:
    timed = timing.timing(
        _report(None, drift=True, deployed=["/old/promptmend"]), {}, 1, timer=FakeTimer()
    )
    assert timed.drift_note == (
        "Espanso's deployed matches call /old/promptmend, not the interpreter, which was timed"
    )
    assert timed.to_json()["drift_note"] == timed.drift_note
    assert timing.timing(_report(None), {}, 1, timer=FakeTimer()).drift_note is None


def test_the_real_environment_never_reaches_a_child(monkeypatch: pytest.MonkeyPatch) -> None:
    real = "sk-or-v1-" + "cd34" * 16  # built at runtime: no key-shaped literal (gitleaks)
    monkeypatch.setenv("OPENROUTER_API_KEY", real)
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("PROMPT_PERSONA", "I am the sentinel persona of Example Corp.")
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", "draft")
    monkeypatch.setenv("PROMPT_OUTPUT", "clipboard")
    timer = FakeTimer()
    timing.timing(_report(None), {}, 1, timer=timer)
    from promptmend import smoke

    for env in timer.envs:
        assert real not in env.values()
        assert env["OPENROUTER_API_KEY"] == smoke.PLACEHOLDER_KEY
        assert env["OPENROUTER_BASE_URL"].startswith("http://127.0.0.1:")
        assert env["PROMPT_PERSONA"] == ""
        assert env["PROMPT_LOCAL_ONLY"] == "false"
        assert env["PROMPT_EXTRA_PATTERNS"] == ""
        assert env["PROMPT_OUTPUT"] == "paste"


@pytest.mark.parametrize(
    ("name", "value", "match"),
    [
        ("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1", "not the loopback stub"),
        ("OPENROUTER_API_KEY", "a-real-key", "not the placeholder key"),
    ],
)
def test_timing_env_refuses_anything_but_the_stub(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, match: str
) -> None:
    from promptmend import smoke

    stub_env = smoke.stub_env
    monkeypatch.setattr(
        smoke, "stub_env", lambda port, environ: {**stub_env(port, environ), name: value}
    )
    with pytest.raises(RuntimeError, match=match):
        timing.timing_env(8080, {})
    # The unpatched stub env passes.
    monkeypatch.setattr(smoke, "stub_env", stub_env)
    assert timing.timing_env(8080, {})["OPENROUTER_BASE_URL"].startswith("http://127.0.0.1:8080")


# #368: Settings refuses a malformed base URL, but one that got past it (dataclasses.replace)
# is named and not asked, never a traceback, and never quoted.
@pytest.mark.parametrize("plat", ["darwin", "win32"])
def test_local_servers_on_a_malformed_url(monkeypatch: pytest.MonkeyPatch, plat: str) -> None:
    from dataclasses import replace

    from promptmend import local_probe

    asked: list[str] = []
    monkeypatch.setattr(local_probe, "_get", asked.append)
    layers = ConfigLayers.resolve(strict=False)
    settings = replace(
        layers.settings(),
        ollama_base_url="http://user:hunter2@[::1",
        lmstudio_base_url="http://localhost:99999/v1",
    )
    check = doctor.local_servers_check(layers, settings, assets.triggers(), True, plat)
    assert check.status == doctor.INFO
    assert check.message == (
        "-il- needs Ollama, but OLLAMA_BASE_URL is not a valid URL, so it is not used and "
        "not probed; -ilm- needs LM Studio, but LMSTUDIO_BASE_URL is not a valid URL, so it is "
        "not used and not probed"
    )
    assert check.data["servers"]["ollama"] == {
        "answers": None,
        "triggers": ["-il-"],
        "missing_model": None,
    }
    assert check.data["slow_localhost"] == []
    assert asked == []


# Repair mode puts the default in place of a refused URL; doctor does not probe that
# default, which the triggers never reach (strict mode stops them).
def test_local_servers_on_a_refused_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import local_probe

    asked: list[str] = []
    monkeypatch.setattr(local_probe, "_get", asked.append)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://user:hunter2@[::1")
    layers = ConfigLayers.resolve(strict=False)
    settings = layers.settings()
    assert settings.ollama_base_url == "http://127.0.0.1:11434"
    only = [t for t in assets.triggers() if t.trigger == "-il-"]
    check = doctor.local_servers_check(layers, settings, only, True, "win32")
    assert check.message == (
        "-il- needs Ollama, but OLLAMA_BASE_URL is not a valid URL, so it is not used and "
        "not probed"
    )
    assert "hunter2" not in check.message
    assert check.data["servers"]["ollama"]["answers"] is None
    assert asked == []


def test_on_localhost_on_a_malformed_url() -> None:
    assert doctor._on_localhost("http://[::1") is False


# --- tls (#314) ---------------------------------------------------------------------------


def test_tls_reports_the_os_trust_store() -> None:
    check = doctor._tls_check()
    assert (check.status, dict(check.data)) == (
        "ok",
        {"verified_against": "os_trust_store", "ca_variable": None},
    )
    assert "operating system's trust store" in check.message


# The bundle's path is not shown: only the variable that names it.
@pytest.mark.parametrize("name", ["SSL_CERT_FILE", "SSL_CERT_DIR"])
def test_tls_reports_a_ca_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    bundle = tmp_path / "secret-place" / "ca.pem"
    if name == "SSL_CERT_FILE":
        bundle.parent.mkdir()
        bundle.write_text("", "utf-8")
    else:
        bundle.mkdir(parents=True)
    monkeypatch.setenv(name, str(bundle))
    check = doctor._tls_check()
    assert (check.status, dict(check.data)) == (
        "ok",
        {"verified_against": "ca_bundle", "ca_variable": name},
    )
    assert name in check.message
    assert "secret-place" not in check.message


# A bundle that is not there fails every https call (a missing file at once, a missing folder
# at the handshake): a warning, still without the path. A folder where a file is wanted counts
# as missing, and the other way round.
@pytest.mark.parametrize("name", ["SSL_CERT_FILE", "SSL_CERT_DIR"])
@pytest.mark.parametrize("kind", ["missing", "wrong-kind"])
def test_tls_warns_about_a_missing_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, kind: str
) -> None:
    path = tmp_path / "secret-place"
    if kind == "wrong-kind" and name == "SSL_CERT_FILE":
        path.mkdir()
    elif kind == "wrong-kind":
        path.write_text("", "utf-8")
    monkeypatch.setenv(name, str(path))
    check = doctor._tls_check()
    assert (check.status, dict(check.data)) == (
        "warn",
        {"verified_against": "ca_bundle", "ca_variable": name},
    )
    assert name in check.message
    if kind == "missing":
        assert "does not exist" in check.message
    else:
        wanted = "not a file" if name == "SSL_CERT_FILE" else "not a folder"
        assert wanted in check.message
        assert "does not exist" not in check.message
    assert "secret-place" not in check.message


def test_tls_reports_the_certifi_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "truststore", None)
    check = doctor._tls_check()
    assert (check.status, check.data["verified_against"]) == ("info", "certifi")
    assert "certifi" in check.message
    data = doctor.Report((check,)).to_json()["checks"]["tls"]["data"]
    assert data == {"verified_against": "certifi", "ca_variable": None}
