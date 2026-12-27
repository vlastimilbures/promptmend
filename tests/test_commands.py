"""The management commands (#92): setup, config, secrets, profiles, stats, history, doctor and
--version. They run offline: Espanso, uv and brew through a fake runner, the clipboard mocked,
and setup's smoke test against its own stub on 127.0.0.1."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import typer
from conftest import LAUNCHER, FakeRunner, _plain, odd_rows

# typer vendors click (no click package): get_command() returns its classes.
from typer._click.core import Command, Context, Parameter
from typer.testing import CliRunner, Result

from promptmend import (
    __version__,
    assets,
    config,
    config_store,
    deploy,
    doctor,
    history,
    local_probe,
    paths,
    settings_service,
    setup_guide,
    smoke,
)
from promptmend.cli import app
from promptmend.commands import common
from promptmend.config import Settings, secret_names
from promptmend.history import HistoryStore

if TYPE_CHECKING:
    from conftest import SeedHistory

runner = CliRunner()
# Built at runtime, so no key-shaped literal lands in the repo (gitleaks).
KEY = "sk-or-v1-" + "ab12" * 16
PERSONA = "I am the sentinel persona of Example Corp."
ALLOWED_EXITS = {0, 1, 2, 3, 4}


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    fake = FakeRunner({"espanso restart": ""})
    monkeypatch.setattr(deploy, "run_command", fake)
    return fake


def _changes(calls: list[list[str]]) -> list[list[str]]:
    """The commands that change something: the launcher lookup and the Espanso check only read."""
    reads = ("uv tool dir", "espanso path config", "espanso status")
    return [call for call in calls if " ".join(call) not in reads]


@pytest.fixture
def tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(common, "stdin_is_tty", lambda: True)


@pytest.fixture
def clipboard(monkeypatch: pytest.MonkeyPatch) -> str:
    import pyperclip

    from promptmend import clipboard_guard

    text = "clipboard sentinel text 42"
    monkeypatch.setattr(pyperclip, "paste", lambda: text)
    monkeypatch.setattr(clipboard_guard, "is_concealed", lambda: None)
    return text


def _run(*args: str, input: str | None = None) -> Result:
    return runner.invoke(app, list(args), input=input)


def _tree(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


# --- --version, help, lazy loading --------------------------------------------------------


def test_version() -> None:
    result = _run("--version")
    assert result.exit_code == 0
    assert result.stdout == f"{__version__}\n"


def test_help_lists_every_command() -> None:
    result = _run("--help")
    assert result.exit_code == 0
    for name in (
        "improve",
        "persona",
        "espanso",
        "setup",
        "config",
        "secrets",
        "profiles",
        "stats",
        "history",
        "doctor",
    ):
        assert name in result.stdout


# --- exit codes, NO_COLOR -----------------------------------------------------------------


def test_unknown_setting_is_a_usage_error() -> None:
    result = _run("config", "get", "NOPE")
    assert result.exit_code == 2


def test_no_terminal_never_prompts(saved: Path) -> None:
    config_store_secret(saved)
    result = _run("secrets", "remove", "OPENROUTER_API_KEY")
    assert result.exit_code == common.NEEDS_TERMINAL
    assert "not a terminal" in result.stderr
    assert "OPENROUTER_API_KEY" in (saved / "secrets.toml").read_text("utf-8")


@pytest.mark.parametrize(
    ("no_color", "tty_out", "colored"),
    [
        ("", True, True),
        ("1", True, False),
        ("", False, False),
    ],
)
def test_no_color(
    monkeypatch: pytest.MonkeyPatch, no_color: str, tty_out: bool, colored: bool
) -> None:
    monkeypatch.setenv("NO_COLOR", no_color)
    monkeypatch.setattr(common, "stdout_is_tty", lambda: tty_out)
    assert ("\x1b[" in common.paint("ok", "green")) is colored


# --- config -------------------------------------------------------------------------------


def config_store_secret(directory: Path, value: str = KEY) -> None:
    from promptmend import config_store

    config_store.save_secret("OPENROUTER_API_KEY", value)
    assert (directory / "secrets.toml").is_file()


def test_config_show_provenance_and_masking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".env").write_text(
        f"PROMPT_PROFILE=general\nPROMPT_PERSONA={PERSONA}\nOPENROUTER_API_KEY={KEY}\n", "utf-8"
    )
    monkeypatch.setenv("PROMPT_PROFILE", "default")
    result = _run("config", "show", "--raw")
    assert result.exit_code == 0, result.output
    line = next(x for x in result.stdout.splitlines() if x.startswith("PROMPT_PROFILE "))
    assert "[environment; overrides" in line
    assert str(tmp_path / ".env") in line
    assert KEY not in result.output
    assert PERSONA not in result.output
    assert "<set>" in result.stdout
    # Not even a key's length (#222).
    assert f"{len(KEY)} chars" not in result.stdout


def test_config_get_never_prints_a_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    result = _run("config", "get", "OPENROUTER_API_KEY")
    assert result.exit_code == 1
    assert KEY not in result.output
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    assert _run("config", "get", "PROMPT_PROFILE").stdout == "general\n"


def test_config_set_and_unset(saved: Path) -> None:
    result = _run("config", "set", "PROMPT_PROFILE", "general")
    assert result.exit_code == 0, result.output
    assert 'PROMPT_PROFILE = "general"' in (saved / "config.toml").read_text("utf-8")
    assert _run("config", "get", "PROMPT_PROFILE").stdout == "general\n"
    assert _run("config", "unset", "PROMPT_PROFILE").exit_code == 0
    assert "PROMPT_PROFILE" not in (saved / "config.toml").read_text("utf-8")


def test_config_set_validates(saved: Path) -> None:
    result = _run("config", "set", "PROMPT_LOCAL_ONLY", "maybe")
    assert result.exit_code == 1
    assert "true or false" in result.stderr
    assert not (saved / "config.toml").exists()


# OPENROUTER_PRO_MAX_TOKENS takes a whole number above 0, or empty to inherit
# OPENROUTER_MAX_TOKENS (#31).
def test_config_set_pro_max_tokens(saved: Path) -> None:
    result = _run("config", "set", "OPENROUTER_PRO_MAX_TOKENS", "0")
    assert result.exit_code == 1
    assert "empty or a whole number above 0" in result.stderr
    assert _run("config", "set", "OPENROUTER_PRO_MAX_TOKENS", "4000").exit_code == 0
    assert "OPENROUTER_PRO_MAX_TOKENS = 4000" in (saved / "config.toml").read_text("utf-8")
    assert _run("config", "validate").exit_code == 0
    assert _run("config", "set", "OPENROUTER_PRO_MAX_TOKENS", "").exit_code == 0
    assert _run("config", "get", "OPENROUTER_PRO_MAX_TOKENS").stdout == "\n"
    assert _run("config", "validate").exit_code == 0


def test_config_set_refuses_a_secret_and_a_key_shaped_value(saved: Path) -> None:
    for name in secret_names():
        result = _run("config", "set", name, KEY)
        assert result.exit_code == 2
        assert KEY not in result.output
    result = _run("config", "set", "PROMPT_PERSONA", KEY)
    assert result.exit_code == 2
    assert KEY not in result.output
    assert not (saved / "config.toml").exists()


def test_config_set_refuses_in_legacy_mode(tmp_path: Path) -> None:
    result = _run("config", "set", "PROMPT_PROFILE", "general")
    assert result.exit_code == 1
    assert "PROMPTMEND_ENV is set" in result.stderr
    assert not paths.settings_file().exists()


# The legacy-mode refusal quotes the path PROMPTMEND_ENV names, redacted as other quoted
# values are: a key typed into it is described, an ordinary path shown as it is (#456).
def test_legacy_refusal_redacts_a_key_in_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(paths.ENV_FILE_VAR, f"{tmp_path}/{KEY}/.env")
    result = _run("config", "set", "PROMPT_PROFILE", "general")
    assert result.exit_code == 1
    assert "PROMPTMEND_ENV is set (<redacted, " in result.stderr
    assert KEY not in result.stderr
    monkeypatch.setenv(paths.ENV_FILE_VAR, f"{tmp_path}/legacy.env")
    with pytest.raises(settings_service.ServiceError, match=r"legacy\.env"):
        settings_service.refuse_in_legacy_mode("config.toml")


# Headless setup's smoke step and the wizard's Done row judge the runs alike (#456):
# setup fails exactly when smoke_outcome() is False, and lists a run left to do exactly when
# it is None (not run), the printed lines unchanged.
@pytest.mark.parametrize(
    ("oks", "outcome"),
    [([True], True), ([False], False), ([None], None), ([True, None], None)],
    ids=["passed", "failed", "not-run", "passed-and-not-run"],
)
def test_headless_smoke_step_agrees_with_the_wizard(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    oks: list[bool | None],
    outcome: bool | None,
) -> None:
    from promptmend.commands import setup as setup_cmd

    runs = [
        setup_guide.SmokeRun("-i-", "openrouter")
        if ok is not None
        else setup_guide.SmokeRun(None, None)
        for ok in oks
    ]
    results = iter(ok for ok in oks if ok is not None)
    monkeypatch.setattr(setup_guide, "smoke_runs", lambda *_: runs)
    monkeypatch.setattr(
        smoke, "run", lambda provider: smoke.SmokeResult(next(results), "", 1, "stub said so")
    )
    steps = setup_cmd._Steps()
    setup_cmd._smoke_step(steps, "both")
    assert setup_guide.smoke_outcome(oks) is outcome
    assert bool(steps.failed) is (outcome is False)
    assert bool(steps.todo) is (None in oks)
    shown = capsys.readouterr()
    if True in oks:
        assert "  ok: -i- (openrouter): passed: stub said so\n" in shown.out
    if False in oks:
        assert shown.err == "  failed: -i- (openrouter): failed: stub said so\n"
    if None in oks:
        assert "  local: not run: no trigger stays on this computer" in shown.out


def test_config_validate(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run("config", "validate").exit_code == 0
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "maybe")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert "PROMPT_LOCAL_ONLY must be true or false" in result.stdout


def test_config_validate_and_set_reject_an_invalid_extra_pattern(
    monkeypatch: pytest.MonkeyPatch, saved: Path
) -> None:
    result = _run("config", "set", "PROMPT_EXTRA_PATTERNS", "falcon;(")
    assert result.exit_code == 1
    assert "entry 2 (custom_2) is not a valid regex" in result.stderr
    assert not (saved / "config.toml").exists()
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", "falcon;(")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert "PROMPT_EXTRA_PATTERNS must be" in result.stdout
    assert "falcon" not in result.output


# A .env value cut at an unquoted ` #` is a problem for `config validate`, named by setting
# only (#32).
def test_config_validate_reports_a_value_cut_at_a_comment(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("PROMPT_EXTRA_PATTERNS=ticket #\\d{5}\n")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert "the value of PROMPT_EXTRA_PATTERNS was cut at ' #'" in result.stdout
    assert "ticket" not in result.output
    (tmp_path / ".env").write_text(
        'PROMPT_EXTRA_PATTERNS="ticket #\\d{5}"\nOLLAMA_MODEL=m  # an ordinary comment\n'
    )
    assert _run("config", "validate").exit_code == 0


def test_config_validate_redacts_a_value_matching_a_user_pattern(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", "falcon")
    monkeypatch.setenv("PROMPT_TIMEOUT_SECONDS", "falcon")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert "PROMPT_TIMEOUT_SECONDS must be" in result.stdout
    assert "falcon" not in result.output


# A saved model@endpoint: a warning in doctor too, and `-i-` keeps running on a bad pro model.
@pytest.mark.parametrize("name", ["OPENROUTER_MODEL", "OPENROUTER_PRO_MODEL"])
def test_config_validate_reports_an_endpoint_in_a_model(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from promptmend.config import ConfigLayers

    monkeypatch.setenv(name, "openai/gpt-6-luna@auto")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert f"problem: {name} takes the model alone" in result.stdout
    assert "improve would stop" not in result.stdout
    check = doctor._config_check(ConfigLayers.resolve(strict=False), None)
    assert (check.status, f"problem: {check.message}" in result.stdout) == ("warn", True)


# The persona goes with every call, unscanned by the gate: validate scans it once and names
# the findings only (#29 B).
def test_config_validate_scans_the_persona(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run("config", "validate").exit_code == 0  # no persona
    monkeypatch.setenv("PROMPT_PERSONA", "I am a data engineer at Example Corp.")
    assert _run("config", "validate").exit_code == 0
    # One word with a digit and three classes is bare_token in a draft, not in a persona.
    monkeypatch.setenv("PROMPT_PERSONA", "DataOps2Lead")
    assert _run("config", "validate").exit_code == 0
    address = "jane.doe" + "@" + "example.com"
    monkeypatch.setenv("PROMPT_PERSONA", f"I am a falcon analyst, mail {address}.")
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", "falcon")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert (
        "problem: PROMPT_PERSONA matches the data-protection patterns: email, custom_1; it is "
        "sent unscanned with every cloud call"
    ) in result.stdout
    assert "falcon" not in result.output
    assert address not in result.output
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")  # nothing leaves the machine
    assert _run("config", "validate").exit_code == 0
    monkeypatch.setenv("PROMPT_GATE_LOCAL", "true")  # ...unless localhost may relay
    assert _run("config", "validate").exit_code == common.PROBLEMS
    monkeypatch.delenv("PROMPT_LOCAL_ONLY")
    monkeypatch.setenv("PROMPT_PROFILE", "general")  # no {{PERSONA_RULE}}: never sent
    assert _run("config", "validate").exit_code == 0


def test_config_validate_unknown_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PROFILE", "nosuch")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert "Unknown profile" in result.stdout


# PROMPT_LOCAL_PROFILE (#404): an unknown name is a problem, empty is valid (PROMPT_PROFILE),
# and a local profile that sends a flagged persona is flagged as PROMPT_PROFILE's would be.
def test_config_validate_checks_the_local_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "nosuch")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert "problem: Unknown profile: 'nosuch'" in result.stdout
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "")
    assert _run("config", "validate").exit_code == 0
    from promptmend.settings_checks import persona_problem

    address = "jane.doe" + "@" + "example.com"
    flagged = Settings(persona=f"Mail {address}", profile="general", local_profile="default")
    assert persona_problem(flagged) is not None
    plain = Settings(persona=f"Mail {address}", profile="general", local_profile="general")
    assert persona_problem(plain) is None


# The retired `default-pro` (an alias of default from 0.14.0 until #414) is now an unknown
# profile like any other: `config set` saves it, as it saves any name (a profile of yours may
# be added later), and `config validate` and doctor report it, naming the valid profiles.
@pytest.mark.parametrize("name", ["PROMPT_PROFILE", "PROMPT_PRO_PROFILE", "PROMPT_LOCAL_PROFILE"])
def test_retired_default_pro_is_an_unknown_profile(saved: Path, name: str) -> None:
    assert _run("config", "set", name, "default-pro").exit_code == 0
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    expected = "Unknown profile: 'default-pro'. Choose from: default, general"
    assert f"problem: {expected}" in result.stdout
    _, settings = settings_service.load_layers()
    check = doctor._profiles_check(settings)
    assert (check.status, check.message) == (doctor.FAIL, expected)


# A removed setting left in config.toml (PROMPT_UI_INTRO, #245) is named, with the file, by
# `config validate` and counted by doctor's config check (#414). `config unset` removes it
# and leaves the rest; a name that is no setting and not in the file stays a usage error, as
# it does in legacy mode.
def test_a_removed_setting_in_config_toml_is_reported(
    saved: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from promptmend.config import ConfigLayers

    saved.mkdir(parents=True, exist_ok=True)
    toml = saved / "config.toml"
    toml.write_text('PROMPT_UI_INTRO = false\nOLLAMA_MODEL = "m"\n', "utf-8")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert (
        f"problem: {toml}: 'PROMPT_UI_INTRO' in config.toml is not a setting; it was ignored"
    ) in result.stdout
    check = doctor._config_check(ConfigLayers.resolve(strict=False), None)
    assert (check.status, check.message) == (doctor.WARN, "1 finding(s); run `config validate`")
    missing = _run("config", "unset", "NOT_THERE")
    assert missing.exit_code == 2
    assert "'NOT_THERE' is not a setting; see `config show`" in _plain(missing.output)
    version = _run("config", "unset", "config_version")
    assert version.exit_code == 2
    unset = _run("config", "unset", "PROMPT_UI_INTRO")
    assert (unset.exit_code, unset.stderr) == (0, "")
    assert unset.stdout == f"'PROMPT_UI_INTRO' removed from {toml} (not a setting).\n"
    assert config_store.read_settings().table == {"config_version": 1, "OLLAMA_MODEL": "m"}
    assert _run("config", "validate").exit_code == 0
    again = _run("config", "unset", "PROMPT_UI_INTRO")
    assert again.exit_code == 2
    assert "'PROMPT_UI_INTRO' is not a setting" in _plain(again.output)
    # Legacy mode: the .env is the user's to edit; the name is refused as before.
    env = tmp_path / "legacy.env"
    env.write_text("PROMPT_UI_INTRO=false\n", "utf-8")
    monkeypatch.setenv("PROMPTMEND_ENV", str(env))
    legacy = _run("config", "unset", "PROMPT_UI_INTRO")
    assert legacy.exit_code == 2
    assert "'PROMPT_UI_INTRO' is not a setting" in _plain(legacy.output)
    assert env.read_text("utf-8") == "PROMPT_UI_INTRO=false\n"


# The name `config unset` removes is the user's own text: a key pasted on the left of a line
# is removed without being repeated, a control character is shown as its escape, and the
# refusal quotes a name the same way before the CLI's own redaction of usage errors.
def test_config_unset_never_repeats_a_key_like_name(saved: Path) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    toml = saved / "config.toml"
    toml.write_text(f'"{KEY}" = 1\n"\\u001b[31mX" = 2\nOLLAMA_MODEL = "m"\n', "utf-8")
    unset = _run("config", "unset", KEY)
    assert (unset.exit_code, unset.stderr) == (0, "")
    assert KEY not in unset.stdout
    assert unset.stdout == f"<redacted, {len(KEY)} chars> removed from {toml} (not a setting).\n"
    escape = _run("config", "unset", "\x1b[31mX")
    assert escape.exit_code == 0
    assert "\x1b" not in escape.stdout
    assert escape.stdout.startswith("'\\x1b[31mX' removed from ")
    assert config_store.read_settings().table == {"config_version": 1, "OLLAMA_MODEL": "m"}
    assert KEY not in str(settings_service.NotASetting(KEY))


# `config unset` removes a name only when its value is a plain one (an array of scalars
# too): a table, an array of tables or of inline tables (at any depth) is a section, which is
# refused as a usage error and left for the user to edit, a setting's name too (#454).
def test_config_unset_never_removes_a_section(saved: Path) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    toml = saved / "config.toml"
    text = (
        'LIST = [1, [2, 3]]\nINLINE = [{ a = 1 }]\nNESTED = [[{ a = 1 }]]\nLMSTUDIO_MODEL = "m"\n'
        '[ui]\ntheme = "dark"\n[[hooks]]\nx = 1\n[OLLAMA_MODEL]\nname = "m"\n'
    )
    toml.write_text(text, "utf-8")
    for name in ("ui", "hooks", "INLINE", "NESTED", "OLLAMA_MODEL"):
        result = _run("config", "unset", name)
        assert result.exit_code == 2, name
        expected = f"'{name}' in {toml} is a section, not a setting; edit the file by hand"
        assert expected in _plain(result.output)
        assert toml.read_text("utf-8") == text
    assert _run("config", "unset", "LIST").exit_code == 0
    assert "LIST" not in config_store.read_settings().table


# A key saved by hand in config.toml blocks every save, and the refusal and `config validate`
# name the way out; `config unset` clears it without repeating it or moving it to the secrets
# file, and saves work again. A secret config.toml does not hold is refused as before, and in
# legacy mode always (#454).
def test_config_unset_clears_a_secret_saved_in_config_toml(
    saved: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    name = "OPENROUTER_API_KEY"
    saved.mkdir(parents=True, exist_ok=True)
    toml = saved / "config.toml"
    toml.write_text(f'{name} = "{KEY}"\nOLLAMA_MODEL = "m"\n', "utf-8")
    way_out = (
        f"{name} in config.toml is a secret; clear it with `promptmend config unset {name}` "
        f"and save the key with `promptmend secrets set {name}`"
    )
    blocked = _run("config", "set", "OLLAMA_MODEL", "n")
    assert blocked.exit_code == 1
    assert f"{way_out}; until then nothing is saved in config.toml" in _plain(blocked.output)
    validate = _run("config", "validate")
    assert f"problem: {toml}: {way_out}" in validate.stdout
    unset = _run("config", "unset", name)
    assert (unset.exit_code, unset.stderr) == (0, "")
    assert unset.stdout == (
        f"{name} removed from {toml}; save the key with `promptmend secrets set {name}`.\n"
    )
    assert KEY not in blocked.output + validate.output + unset.output
    assert config_store.read_settings().table == {"config_version": 1, "OLLAMA_MODEL": "m"}
    assert config_store.saved_secret_names() == ()
    assert _run("config", "set", "OLLAMA_MODEL", "n").exit_code == 0
    refusal = config_store.secret_refusal(name, "remove")
    assert refusal == (
        f"{name} is a secret: remove it from the secrets file with "
        f"`promptmend secrets remove {name}`"
    )
    again = _run("config", "unset", name)
    assert again.exit_code == 2
    assert refusal in _plain(again.output)
    env = tmp_path / "legacy.env"
    env.write_text(f"{name}={KEY}\n", "utf-8")
    monkeypatch.setenv("PROMPTMEND_ENV", str(env))
    legacy = _run("config", "unset", name)
    assert legacy.exit_code == 2
    assert refusal in _plain(legacy.output)
    assert env.read_text("utf-8") == f"{name}={KEY}\n"


# Two keys saved by hand in config.toml do not block each other's removal: they are cleared
# one at a time, while any other save waits until neither is left (#454).
def test_config_unset_clears_two_secrets_one_at_a_time(saved: Path) -> None:
    other = "sk-ant-api03-" + "cd34" * 16
    saved.mkdir(parents=True, exist_ok=True)
    toml = saved / "config.toml"
    toml.write_text(
        f'OPENROUTER_API_KEY = "{KEY}"\nANTHROPIC_API_KEY = "{other}"\nOLLAMA_MODEL = "m"\n',
        "utf-8",
    )
    outputs = []
    first = _run("config", "unset", "OPENROUTER_API_KEY")
    outputs.append(first.output)
    assert first.exit_code == 0
    table = config_store.read_settings().table
    assert table == {"config_version": 1, "ANTHROPIC_API_KEY": other, "OLLAMA_MODEL": "m"}
    blocked = _run("config", "set", "OLLAMA_MODEL", "n")
    outputs.append(blocked.output)
    assert blocked.exit_code == 1
    assert "ANTHROPIC_API_KEY in config.toml is a secret" in _plain(blocked.output)
    assert "OPENROUTER_API_KEY" not in blocked.output
    second = _run("config", "unset", "ANTHROPIC_API_KEY")
    outputs.append(second.output)
    assert second.exit_code == 0
    assert config_store.read_settings().table == {"config_version": 1, "OLLAMA_MODEL": "m"}
    assert _run("config", "set", "OLLAMA_MODEL", "n").exit_code == 0
    assert not any(KEY in out or other in out for out in outputs)


# --- secrets ------------------------------------------------------------------------------


def test_secrets_set_from_stdin_status_and_remove(saved: Path) -> None:
    result = _run("secrets", "set", "OPENROUTER_API_KEY", "--stdin", input=f"{KEY}\n")
    assert result.exit_code == 0, result.output
    assert KEY not in result.output
    status = _run("secrets", "status")
    assert "OPENROUTER_API_KEY  set  from" in status.stdout
    assert "ANTHROPIC_API_KEY   not set" in status.stdout
    assert KEY not in status.output
    assert _run("secrets", "remove", "OPENROUTER_API_KEY", "--yes").exit_code == 0
    assert "not set" in _run("secrets", "status").stdout.splitlines()[-1]


# A key of only spaces is no key, as doctor and the call say (#505).
@pytest.mark.parametrize("args", [("secrets", "status"), ("config", "show")])
def test_a_blank_key_is_shown_as_not_set(
    saved: Path, monkeypatch: pytest.MonkeyPatch, args: tuple[str, str]
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    line = next(x for x in _run(*args).stdout.splitlines() if "OPENROUTER_API_KEY" in x)
    assert "not set" in line


def test_config_show_raw_lists_a_blank_key_as_not_set(saved: Path) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", KEY)
    secrets = saved / "secrets.toml"
    secrets.write_text(secrets.read_text("utf-8").replace(KEY, "  "), "utf-8")
    assert "      OPENROUTER_API_KEY = <not set>" in _run("config", "show", "--raw").stdout


def test_secrets_status_names_a_blank_variable_over_a_saved_key(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    lines = _run("secrets", "status").stdout.splitlines()
    assert "OPENROUTER_API_KEY  empty in the environment, over the saved key" in lines


def test_a_blank_secrets_file_key_is_not_hidden_by_a_blank_variable(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unsetting the variable would leave the blank key of secrets.toml, over config.toml's."""
    config_store.save_secret("OPENROUTER_API_KEY", KEY)
    secrets = saved / "secrets.toml"
    secrets.write_text(secrets.read_text("utf-8").replace(KEY, "  "), "utf-8")
    (saved / "config.toml").write_text(f'OPENROUTER_API_KEY = "{KEY}"\n', "utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    layers, settings = settings_service.load_layers()
    assert layers.keys_below("OPENROUTER_API_KEY")  # config.toml's
    assert settings.hidden_keys == ()
    assert "OPENROUTER_API_KEY  not set" in _run("secrets", "status").stdout


def test_secrets_status_does_not_count_a_blank_saved_key(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    assert "(also set in " in _run("secrets", "status").stdout
    secrets = saved / "secrets.toml"
    secrets.write_text(secrets.read_text("utf-8").replace(KEY, "  "), "utf-8")
    assert "OPENROUTER_API_KEY  set  from environment\n" in _run("secrets", "status").stdout


@pytest.mark.parametrize("over_saved", [False, True])
def test_setup_calls_a_blank_key_not_set(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
    over_saved: bool,
) -> None:
    if over_saved:
        config_store.save_secret("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    result = _setup(espanso, "--non-interactive")
    fix = (
        "OPENROUTER_API_KEY is set and empty in the environment and overrides the saved key: "
        "unset OPENROUTER_API_KEY there"
        if over_saved
        else "OPENROUTER_API_KEY is not set; `promptmend secrets set OPENROUTER_API_KEY --stdin`"
    )
    assert f"  to do: {fix}" in result.stdout
    assert "OPENROUTER_API_KEY is set (from" not in result.stdout


def test_secrets_set_hidden_prompt(saved: Path, tty: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(common, "_getpass", lambda prompt: KEY)
    assert _run("secrets", "set", "ANTHROPIC_API_KEY").exit_code == 0
    assert KEY in (saved / "secrets.toml").read_text("utf-8")


def test_secrets_set_without_terminal_or_stdin(saved: Path) -> None:
    result = _run("secrets", "set", "OPENROUTER_API_KEY")
    assert result.exit_code == common.NEEDS_TERMINAL
    assert "--stdin" in result.stderr


def test_secrets_refused_in_legacy_mode() -> None:
    result = _run("secrets", "set", "OPENROUTER_API_KEY", "--stdin", input=f"{KEY}\n")
    assert result.exit_code == 1
    assert "PROMPTMEND_ENV is set" in result.stderr


def test_secrets_set_rejects_a_non_secret_name(saved: Path) -> None:
    assert _run("secrets", "set", "PROMPT_PROFILE", "--stdin", input="x\n").exit_code == 2


# --- No command accepts a key as an argument ----------------------------------------------


def _leaves(
    command: Command | None, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], Command]]:
    from typer.core import TyperGroup

    assert command is not None
    if isinstance(command, TyperGroup):
        ctx = Context(command)
        for name in command.list_commands(ctx):
            yield from _leaves(command.get_command(ctx, name), (*path, name))
    else:
        yield path, command


def _all_leaves() -> dict[tuple[str, ...], Command]:
    import typer

    return dict(_leaves(typer.main.get_command(app)))


# improve takes the draft (--text), which the data-protection gate scans; it is data, never a
# setting. Every other value a command takes is listed here with a harmless stand-in.
TRIGGER_COMMANDS = {("improve",), ("persona",)}
REQUIRED: dict[tuple[str, ...], list[str]] = {
    ("config", "get"): ["PROMPT_PROFILE"],
    ("config", "set"): ["PROMPT_PERSONA", "x"],
    ("config", "unset"): ["PROMPT_PROFILE"],
    ("secrets", "set"): ["OPENROUTER_API_KEY"],
    ("secrets", "remove"): ["OPENROUTER_API_KEY"],
    ("profiles", "new"): ["mine"],
}
BASE: dict[tuple[str, ...], list[str]] = {
    ("setup",): ["--non-interactive", "--no-smoke-test"],
}
# Option names that suggest a secret. Allowed: the improve output cap.
SUSPICIOUS = ("key", "secret", "password", "token", "credential")
ALLOWED_NAMES = {"max_tokens"}  # an output cap


def test_no_option_is_named_like_a_secret() -> None:
    for path, command in _all_leaves().items():
        for param in command.params:
            name = param.name or ""
            if name in ALLOWED_NAMES:
                continue
            flag_only = getattr(param, "is_flag", False)
            assert flag_only or not any(w in name for w in SUSPICIOUS), (path, name)


def test_secrets_set_takes_no_value_argument() -> None:
    command = _all_leaves()[("secrets", "set")]
    values = [p.name for p in command.params if not getattr(p, "is_flag", False)]
    assert values == ["name"]


def _value_params(command: Command) -> list[Parameter]:
    return [p for p in command.params if not getattr(p, "is_flag", False) and p.name != "help"]


@pytest.mark.parametrize("path", sorted(set(_all_leaves()) - TRIGGER_COMMANDS), ids=" ".join)
def test_no_command_accepts_a_key_as_an_argument(
    path: tuple[str, ...],
    saved: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clipboard: str,
) -> None:
    """Each value a command takes, given a key: the key is never saved anywhere and never
    becomes a setting or a secret."""
    monkeypatch.setattr(deploy, "run_command", FakeRunner())
    monkeypatch.setattr(smoke, "run", lambda provider: pytest.fail("no smoke test here"))
    command = _all_leaves()[path]
    for param in _value_params(command):
        args = list(REQUIRED.get(path, []))
        if param.param_type_name == "argument":
            position = [p for p in command.params if p.param_type_name == "argument"].index(param)
            args[position] = KEY
        else:
            args += [param.opts[0], KEY]
        result = _run(*path, *BASE.get(path, []), *args, input="")
        assert result.exit_code in ALLOWED_EXITS, (param.name, result.output)
        assert KEY not in result.output, param.name
        layers = config.ConfigLayers.resolve(strict=False)
        assert KEY not in [e.value for e in layers.entries.values()], param.name
        for file in _tree(tmp_path):
            assert KEY.encode() not in file.read_bytes(), (param.name, file)


# --- Repair mode: every command runs on a broken config ------------------------------------


def _commands(espanso: Path) -> dict[tuple[str, ...], list[list[str]]]:
    where = ["--espanso-dir", str(espanso), "--launcher", LAUNCHER]
    return {
        ("setup",): [
            ["setup", "--non-interactive", "--no-smoke-test", *where],
        ],
        ("config", "show"): [["config", "show"], ["config", "show", "--raw"]],
        ("config", "get"): [["config", "get", "PROMPT_PROFILE"]],
        ("config", "set"): [["config", "set", "PROMPT_PROFILE", "general"]],
        ("config", "unset"): [["config", "unset", "PROMPT_PROFILE"]],
        ("config", "validate"): [["config", "validate"]],
        ("secrets", "set"): [["secrets", "set", "OPENROUTER_API_KEY", "--stdin"]],
        ("secrets", "status"): [["secrets", "status"]],
        ("secrets", "remove"): [["secrets", "remove", "OPENROUTER_API_KEY", "--yes"]],
        ("profiles", "list"): [["profiles", "list"]],
        ("profiles", "new"): [["profiles", "new", "mine", "--from", "general"]],
        ("stats",): [["stats"], ["stats", "--json", "--by", "day"]],
        ("history", "last"): [["history", "last"], ["history", "last", "-n", "3", "--json"]],
        ("history", "export"): [
            ["history", "export"],
            ["history", "export", "--file", str(espanso / "export.json")],
        ],
        ("history", "prune"): [["history", "prune"]],
        ("history", "reset"): [["history", "reset", "--yes"]],
        ("doctor",): [
            ["doctor"],
            ["doctor", "--json", *where],
            ["doctor", "--timing", "--runs", "1", "--no-clipboard"],
        ],
        ("espanso", "status"): [["espanso", "status", *where]],
        ("espanso", "deploy"): [["espanso", "deploy", "--dry-run", *where]],
        ("espanso", "detach"): [
            ["espanso", "detach", "--yes"],
            ["espanso", "detach", "--dry-run", "--espanso-dir", str(espanso)],
        ],
        ("improve",): [["improve", "--source", "argument", "--text", "a draft"]],
        ("persona",): [["persona"]],
        # Without a terminal (as here) the interface exits 3 before reading anything.
        ("ui",): [["ui"]],
    }


def test_the_repair_list_covers_every_command(tmp_path: Path) -> None:
    assert set(_commands(tmp_path)) == set(_all_leaves())


def _break(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if kind == "dotenv":
        (tmp_path / ".env").write_text(
            "PROMPT_LOCAL_ONLY=maybe\nOPENROUTER_MODEL=xPROMPT_PROFILE=general\nno equals\n\xff\n",
            "utf-8",
        )
        return
    monkeypatch.delenv("PROMPTMEND_ENV")
    directory = paths.user_config_dir()
    if kind == "linked-folder":
        directory.parent.mkdir(parents=True, exist_ok=True)
        try:
            directory.symlink_to(tmp_path / "gone", target_is_directory=True)
        except OSError:  # Windows without the symlink privilege
            pytest.skip("cannot create symlinks here")
        return
    directory.mkdir(parents=True)
    name = "config.toml" if kind == "toml" else "secrets.toml"
    (directory / name).write_text("this = = not toml\n[[\n", "utf-8")


@pytest.mark.parametrize("kind", ["dotenv", "toml", "secrets", "linked-folder"])
def test_every_command_runs_on_a_broken_config(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, espanso: Path, clipboard: str
) -> None:
    _break(kind, tmp_path, monkeypatch)
    monkeypatch.setattr(deploy, "run_command", FakeRunner())
    monkeypatch.setattr(smoke, "time_runs", _fake_time_runs)
    for argv_list in _commands(espanso).values():
        for argv in argv_list:
            result = _run(*argv, input="")
            assert result.exception is None or isinstance(result.exception, SystemExit), (
                argv,
                result.exception,
            )
            assert result.exit_code in ALLOWED_EXITS, (argv, result.output)
            assert "Traceback" not in result.output, argv
    assert not (tmp_path / "gone").exists()


# --- doctor -------------------------------------------------------------------------------


def _doctor(*args: str) -> Result:
    return _run("doctor", "--launcher", LAUNCHER, *args)


def _fake_time_runs(
    argv: Sequence[str], env: Mapping[str, str], runs: int, expect: object
) -> tuple[list[float], str | None]:
    """smoke.time_runs without a child: 0.3 s cold, then 0.1 s a run; persona fails."""
    if "persona" in argv:
        return [0.3], "wrote to stderr"
    return [0.3] + [0.1] * runs, None


def test_plain_doctor_starts_no_child(
    espanso: Path, monkeypatch: pytest.MonkeyPatch, fake_run: FakeRunner
) -> None:
    import subprocess

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"plain doctor started a child: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    for args in ([], ["--json"]):
        result = _doctor("--no-clipboard", "--espanso-dir", str(espanso), *args)
        assert result.exit_code in (0, common.PROBLEMS), result.output
        assert "Timing" not in result.output
    assert "timing" not in json.loads(result.stdout)


def test_doctor_timing_json_is_additive(
    espanso: Path, monkeypatch: pytest.MonkeyPatch, fake_run: FakeRunner
) -> None:
    monkeypatch.setattr(smoke, "time_runs", _fake_time_runs)
    result = _doctor("--no-clipboard", "--espanso-dir", str(espanso), "--json", "--timing")
    data = json.loads(result.stdout)
    assert set(data) == {"schema_version", "version", "status", "checks", "verdict", "timing"}
    assert data["schema_version"] == 1
    assert tuple(data["checks"]) == doctor.CHECK_IDS
    timing = data["timing"]
    assert set(timing) == {
        "warm_runs",
        "launcher",
        "launcher_note",
        "drift_note",
        "interpreter",
        "runs",
        "checks_ms",
    }
    assert timing["warm_runs"] == 5
    assert timing["launcher"] is None  # LAUNCHER is not a file here
    for run in timing["runs"]:
        assert set(run) == {
            "command",
            "via",
            "status",
            "cold_ms",
            "warm_median_ms",
            "warm_runs",
            "message",
        }
    persona = next(r for r in timing["runs"] if r["command"] == "persona")
    assert (persona["status"], persona["message"]) == ("failed", "wrote to stderr")
    assert set(timing["checks_ms"]) <= set(doctor.CHECK_IDS)
    # The exit code still comes from the checks alone (here the missing key).
    assert result.exit_code == common.PROBLEMS
    assert data["status"] == "fail"


def test_doctor_timing_table(
    espanso: Path, monkeypatch: pytest.MonkeyPatch, fake_run: FakeRunner
) -> None:
    monkeypatch.setattr(smoke, "time_runs", _fake_time_runs)
    result = _doctor("--no-clipboard", "--espanso-dir", str(espanso), "--timing", "--runs", "2")
    out = result.stdout
    assert "Timing against a local stub (no provider call)" in out
    assert "median of 2 warm" in out
    # Normalised as timing.timing() does it: on Windows the POSIX literal gains a drive letter.
    shown = Path(os.path.abspath(Path(LAUNCHER).expanduser()))
    assert f"launcher:    {shown} is not a file; timed through the interpreter only" in out
    assert re.search(r"--version\s+interpreter\s+300\s+100\n", out)
    assert re.search(r"persona\s+interpreter\s+300\s+-\s+failed: wrote to stderr", out)
    assert "doctor's checks: version " in out
    assert "Traceback" not in result.output
    # The checks come first, the timing after them.
    assert out.index("local_servers:") < out.index("Timing against")


def test_doctor_runs_needs_timing() -> None:
    result = _doctor("--runs", "3")
    assert result.exit_code == common.USAGE
    assert "--runs needs --timing" in _plain(result.output)


@pytest.mark.parametrize("runs", ["0", "51"])
def test_doctor_runs_is_bounded(runs: str) -> None:
    result = _doctor("--timing", "--runs", runs)
    assert result.exit_code == common.USAGE


# #402: the text ends with the verdict, once, after a blank line (and after --timing's
# table); --json carries the same line and prints no text verdict; the exit code is the
# checks' alone.
def test_doctor_ends_with_the_verdict(
    espanso: Path, monkeypatch: pytest.MonkeyPatch, fake_run: FakeRunner
) -> None:
    monkeypatch.delenv("PROMPTMEND_ENV")
    monkeypatch.setattr(smoke, "time_runs", _fake_time_runs)
    where = ("--no-clipboard", "--espanso-dir", str(espanso))
    data = json.loads(_doctor(*where, "--json").stdout)
    line = data["verdict"]["line"]
    assert line.endswith("Next: `promptmend setup`")
    for extra in ((), ("--timing", "--runs", "1")):
        result = _doctor(*where, *extra)
        assert result.exit_code == common.PROBLEMS
        lines = result.stdout.splitlines()
        assert lines[-2:] == ["", line]
        assert result.stdout.count("Next: `promptmend setup`") == 1


def test_doctor_json_schema_is_stable(
    espanso: Path, clipboard: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeRunner({"espanso path config": str(espanso), "espanso status": "espanso is running"})
    monkeypatch.setattr(deploy, "run_command", fake)
    result = _doctor("--json")
    data = json.loads(result.stdout)
    assert set(data) == {"schema_version", "version", "status", "checks", "verdict"}
    assert data["schema_version"] == doctor.SCHEMA_VERSION == 1
    assert tuple(data["checks"]) == doctor.CHECK_IDS
    for check in data["checks"].values():
        assert set(check) == {"status", "message", "data"}
        assert check["status"] in {"ok", "warn", "fail", "info"}
    checks = data["checks"]
    for check_id, check in checks.items():
        assert tuple(check["data"]) == doctor.DATA_KEYS[check_id]
    assert set(checks["keys"]["data"]) == {"keys", "provider", "triggers"}
    assert set(checks["espanso"]["data"]) == {
        "found",
        "config_dir",
        "running",
        "query_failed",
        "exit_code",
        "timed_out",
        "error",
    }
    assert set(checks["match_files"]["data"]) == {"espanso_dir", "files", "legacy"}
    assert set(checks["launcher"]["data"]) == {
        "current",
        "deployed",
        "drift",
        "missing",
        "orphans",
    }
    assert set(checks["clipboard"]["data"]) == {"read", "length", "concealed", "error"}
    assert set(checks["sqlite"]["data"]) == {"version", "wal_reset_bug", "journal_mode"}
    assert checks["espanso"]["data"]["running"] is True
    # The key is missing, so the report fails, with the documented exit code.
    assert data["status"] == "fail"
    assert result.exit_code == common.PROBLEMS
    # Only read-only Espanso commands are run.
    assert {tuple(c) for c in fake.calls if c[0] == "espanso"} <= {
        ("espanso", "path", "config"),
        ("espanso", "status"),
    }


# #115: each way `espanso path config` can fail, as text and as JSON.
_PANIC = deploy.CommandFailure(
    found=True, path="/opt/bin/espanso", returncode=101, error="unable to load config"
)
_ESPANSO_CASES: list[tuple[deploy.CommandFailure | None, str, dict[str, Any]]] = [
    (
        None,
        "espanso was not found on PATH",
        {"found": False, "query_failed": False, "exit_code": None, "timed_out": False},
    ),
    (
        _PANIC,
        "espanso found at /opt/bin/espanso, but `espanso path config` failed (exit 101): "
        "unable to load config; start Espanso once (`espanso start`) or check its config "
        "(using the default folder ",
        {"found": True, "query_failed": True, "exit_code": 101, "timed_out": False},
    ),
    (
        deploy.CommandFailure(found=True, timed_out=True),
        "espanso found, but `espanso path config` timed out after 30 s (using the default ",
        {"found": True, "query_failed": True, "exit_code": None, "timed_out": True},
    ),
]


@pytest.mark.parametrize(("answer", "message", "data"), _ESPANSO_CASES)
def test_doctor_tells_espanso_failures_apart(
    answer: deploy.CommandFailure | None,
    message: str,
    data: dict[str, Any],
    clipboard: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeRunner({"espanso status": "espanso is running"})
    fake.answers["espanso path config"] = answer
    monkeypatch.setattr(deploy, "run_command", fake)
    text = _doctor().stdout
    assert f"espanso: {message}" in " ".join(text.split())
    espanso = json.loads(_doctor("--json").stdout)["checks"]["espanso"]
    assert espanso["status"] == "warn"
    assert espanso["message"].startswith(message)
    assert {k: espanso["data"][k] for k in data} == data
    assert espanso["data"]["error"] == (answer.error if answer else None)
    assert espanso["data"]["config_dir"] == str(deploy.default_espanso_dir())
    # Status is asked only when espanso is on PATH; both commands stay read-only.
    assert (["espanso", "status"] in fake.calls) is data["found"]
    assert {tuple(c) for c in fake.calls if c[0] == "espanso"} <= {
        ("espanso", "path", "config"),
        ("espanso", "status"),
    }


@pytest.mark.parametrize(("answer", "message", "data"), _ESPANSO_CASES)
def test_deploy_and_setup_say_when_they_use_the_default_folder(
    answer: deploy.CommandFailure | None,
    message: str,
    data: dict[str, Any],
    saved: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    default = tmp_path / "default-espanso"
    (default / "match").mkdir(parents=True)
    monkeypatch.setattr(deploy, "default_espanso_dir", lambda: default)
    monkeypatch.setattr(deploy, "run_command", FakeRunner({"espanso path config": answer}))
    reason = deploy.locate_espanso_dir().fallback
    notice = f"{reason}; using the default Espanso folder {default.resolve()}"
    result = _run("espanso", "deploy", "--dry-run", "--launcher", LAUNCHER)
    assert result.exit_code == 0, result.output
    assert notice in " ".join(result.stderr.split())
    assert f"Espanso match folder: {default.resolve() / 'match'}" in result.stdout
    result = _run(
        "setup",
        "--non-interactive",
        "--no-smoke-test",
        "--provider",
        "ollama",
        "--launcher",
        LAUNCHER,
    )
    assert result.exit_code == 0, result.output
    assert notice in " ".join(result.stderr.split())
    # Found by Espanso: no notice.
    monkeypatch.setattr(deploy, "run_command", FakeRunner({"espanso path config": f"{default}\n"}))
    result = _run("espanso", "deploy", "--dry-run", "--launcher", LAUNCHER)
    assert "default Espanso folder" not in result.stderr


def test_doctor_drift_case_reports_stale_and_no_secret(
    saved: Path, espanso: Path, clipboard: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The #25 drift case: a prompts-template.yml an older version deployed."""
    monkeypatch.setattr(deploy, "run_command", FakeRunner({"espanso status": "running"}))
    config_store_secret(saved)
    _run("config", "set", "PROMPT_PERSONA", PERSONA)
    real = assets.read_match
    monkeypatch.setattr(deploy, "installed_version", lambda: "0.15.0")
    monkeypatch.setattr(
        assets,
        "read_match",
        lambda name: "# old\nmatches: []\n" if name == "prompts-template.yml" else real(name),
    )
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    monkeypatch.setattr(deploy, "installed_version", lambda: "0.16.0")
    monkeypatch.setattr(assets, "read_match", real)

    text = _doctor("--espanso-dir", str(espanso))
    assert "prompts-template.yml: stale" in text.stdout
    assert text.exit_code == common.PROBLEMS
    as_json = _doctor("--espanso-dir", str(espanso), "--json")
    files = json.loads(as_json.stdout)["checks"]["match_files"]["data"]["files"]
    assert {"name": "prompts-template.yml", "state": "stale"} in files
    for result in (text, as_json):
        for sentinel in (KEY, PERSONA, clipboard):
            assert sentinel not in result.output


def test_doctor_clipboard_reports_the_length_only(
    clipboard: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deploy, "run_command", FakeRunner())
    result = _doctor()
    assert f"readable: {len(clipboard)} character(s)" in result.stdout
    assert clipboard not in result.output
    assert "skipped" in _doctor("--no-clipboard").stdout


def test_doctor_never_reads_a_concealed_clipboard(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyperclip

    from promptmend import clipboard_guard

    monkeypatch.setattr(clipboard_guard, "is_concealed", lambda: True)
    monkeypatch.setattr(pyperclip, "paste", lambda: pytest.fail("read a concealed item"))
    monkeypatch.setattr(deploy, "run_command", FakeRunner())
    assert "not read" in _doctor().stdout


def test_doctor_launcher_drift_and_missing(
    espanso: Path, clipboard: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(deploy, "run_command", FakeRunner())
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    exe = tmp_path / "bin" / "promptmend"
    exe.parent.mkdir()
    exe.write_text("", "utf-8")
    data = json.loads(
        _run("doctor", "--json", "--launcher", str(exe), "--espanso-dir", str(espanso)).stdout
    )
    launcher = data["checks"]["launcher"]
    assert launcher["data"]["drift"] is True
    assert launcher["data"]["missing"] == [LAUNCHER]
    assert launcher["data"]["orphans"] == []
    assert launcher["status"] == "fail"


# --- stats and history --------------------------------------------------------------------


def test_stats_text_states_the_caveats_and_the_history(
    monkeypatch: pytest.MonkeyPatch, record_ops: Callable[..., None]
) -> None:
    # Plain stats: one line on the history, then the numbers (#222).
    result = _run("stats")
    assert result.exit_code == 0
    assert "Note:" not in result.stdout
    assert str(history.history_path()) in result.stdout
    assert "`promptmend stats --verbose`" in result.stdout
    result = _run("stats", "--verbose")
    assert result.exit_code == 0
    for caveat in (
        "not provider billing",
        "rendered does not mean pasted",
        "ignore PROMPT_PROVIDER",
        # conftest's PROMPTMEND_ENV (legacy mode), where `config set` refuses (#396).
        "add PROMPT_HISTORY=false to the .env that PROMPTMEND_ENV names",
        str(history.history_path()),
    ):
        assert caveat in result.stdout
    assert "config set PROMPT_HISTORY" not in result.stdout
    assert "No usage recorded yet." in result.stdout
    record_ops()
    result = _run("stats", "--by", "provider")
    assert "openrouter: 2 call(s), 2 request(s)" in result.stdout
    assert "reported 0.0002 credits" in result.stdout


def test_stats_help_states_the_caveats(monkeypatch: pytest.MonkeyPatch) -> None:
    # Help panels wrap at the terminal width, which differs on CI runners (Windows too).
    monkeypatch.setenv("COLUMNS", "400")
    out = _plain(_run("stats", "--help").stdout)
    assert "not provider billing" in out
    assert "rendered does not mean pasted" in out
    assert "ignore PROMPT_PROVIDER" in out


def test_stats_name_calls_without_a_trigger(seed_history: Callable[..., None]) -> None:
    for trigger in (None, "-try-"):
        op = {
            "id": history.new_operation_id(),
            "origin": "direct",
            "trigger_id": trigger,
            "kind": "improve",
            "profile_id": "default",
            "outcome": "ok",
            "latency_ms": 10.0,
        }
        seed_history(op, [])
    out = _run("stats").stdout
    assert "no trigger (direct call): 1 call(s)" in out
    assert "-try-: 1 call(s)" in out
    assert "(none)" not in out


def test_stats_json(record_ops: Callable[..., None]) -> None:
    record_ops()
    data = json.loads(_run("stats", "--json").stdout)
    assert data["group_by"] == "trigger"
    assert len(data["caveats"]) == 3
    assert data["history"]["enabled"] is True
    assert data["rows"][0]["key"] == "-i-"
    assert data["rows"][0]["reported"] == {"credits": "0.0002"}


def test_stats_by_day_says_that_days_are_utc(record_ops: Callable[..., None]) -> None:
    record_ops()
    assert "By day (UTC), most recent first:" in _run("stats", "--by", "day").stdout
    assert "By trigger, most recent first:" in _run("stats").stdout


def test_stats_bad_group() -> None:
    assert _run("stats", "--by", "week").exit_code == 2


def test_history_export_prune_reset(tmp_path: Path, record_ops: Callable[..., None]) -> None:
    record_ops()
    data = json.loads(_run("history", "export").stdout)
    assert len(data["operations"]) == 2
    out = tmp_path / "out.csv"
    assert _run("history", "export", "--format", "csv", "-o", str(out)).exit_code == 0
    assert out.read_text("utf-8").count("\n") == 3
    assert _run("history", "export", "-o", str(out)).exit_code == 1  # never replaced
    assert "Deleted 0" in _run("history", "prune").stdout
    assert "Deleted 2" in _run("history", "prune", "--older-than", "0d", "--yes").stdout
    record_ops(1)
    assert _run("history", "reset").exit_code == common.NEEDS_TERMINAL
    assert _run("history", "reset", "--yes").exit_code == 0
    assert json.loads(_run("history", "export").stdout)["operations"] == []
    assert _run("history", "prune", "--older-than", "soon").exit_code == 2


def test_a_failed_export_removes_only_the_file_it_created(tmp_path: Path) -> None:
    database = history.history_path()
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_bytes(b"not a database" * 1000)
    out = tmp_path / "out.json"
    for _ in range(2):  # the second try is not told that the file exists
        result = _run("history", "export", "--file", str(out))
        assert result.exit_code == 1
        assert result.stderr == "error: history database is corrupt\n"
        assert not out.exists()
    out.write_text("mine", encoding="utf-8")
    assert _run("history", "export", "--file", str(out)).exit_code == 1
    assert out.read_text("utf-8") == "mine"


# export's file is --file (-o) since #405; the old --output is hidden and still accepted.
def test_history_export_file_and_the_hidden_output(
    tmp_path: Path, record_ops: Callable[..., None]
) -> None:
    record_ops()
    # _plain(): under GitHub Actions Typer colours an option's name in pieces.
    help_text = _plain(_run("history", "export", "--help").stdout)
    assert "--file" in help_text
    assert "--output" not in help_text
    first, second, third = (tmp_path / f"{n}.json" for n in ("a", "b", "c"))
    assert _run("history", "export", "--file", str(first)).exit_code == 0
    assert _run("history", "export", "--output", str(second)).exit_code == 0
    assert first.read_bytes() == second.read_bytes()
    assert _run("history", "export", "--file", str(third), "--output", str(third)).exit_code == 0
    both = _run("history", "export", "--file", str(tmp_path / "d"), "--output", str(first))
    assert both.exit_code == 2
    assert "--file" in _plain(both.stderr)
    assert not (tmp_path / "d").exists()


# --- history last (#400) ----------------------------------------------------------------------

# A fixed local zone, so the times are the same on every runner (Windows has no time.tzset()).
PLUS_TWO = timezone(timedelta(hours=2))


@pytest.fixture
def plus_two(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend.commands import usage

    monkeypatch.setattr(usage, "local_zone", lambda: PLUS_TWO)


def _seed_run(
    seed_history: SeedHistory,
    when: datetime,
    attempts: Sequence[Mapping[str, Any]] = (),
    **op: Any,
) -> None:
    seed_history(
        {
            "id": history.new_operation_id(),
            "occurred_at_utc": when,
            "origin": "espanso_managed",
            "trigger_id": "-i-",
            "kind": "improve",
            "profile_id": "default",
            "outcome": "ok",
            "latency_ms": 1200.0,
            **op,
        },
        attempts,
    )


def _attempt(**changes: Any) -> dict[str, Any]:
    return {
        "provider": "openrouter",
        "requested_model": "google/gemini-3.5-flash-lite",
        "endpoint": "remote",
        "status": 200,
        "latency_ms": 900.0,
        **changes,
    }


def test_history_last_shows_a_failed_trigger_in_local_time(
    plus_two: None, monkeypatch: pytest.MonkeyPatch, fake_http: Any
) -> None:
    # The issue's "done when": after a failed trigger, `history last -n 1` shows that run with
    # its outcome and error kind, in local time.
    monkeypatch.setenv("OPENROUTER_API_KEY", "-".join(("test", "key")))
    fake_http.reply({"error": {"message": "bad key"}}, status_code=401)
    improve = ["improve", "--provider", "openrouter", "--source", "argument", "--text", "draft"]
    assert _run(*improve, "--trigger-id", "i").stdout.startswith("[promptmend: ")
    (op,) = json.loads(_run("history", "export").stdout)["operations"]
    stored = datetime.strptime(op["occurred_at_utc"], "%Y-%m-%dT%H:%M:%S.%fZ")
    local = (stored + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    result = _run("history", "last", "-n", "1")
    assert result.exit_code == 0, result.output
    header, line = result.stdout.splitlines()
    columns = ["Local", "time", "Trigger", "Outcome", "Error", "ms", "Provider", "Model"]
    assert header.split() == columns
    assert line.startswith(f"{local}  -i-      error_marker  non_2xx  ")
    model = fake_http.calls[0]["json"]["model"]
    assert line.split()[-2:] == ["openrouter", model]


def test_history_last_lists_the_newest_first(plus_two: None, seed_history: SeedHistory) -> None:
    start = datetime(2026, 11, 28, 13, 5, 7, tzinfo=UTC)
    local = _attempt(provider="ollama", requested_model="qwen3:8b", endpoint="loopback")
    for minutes in (0, 2, 1):
        _seed_run(seed_history, start + timedelta(minutes=minutes), [local])
    lines = _run("history", "last").stdout.splitlines()
    assert [line[:19] for line in lines[1:]] == [
        "2026-11-28 15:07:07",
        "2026-11-28 15:06:07",
        "2026-11-28 15:05:07",
    ]
    assert [line[:19] for line in _run("history", "last", "-n", "2").stdout.splitlines()[1:]] == [
        "2026-11-28 15:07:07",
        "2026-11-28 15:06:07",
    ]
    # A trigger's line fits 80 columns; only a long model id (the last column) goes past.
    assert all(len(line) <= 80 for line in lines)


def test_history_last_shows_runs_without_a_request_and_a_retry_s_last_request(
    plus_two: None, seed_history: SeedHistory
) -> None:
    when = datetime(2026, 11, 28, 22, 30, 0, tzinfo=UTC)
    # A persona run: no attempt.
    _seed_run(seed_history, when, trigger_id="-p-", kind="persona", profile_id=None)
    # A retry: a 503, then an answer from another model, whose run then timed out.
    _seed_run(
        seed_history,
        when + timedelta(seconds=1),
        [
            _attempt(status=503, error_kind="non_2xx"),
            _attempt(requested_model="qwen3:8b", provider="ollama", error_kind="timeout"),
        ],
        outcome="error_marker",
        latency_ms=30012.4,
    )
    # A direct call, no trigger.
    _seed_run(
        seed_history, when + timedelta(seconds=2), [_attempt()], origin="direct", trigger_id=None
    )
    header, direct, retried, persona = _run("history", "last").stdout.splitlines()
    # Past midnight locally: the local date, not the stored one.
    assert direct.split("  ")[:2] == ["2026-11-29 00:30:02", "no trigger (direct call)"]
    assert retried.split() == [
        "2026-11-29",
        "00:30:01",
        "-i-",
        "error_marker",
        "timeout",
        "30012",
        "ollama",
        "qwen3:8b",
    ]
    assert persona.split() == ["2026-11-29", "00:30:00", "-p-", "ok", "-", "1200", "-", "-"]
    # Columns line up: each value starts under its header.
    for line in (direct, retried, persona):
        assert line.index("ok" if line is not retried else "error_marker") == header.index(
            "Outcome"
        )
    data = json.loads(_run("history", "last", "--json").stdout)
    assert data["schema_version"] == 1
    assert data["time_zone"] == "UTC"
    assert data["history"]["enabled"] is True
    assert data["history"]["path"] == str(history.history_path())
    assert [run["occurred_at_utc"] for run in data["runs"]] == [
        "2026-11-28T22:30:02.000000Z",
        "2026-11-28T22:30:01.000000Z",
        "2026-11-28T22:30:00.000000Z",
    ]
    assert data["runs"][1] == {
        "occurred_at_utc": "2026-11-28T22:30:01.000000Z",
        "origin": "espanso_managed",
        "trigger_id": "-i-",
        "kind": "improve",
        "profile_id": "default",
        "outcome": "error_marker",
        "latency_ms": 30012.4,
        "attempts": 2,
        "provider": "ollama",
        "requested_model": "qwen3:8b",
        "error_kind": "timeout",
    }
    assert (data["runs"][2]["attempts"], data["runs"][2]["provider"]) == (0, None)


# Fullwidth and Arabic-Indic five are digits to str.isdigit() and \d, not to the option.
@pytest.mark.parametrize(
    "value", ["0", "1001", "-1", "ten", "", "1.5", "9" * 20, chr(0xFF15), chr(0x0665)]
)
def test_history_last_count_is_bounded(value: str) -> None:
    result = _run("history", "last", "-n", value)
    assert result.exit_code == 2
    assert "from 1 to 1000" in _plain(result.output)


# #455: --older-than took any script's digits (\d and int() do); it takes -n's rule now.
@pytest.mark.parametrize("value", [chr(0x0661) + chr(0x0662), chr(0xFF13) + "d", "-1", "d", "3dd"])
def test_history_prune_takes_ascii_digits_only(value: str, record_ops: Callable[..., None]) -> None:
    record_ops(1)
    result = _run("history", "prune", "--older-than", value, "--yes")
    assert result.exit_code == 2
    assert "must be a number of days" in _plain(result.output)
    assert len(json.loads(_run("history", "export").stdout)["operations"]) == 1


def test_history_last_takes_the_upper_bound(record_ops: Callable[..., None]) -> None:
    record_ops(2)
    assert len(json.loads(_run("history", "last", "-n", "1000", "--json").stdout)["runs"]) == 2
    assert len(json.loads(_run("history", "last", "--count", "1", "--json").stdout)["runs"]) == 1


def test_history_last_when_empty() -> None:
    result = _run("history", "last")
    assert (result.exit_code, result.stdout) == (0, "No usage recorded yet.\n")
    assert json.loads(_run("history", "last", "--json").stdout)["runs"] == []
    assert not history.history_path().exists()  # reading never creates the database


def test_history_last_when_history_is_off(
    monkeypatch: pytest.MonkeyPatch, record_ops: Callable[..., None]
) -> None:
    monkeypatch.setenv("PROMPT_HISTORY", "false")
    off = "Usage history is off (PROMPT_HISTORY=false); nothing is recorded."
    out = _run("history", "last").stdout
    assert out.startswith(off)
    assert out.endswith("No usage recorded yet.\n")
    # What was recorded before it was switched off is still on the device, and listed.
    record_ops(1)
    lines = _run("history", "last").stdout.splitlines()
    assert lines[0].startswith(off)
    assert lines[1] == "Recorded while it was on:"
    assert len(lines) == 4
    assert json.loads(_run("history", "last", "--json").stdout)["history"]["enabled"] is False


def test_history_last_on_an_unreadable_database_is_one_error_line() -> None:
    path = history.history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not a database" * 1000)
    result = _run("history", "last")
    assert result.exit_code == 1
    assert result.stderr == "error: history database is corrupt\n"


ODD_TIMES = ["?", "'9999-12-31T23:59:59.999999Z'", "'2099-06-02 00:00:00'", "2099-06-01 02:00:00"]


def test_history_last_shows_odd_rows_as_stand_ins(
    plus_two: None, record_ops: Callable[..., None]
) -> None:
    record_ops(1)
    odd_rows("-i-")
    result = _run("history", "last")
    assert result.exit_code == 0, result.output
    _, *lines = result.stdout.splitlines()
    assert [line.split("  ")[0] for line in lines[:4]] == ODD_TIMES
    assert lines[3].split()[-3:] == ["'soon'", "-", "-"]
    # The valid run is still listed, whole.
    assert lines[4].split()[-2:] == ["openrouter", "google/gemini-3.5-flash-lite"]
    data = json.loads(_run("history", "last", "--json").stdout)
    assert len(data["runs"]) == 5
    assert data["runs"][3]["latency_ms"] == "soon"


@pytest.mark.parametrize("by", history.GROUP_BY)
def test_stats_skips_odd_rows_and_says_how_many(by: str, record_ops: Callable[..., None]) -> None:
    # #455: a blob time (and a text latency) made `stats` exit 1, where `history last`
    # shows stand-ins. stats skips such a row and counts it, so its totals stay honest.
    record_ops(1)
    odd_rows("-i-")
    result = _run("stats", "--by", by)
    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    lines = result.stdout.splitlines()
    assert "2 record(s) could not be read and are not counted (edited by another tool?)." in lines
    data = json.loads(_run("stats", "--by", by, "--json").stdout)
    assert data["unreadable_operations"] == 2
    rows = data["rows"]
    if by in ("trigger", "day"):
        # The valid run and the two odd rows with a valid time and latency.
        assert sum(row["operations"] for row in rows) == 3
    else:
        assert sum(row["attempts"] for row in rows) == 1  # the odd rows made no request
    assert all(isinstance(row["last_used_utc"], str) for row in rows)


def test_stats_json_stays_json_with_an_infinite_or_negative_latency(
    record_ops: Callable[..., None],
) -> None:
    # #455 review: an inf latency printed `Infinity` (not JSON); outside 0..1e9 is unreadable.
    import sqlite3

    def no_constant(name: str) -> None:
        raise AssertionError(f"not JSON: {name}")

    record_ops(1)
    with sqlite3.connect(history.history_path()) as conn:
        for latency in (float("inf"), -5.0, float("nan")):  # SQLite stores NaN as NULL
            conn.execute(
                "INSERT INTO operations VALUES (?, '2099-06-01T00:00:00.000000Z', 'direct',"
                " '-i-', 'improve', NULL, 'ok', ?, '1.0')",
                (history.new_operation_id(), latency),
            )
    conn.close()
    result = _run("stats", "--json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout, parse_constant=no_constant)
    assert data["unreadable_operations"] == 2
    assert sum(row["operations"] for row in data["rows"]) == 2  # the valid run and the NULL


def test_stats_counts_no_unreadable_row_on_a_clean_history(record_ops: Callable[..., None]) -> None:
    record_ops(2)
    assert "could not be read" not in _run("stats").stdout
    assert json.loads(_run("stats", "--json").stdout)["unreadable_operations"] == 0


def test_history_last_never_prints_a_key_a_huge_value_or_latency(
    plus_two: None, record_ops: Callable[..., None]
) -> None:
    """A row another tool edited: an identifier that looks like a key or is longer than any
    history.py stores, and a latency no run takes, show as stand-ins (bounded, redacted);
    the real run beside them is printed exactly as before."""
    import sqlite3

    record_ops(1)
    with sqlite3.connect(history.history_path()) as conn:
        conn.execute(
            "INSERT INTO operations VALUES (?, '2099-06-01T00:00:00.000000Z', 'direct', ?,"
            " 'improve', NULL, ?, ?, '1.0')",
            (history.new_operation_id(), KEY, "x" * 1_000_000, 1e300),
        )
    conn.close()
    result = _run("history", "last")
    assert result.exit_code == 0, result.output
    assert KEY not in result.stdout
    assert len(result.stdout) < 1000
    _, odd, real = result.stdout.splitlines()
    assert odd.split()[2:5] == ["<redacted,", "73", "chars>"]
    assert "<redacted, 1000000 chars>" in odd
    assert odd.split()[-3] == "'1e+300'"  # not 301 digits
    assert real.split()[2:] == [
        "-i-",
        "ok",
        "-",
        "1000",
        "openrouter",
        "google/gemini-3.5-flash-lite",
    ]
    for latency, shown in ((-1.0, "'-1.0'"), (1e9, "1000000000"), (1e9 + 1, "'1000000001.0'")):
        with sqlite3.connect(history.history_path()) as conn:
            conn.execute(
                "UPDATE operations SET latency_ms = ? WHERE trigger_id = ?", (latency, KEY)
            )
        conn.close()
        line = _run("history", "last", "-n", "1").stdout.splitlines()[1]
        assert shown in line.split(), (latency, line)


def test_history_last_shows_the_settings_findings_as_stats_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _break("dotenv", tmp_path, monkeypatch)
    stats_err = _run("stats").stderr
    assert "warning: " in stats_err
    assert _run("history", "last").stderr == stats_err
    assert _run("history", "last", "--json").stderr == stats_err


# --- profiles -----------------------------------------------------------------------------


def test_profiles_list(monkeypatch: pytest.MonkeyPatch) -> None:
    folder = paths.user_config_dir() / "profiles"
    folder.mkdir(parents=True)
    (folder / "mine.md").write_text("mine", "utf-8")
    (folder / "general.md").write_text("x", "utf-8")
    result = _run("profiles", "list")
    assert result.exit_code == 0
    assert "  default" in result.stdout
    assert "mine: added" in result.stdout
    assert "general: shadowed" in result.stdout
    assert "default-pro" not in result.stdout  # the retired name is gone (#414)


@pytest.mark.parametrize("source", ["default", "general"])
def test_profiles_new_copies_a_built_in(source: str) -> None:
    from promptmend.prompt_builder import PROFILES, system_prompt

    args = [] if source == "default" else ["--from", source]
    result = _run("profiles", "new", "mine", *args)
    path = paths.user_config_dir() / "profiles" / "mine.md"
    assert (result.exit_code, result.stderr) == (0, "")
    assert f"Created {path}, a copy of {source}." in result.stdout
    assert "`promptmend config set PROMPT_PROFILE mine`" in result.stdout
    assert "PROMPT_LOCAL_PROFILE for local models" in result.stdout
    assert path.read_bytes() == f"{PROFILES[source]}\n".encode()
    assert system_prompt("mine", "I am me.") == system_prompt(source, "I am me.")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["default"], "default is a built-in profile"),
        (["Mine"], "'Mine' cannot be a profile name"),
        (["../mine"], "cannot be a profile name"),
        (["con"], "'con' cannot be a profile name"),
        ([""], "'' cannot be a profile name"),
        (["mine", "--from", "other"], "Choose from: default, general"),
    ],
)
def test_profiles_new_refuses_what_the_loader_would_not_take(args: list[str], message: str) -> None:
    result = _run("profiles", "new", *args)
    assert result.exit_code == common.USAGE
    assert message in result.stderr
    assert not (paths.user_config_dir() / "profiles").exists()


def test_profiles_new_never_overwrites(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import profile_service

    folder = paths.user_config_dir() / "profiles"
    folder.mkdir(parents=True)
    path = folder / "mine.md"
    path.write_text("my own", "utf-8")
    result = _run("profiles", "new", "mine")
    assert result.exit_code == common.FAILED
    assert "exists already; nothing was changed" in result.stderr
    # Nor a file another creator saves right after the look: only one of two gets the name.
    monkeypatch.setattr(profile_service, "lexists", lambda _: False)
    result = _run("profiles", "new", "mine")
    assert result.exit_code == common.FAILED
    assert "exists already; nothing was changed" in result.stderr
    assert path.read_text("utf-8") == "my own"
    assert list(folder.iterdir()) == [path]


def test_profiles_new_refuses_a_link_to_a_missing_file(tmp_path: Path) -> None:
    folder = paths.user_config_dir() / "profiles"
    folder.mkdir(parents=True)
    try:
        (folder / "mine.md").symlink_to(tmp_path / "gone.md")
    except OSError:
        pytest.skip("no symlinks here")
    result = _run("profiles", "new", "mine")
    assert result.exit_code == common.FAILED
    assert "exists already; nothing was changed" in result.stderr
    assert not (tmp_path / "gone.md").exists()


def test_profiles_new_leaves_no_partial_file(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import profile_service

    # Text that cannot be encoded fails in the write, after the file was created.
    monkeypatch.setattr(profile_service, "PROFILES", {"default": "\ud800"})
    assert _run("profiles", "new", "mine").exit_code == common.FAILED
    assert list((paths.user_config_dir() / "profiles").iterdir()) == []


# --- espanso deploy --dry-run -------------------------------------------------------------


def test_espanso_deploy_dry_run_and_no_terminal(espanso: Path, fake_run: FakeRunner) -> None:
    where = ["--espanso-dir", str(espanso), "--launcher", LAUNCHER]
    result = _run("espanso", "deploy", "--dry-run", *where)
    assert result.exit_code == 0
    assert "Dry run" in result.stdout
    assert not list((espanso / "match").iterdir())
    result = _run("espanso", "deploy", *where)
    assert result.exit_code == common.NEEDS_TERMINAL
    assert not list((espanso / "match").iterdir())


def _boom(*args: object, **kwargs: object) -> None:
    raise RuntimeError("boom")


@pytest.mark.parametrize(
    ("argv", "target", "name"),
    [
        (["status"], deploy, "plan"),
        (["deploy", "--yes"], deploy, "plan"),
        (["detach", "--yes"], deploy.Manifest, "load"),
    ],
)
def test_espanso_commands_run_under_the_guard(
    espanso: Path,
    fake_run: FakeRunner,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    target: object,
    name: str,
) -> None:
    """An unexpected failure is one `error:` line, never a traceback (#401)."""
    monkeypatch.setattr(target, name, _boom)
    where = ["--espanso-dir", str(espanso)] + (
        ["--launcher", LAUNCHER] if argv[0] != "detach" else []
    )
    result = _run("espanso", *argv, *where)
    assert result.exit_code == common.FAILED
    assert isinstance(result.exception, SystemExit)
    errors = [line for line in result.stderr.splitlines() if line.startswith("error:")]
    assert errors == ["error: unexpected RuntimeError: boom"]
    assert "Traceback" not in result.output
    assert not list((espanso / "match").iterdir())
    assert _changes(fake_run.calls) == []


@pytest.mark.parametrize("kind", [ValueError, RuntimeError])
def test_guard_redacts_a_key_in_the_message(
    kind: type[Exception], capsys: pytest.CaptureFixture[str]
) -> None:
    """Expected and unexpected errors are redacted like a trigger marker (#401)."""

    @common.guard
    def command() -> None:
        raise kind(f"the value {KEY} is not valid")

    with pytest.raises(typer.Exit) as raised:
        command()
    assert raised.value.exit_code == common.FAILED
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "is not valid" in err
    assert KEY not in err
    assert KEY[:16] not in err


# A management command's error keeps what the user needs to find the file: an email address in
# a cloud-drive path, a folder named like a label. Only secrets are hidden (#401).
def test_guard_keeps_an_email_and_a_label_in_a_path(capsys: pytest.CaptureFixture[str]) -> None:
    path = "/Users/jane/Library/CloudStorage/GoogleDrive-jane.doe@example.com/CONFIDENTIAL/x.yml"

    @common.guard
    def command() -> None:
        raise PermissionError(13, "Permission denied", path)

    with pytest.raises(typer.Exit):
        command()
    assert capsys.readouterr().err == f"error: [Errno 13] Permission denied: '{path}'\n"


# The interface words and redacts an error as the guard does.
def test_interface_error_message_matches_the_guard() -> None:
    from promptmend.tui.base import error_message

    assert error_message(ValueError(f"the value {KEY} is not valid")) == (
        f"error: the value <redacted, {len(KEY)} chars> is not valid"
    )
    unexpected = error_message(RuntimeError(f"bad {KEY}"))
    assert unexpected.startswith("error: unexpected RuntimeError: bad <redacted")
    assert KEY not in unexpected
    assert error_message(settings_service.ServiceError("PROMPTMEND_ENV is set")) == (
        "error: PROMPTMEND_ENV is set"
    )


@pytest.mark.parametrize(("usage", "code"), [(True, common.USAGE), (False, common.FAILED)])
def test_guard_keeps_a_service_error_as_written(
    capsys: pytest.CaptureFixture[str], usage: bool, code: int
) -> None:
    @common.guard
    def command() -> None:
        raise settings_service.ServiceError(f"PROMPTMEND_ENV is set ({LAUNCHER})", usage=usage)

    with pytest.raises(typer.Exit) as raised:
        command()
    assert raised.value.exit_code == code
    assert capsys.readouterr().err == f"error: PROMPTMEND_ENV is set ({LAUNCHER})\n"


# --- setup --------------------------------------------------------------------------------


def _setup(espanso: Path, *args: str, input: str | None = None) -> Result:
    return _run("setup", "--espanso-dir", str(espanso), "--launcher", LAUNCHER, *args, input=input)


def test_setup_non_interactive_end_to_end(saved: Path, espanso: Path, fake_run: FakeRunner) -> None:
    """CI acceptance: config written, deploy in dry run, the real improve against the stub."""
    result = _setup(espanso, "--non-interactive", "--api-key-stdin", input=f"{KEY}\n")
    assert result.exit_code == 0, result.output
    assert (saved / "config.toml").is_file()
    assert f"  Saved in {saved / 'config.toml'}" in result.stdout
    assert KEY in (saved / "secrets.toml").read_text("utf-8")
    assert KEY not in result.output
    assert "Dry run: nothing was written." in result.stdout
    assert not list((espanso / "match").iterdir())
    assert "ok: -i- (openrouter): passed: improve reached the stub" in result.stdout
    assert "Usage history is on" in result.stdout
    assert "config set PROMPT_HISTORY false" in result.stdout
    assert _changes(fake_run.calls) == []  # no restart, nothing deployed
    # The stub improve is a health check, not usage: nothing is recorded (#116).
    assert json.loads(_run("history", "export").stdout)["operations"] == []


# With a choice to save or none, setup creates the file behind a config.toml link again: it
# warns once that the earlier settings are gone (#527), and a first run without a link does not.
@pytest.mark.parametrize("choice", [(), ("--use", "local", "--output", "clipboard")])
def test_setup_says_config_toml_was_created_again(
    saved: Path, espanso: Path, fake_run: FakeRunner, tmp_path: Path, choice: tuple[str, ...]
) -> None:
    args = ("--non-interactive", "--no-smoke-test", *choice)
    saved.mkdir(parents=True)
    try:
        (saved / "config.toml").symlink_to(tmp_path / "gone.toml")
    except OSError:  # Windows without the symlink privilege
        pytest.skip("cannot create symlinks here")
    warning = "warning: config.toml was missing and was created again"
    assert _setup(espanso, *args).stderr.count(warning) == 1
    assert (tmp_path / "gone.toml").is_file()

    (saved / "config.toml").unlink()
    assert warning not in _setup(espanso, *args).stderr


@pytest.mark.parametrize("variable", ["  ", "another-key"])
def test_setup_names_a_variable_over_the_key_it_saved(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", variable)
    result = _setup(espanso, "--non-interactive", "--api-key-stdin", input=f"{KEY}\n")
    assert result.exit_code == 0, result.output
    assert "OPENROUTER_API_KEY saved in the secrets file." in result.stdout
    assert (
        "  to do: the environment variable OPENROUTER_API_KEY is set and overrides the saved value"
    ) in result.stdout
    assert "another-key" not in result.output


def test_setup_needs_a_terminal_or_non_interactive(espanso: Path) -> None:
    result = _setup(espanso)
    assert result.exit_code == common.NEEDS_TERMINAL
    assert "--non-interactive" in result.stderr
    # The wizard needs stdout too: piped, it is refused, never asked line by line (#244).
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(common, "stdin_is_tty", lambda: True)
        result = _setup(espanso, "--use", "local")
    assert result.exit_code == common.NEEDS_TERMINAL


def test_setup_deploy_applies(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(smoke, "run", lambda p: smoke.SmokeResult(True, smoke.REPLY, 1, "ok"))
    result = _setup(espanso, "--non-interactive", "--deploy", "--provider", "ollama")
    assert result.exit_code == 0, result.output
    assert len(list((espanso / "match").iterdir())) == 3
    assert _changes(fake_run.calls) == [["espanso", "restart"]]
    # Deprecated (#390): still saved for one release, with a note that no trigger reads it.
    assert 'PROMPT_PROVIDER = "ollama"' in (saved / "config.toml").read_text("utf-8")
    note = setup_guide.PROVIDER_DEPRECATED
    assert f"  {note}" in result.stdout
    # The note's facts, so an emptied or reworded constant fails here.
    assert note.startswith("--provider is deprecated and 0.30.0 removes it")
    assert "no trigger reads it" in note
    assert "--use cloud|local|both" in note


def test_setup_does_not_list_an_espanso_it_cannot_judge(
    saved: Path, espanso: Path, fake_run: FakeRunner
) -> None:
    silent = deploy.CommandFailure(found=True, timed_out=True)
    fake_run.answers |= {"espanso path config": "/e", "espanso status": silent}
    result = _setup(espanso, "--non-interactive", "--deploy", "--no-smoke-test")
    assert result.exit_code == 0, result.output
    assert "  Espanso: cannot tell whether Espanso runs: `espanso status` timed out" in (
        result.stdout
    )
    assert "to do: Espanso" not in result.stdout


@pytest.mark.usefixtures("ollama_models")
@pytest.mark.parametrize(
    ("answers", "line"),
    [
        (
            {
                "espanso path config": "/e",
                "espanso status": deploy.CommandFailure(found=True, returncode=1),
            },
            "to do: Espanso: not running: `espanso start`",
        ),
        ({}, "to do: Espanso: not found: install it from https://espanso.org/install/"),
        ({"espanso path config": "/e", "espanso status": "espanso is running"}, None),
    ],
)
def test_setup_names_an_espanso_that_does_not_run(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    answers: dict[str, str | deploy.CommandFailure],
    line: str | None,
) -> None:
    """With the match files deployed, setup is not finished while no trigger can run (#482)."""
    fake_run.answers |= answers
    args = ("--non-interactive", "--use", "local", "--deploy", "--no-smoke-test")
    result = _setup(espanso, *args)
    assert result.exit_code == 0, result.output
    if line is None:
        assert "  Espanso: running\n" in result.stdout
        assert "Setup finished. Try it:" in result.stdout
    else:
        assert line in result.stdout
        assert "Setup finished with 1 thing(s) still to do" in result.stdout


def test_setup_help_marks_provider_deprecated_and_names_use() -> None:
    out = " ".join(_plain(_run("setup", "--help").stdout).split())
    assert "--provider" in out
    assert "Deprecated, removed in 0.30.0 (use --use): saves PROMPT_PROVIDER" in (out)
    assert "which no trigger reads" in out
    assert "--use" in out
    assert (
        "Which triggers you use: cloud, local, both (local saves PROMPT_LOCAL_ONLY=true; "
        "cloud and both remove it)" in out
    )


# --profile is PROMPT_LOCAL_PROFILE whenever the answer in force is local, --use's or the saved
# one (#404 review); the help says so.
def test_setup_help_names_the_profile_setting() -> None:
    out = " ".join(_plain(_run("setup", "--help").stdout).split())
    assert (
        "PROMPT_PROFILE, or PROMPT_LOCAL_PROFILE when the answer (--use, else the saved one) "
        "is local" in out
    )


def test_setup_profile_follows_the_saved_answer(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    args = ("--non-interactive", "--no-deploy", "--no-smoke-test")
    assert _setup(espanso, *args, "--use", "local").exit_code == 0
    result = _setup(espanso, *args, "--profile", "default")
    assert result.exit_code == 0, result.output
    assert "PROMPT_LOCAL_PROFILE=default saved in " in result.stdout
    settings = settings_service.load_layers()[1]
    assert (settings.profile, settings.local_profile) == ("default", "default")


# After cloud or both the line names the profile the local triggers keep (PROMPT_LOCAL_PROFILE),
# with their names from the match files (#404 review).
@pytest.mark.parametrize("use", ["cloud", "both"])
def test_setup_names_the_local_triggers_profile(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str], use: str
) -> None:
    args = ("--non-interactive", "--no-deploy", "--no-smoke-test")
    result = _setup(espanso, *args, "--use", use, "--profile", "general")
    assert result.exit_code == 0, result.output
    assert (
        f"  Triggers: {use}; profile: general; -il- and -ilm-: general (PROMPT_LOCAL_PROFILE); "
        "output: paste"
    ) in result.stdout
    assert _run("config", "set", "PROMPT_LOCAL_PROFILE", "default").exit_code == 0
    result = _setup(espanso, *args, "--use", use)
    assert "-il- and -ilm-: default (PROMPT_LOCAL_PROFILE)" in result.stdout


# A held empty PROMPT_LOCAL_PROFILE stays empty when --profile names what it resolves to
# (PROMPT_PROFILE's value); another profile is saved (#404 review).
def test_setup_keeps_an_empty_local_profile_for_its_own_value(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    args = ("--non-interactive", "--no-deploy", "--no-smoke-test", "--use", "local")
    assert _run("config", "set", "PROMPT_LOCAL_PROFILE", "").exit_code == 0
    result = _setup(espanso, *args, "--profile", "default")
    assert result.exit_code == 0, result.output
    assert "PROMPT_LOCAL_PROFILE=" not in result.stdout
    assert config_store.read_settings().values["PROMPT_LOCAL_PROFILE"] == ""
    result = _setup(espanso, *args, "--profile", "general")
    assert "PROMPT_LOCAL_PROFILE removed from " in result.stdout


def test_setup_smoke_failure_exits_1(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(smoke, "run", lambda p: smoke.SmokeResult(False, "", 0, "[pw: down]"))
    result = _setup(espanso, "--non-interactive")
    assert result.exit_code == 1
    assert "smoke test failed" in result.stderr


# --plain is hidden since #405 and still accepted: the same run as --non-interactive.
def test_setup_plain_is_hidden_and_still_works(espanso: Path, fake_run: FakeRunner) -> None:
    assert "--plain" not in _plain(_run("setup", "--help").stdout)
    plain = _setup(espanso, "--plain", "--no-smoke-test")
    assert plain.exit_code == 0, plain.output
    same = _setup(espanso, "--non-interactive", "--no-smoke-test")
    assert (plain.stdout, plain.stderr) == (same.stdout, same.stderr)


def test_setup_in_legacy_mode_writes_no_settings(
    espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(smoke, "run", lambda p: smoke.SmokeResult(True, smoke.REPLY, 1, "ok"))
    result = _setup(espanso, "--non-interactive")
    assert result.exit_code == 0, result.output
    assert "PROMPTMEND_ENV is set" in result.stdout
    assert not paths.settings_file().exists()


@pytest.mark.parametrize("option", ["--provider", "--use", "--output"])
def test_setup_rejects_a_bad_choice(espanso: Path, option: str) -> None:
    result = _setup(espanso, "--non-interactive", option, "nope")
    assert result.exit_code == 2
    assert f"{option} must be one of" in re.sub(r"\x1b\[[0-9;]*m", "", result.output)


# --- the smoke test -----------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["openrouter", "anthropic", "ollama", "lmstudio"])
def test_smoke_runs_the_real_improve_against_the_stub(provider: str) -> None:
    result = smoke.run(provider)
    assert result.ok, result.message
    assert result.requests == 1


def test_smoke_env_points_every_provider_at_the_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    seen: dict[str, str] = {}

    def fake(argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, bytes]:
        seen.update(env)
        return 0, smoke.REPLY.encode()

    result = smoke.run("openrouter", runner=fake)
    assert not result.ok  # the fake never reached the stub
    assert KEY not in seen.values()
    for name in (
        "OPENROUTER_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "OLLAMA_BASE_URL",
        "LMSTUDIO_BASE_URL",
    ):
        assert seen[name].startswith("http://127.0.0.1:")
    assert seen["PROMPT_HISTORY"] == "false"


def _history_rows() -> str:
    out = io.StringIO()
    HistoryStore(history.history_path()).export(out)
    return out.getvalue()


def test_smoke_and_setup_add_no_history_row(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#116: a real smoke run reaches the stub but never the real (per-test) history."""
    monkeypatch.setenv("PROMPT_HISTORY", "true")

    def recorded(argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, bytes]:
        return smoke.run_cli(argv, {**env, "PROMPT_HISTORY": "true"})

    # The same run with the history forced on is recorded, so the checks below are not vacuous.
    assert smoke.run("ollama", runner=recorded).ok
    store = HistoryStore(history.history_path())
    before = _history_rows()
    data = json.loads(before)
    assert [(op["origin"], op["kind"], op["outcome"]) for op in data["operations"]] == [
        ("direct", "improve", "ok")
    ]
    assert [(a["provider"], a["endpoint"]) for a in data["attempts"]] == [("ollama", "loopback")]

    assert smoke.run("ollama").ok
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert result.exit_code == 0, result.output
    assert "ok: -il- (ollama): passed: improve reached the stub" in result.stdout
    assert store.health().operations == 1
    assert _history_rows() == before


@pytest.mark.parametrize(
    "argv",
    [
        [KEY],
        ["doctor", KEY],
        ["secrets", "set", "OPENROUTER_API_KEY", KEY],
        ["config", "set", "PROMPT_PROFILE", "general", KEY],
        ["config", "unset", KEY],
        ["stats", "--by", KEY],
        ["history", "prune", "--older-than", KEY],
        ["history", "last", "-n", KEY],
        ["config", KEY],
        ["improve", KEY],
    ],
    ids=[
        "command",
        "doctor",
        "secrets-set",
        "config-set",
        "config-unset",
        "stats",
        "prune",
        "last",
        "group",
        "improve",
    ],
)
def test_usage_errors_never_repeat_a_key(argv: list[str]) -> None:
    result = _run(*argv)
    assert result.exit_code == 2
    assert KEY not in result.output
    assert "<redacted" in result.output


def test_a_key_under_a_setting_name_is_never_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_MODEL", KEY)
    show = _run("config", "show")
    assert KEY not in show.output
    assert "<set>" in show.stdout
    get = _run("config", "get", "OPENROUTER_MODEL")
    assert get.exit_code == 1
    assert KEY not in get.output


def test_prune_sooner_than_retention_asks(tty: None, record_ops: Callable[..., None]) -> None:
    record_ops()
    assert _run("history", "prune", "--older-than", "0", input="n\n").exit_code == 1
    assert len(json.loads(_run("history", "export").stdout)["operations"]) == 2


def test_prune_sooner_than_retention_needs_yes_without_terminal(
    record_ops: Callable[..., None],
) -> None:
    record_ops()
    assert _run("history", "prune", "--older-than", "0").exit_code == common.NEEDS_TERMINAL
    assert "Deleted 2" in _run("history", "prune", "--older-than", "0", "--yes").stdout


def test_stdin_at_a_terminal_asks_hidden(
    saved: Path, tty: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts = []

    def getpass(prompt: str) -> str:
        prompts.append(prompt)
        return KEY

    monkeypatch.setattr(common, "_getpass", getpass)
    assert _run("secrets", "set", "OPENROUTER_API_KEY", "--stdin").exit_code == 0
    assert prompts
    assert KEY in (saved / "secrets.toml").read_text("utf-8")


def test_stdin_drops_a_byte_order_mark(saved: Path) -> None:
    result = _run("secrets", "set", "OPENROUTER_API_KEY", "--stdin", input=f"\ufeff{KEY}\r\n")
    assert result.exit_code == 0, result.output
    from promptmend import config_store

    assert config_store.saved_secret_names() == ("OPENROUTER_API_KEY",)
    assert f'"{KEY}"' in (saved / "secrets.toml").read_text("utf-8")


def test_doctor_data_keys_are_stable_when_a_check_fails(
    clipboard: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deploy, "run_command", FakeRunner())

    def broken(settings: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(doctor, "_profiles_check", broken)
    monkeypatch.setattr(doctor, "_history_checks", broken)
    data = json.loads(_doctor("--json").stdout)
    for check_id, check in data["checks"].items():
        assert tuple(check["data"]) == doctor.DATA_KEYS[check_id]
    assert data["checks"]["profiles"]["status"] == "fail"
    assert data["checks"]["profiles"]["data"] == dict.fromkeys(doctor.DATA_KEYS["profiles"])


# --- setup, step by step ------------------------------------------------------------------


@pytest.fixture
def smoke_ok(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls = []

    def fake(provider: str) -> smoke.SmokeResult:
        calls.append(provider)
        return smoke.SmokeResult(True, smoke.REPLY, 1, "ok")

    monkeypatch.setattr(smoke, "run", fake)
    return calls


def test_setup_clipboard_output_passes_the_test_and_leaves_the_clipboard(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_in_process: list[str]
) -> None:
    result = _setup(
        espanso, "--non-interactive", "--use", "cloud", "--output", "clipboard", "--no-deploy"
    )
    assert result.exit_code == 0, result.output
    assert "ok: -i- (openrouter): passed" in result.stdout
    assert smoke_in_process == []


def test_setup_keeps_what_config_toml_holds_whatever_the_shell_says(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An option not given keeps config.toml's value: a shell variable is never written into
    it, nor a saved value removed, and the line says what the shell changes."""
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text('PROMPT_OUTPUT = "clipboard"\n', "utf-8")
    monkeypatch.setenv("PROMPT_OUTPUT", "paste")
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--no-smoke-test")
    assert result.exit_code == 0, result.output
    assert "  Unchanged." in result.stdout
    assert "removed from" not in result.stdout
    assert (saved / "config.toml").read_text("utf-8") == 'PROMPT_OUTPUT = "clipboard"\n'
    assert (
        "Triggers: cloud; profile: default (the environment variable PROMPT_PROFILE overrides "
        "it wherever it is set: general); -il- and -ilm-: general (PROMPT_LOCAL_PROFILE); "
        "output: clipboard (the environment variable "
        "PROMPT_OUTPUT overrides it wherever it is set: paste)" in " ".join(result.stdout.split())
    )


def test_setup_ends_with_the_persona_while_none_is_set(saved: Path, espanso: Path) -> None:
    args = ("--non-interactive", "--use", "cloud", "--no-deploy", "--no-smoke-test")
    hint = "  Optional: your role can open each golden-template rewrite: "
    for key in (None, KEY):  # with a key still to do, then finished
        if key:
            config_store.save_secret("OPENROUTER_API_KEY", key)
        result = _setup(espanso, *args)
        assert result.exit_code == 0, result.output
        assert ("Setup finished. Try it:" in result.stdout) is bool(key)
        assert result.stdout.splitlines()[-2].startswith(hint)
    config_store.save_settings(config_store.read_settings(), {"PROMPT_PERSONA": "I am a tester."})
    assert hint not in _setup(espanso, *args).stdout


@pytest.mark.usefixtures("ollama_models")
def test_setup_next_step_follows_config_toml_not_the_shell(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text('PROMPT_OUTPUT = "clipboard"\n', "utf-8")
    monkeypatch.setenv("PROMPT_OUTPUT", "paste")
    result = _setup(
        espanso, "--non-interactive", "--use", "local", "--no-deploy", "--no-smoke-test"
    )
    assert result.exit_code == 0, result.output
    assert "Setup finished. Try it:" in result.stdout
    assert "type -il- " in result.stdout
    assert "The rewrite then waits on the clipboard" in result.stdout


def test_setup_local_only_in_the_shell_alone_is_not_set(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Espanso's -i- still sends drafts: the answer read back is cloud, and the shell's
    value is a to-do."""
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--no-smoke-test")
    out = " ".join(result.stdout.split())
    assert "Triggers: cloud;" in out
    assert "is set" not in out.split("API keys")[0]
    assert (
        "to do: cloud, but the environment variable PROMPT_LOCAL_ONLY overrides the saved "
        "value, so the cloud triggers refuse wherever it is set: remove it from the "
        "environment" in out
    )
    assert "No key needed" not in out
    assert "OPENROUTER_API_KEY" in out
    assert "Setup finished." not in out
    assert "PROMPT_LOCAL_ONLY" not in config_store.read_settings().table


def test_setup_local_note_is_set_only_when_config_toml_holds_it(
    saved: Path, espanso: Path, fake_run: FakeRunner
) -> None:
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "config.toml").write_text("PROMPT_LOCAL_ONLY = true\n", "utf-8")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--no-smoke-test")
    out = " ".join(result.stdout.split())
    assert "Triggers: local;" in out
    assert "PROMPT_LOCAL_ONLY=true is set: -i-" in out
    assert "`--use cloud` or `--use both` turns it off again." in out


def test_setup_in_legacy_mode_says_to_remove_what_only_the_file_can_turn_off(
    espanso: Path, fake_run: FakeRunner
) -> None:
    legacy = os.environ["PROMPTMEND_ENV"]
    Path(legacy).write_text("PROMPT_LOCAL_ONLY=true\n", "utf-8")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--no-smoke-test")
    out = " ".join(result.stdout.split())
    assert "PROMPT_LOCAL_ONLY=true is set: -i-" in out
    assert f"Remove it from {legacy} to turn it off." in out
    assert "turns it off again" not in out
    result = _setup(
        espanso, "--non-interactive", "--use", "cloud", "--no-deploy", "--no-smoke-test"
    )
    assert f"to do: remove PROMPT_LOCAL_ONLY from {legacy}" in " ".join(result.stdout.split())


def test_setup_local_provider_takes_no_key(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    for args in (("--use", "local"), ("--provider", "ollama")):
        result = _setup(espanso, "--non-interactive", *args, "--api-key-stdin", input=f"{KEY}\n")
        assert result.exit_code == 1
        assert f"--api-key-stdin was given, but {args[1]} takes no key" in result.stderr
        assert not (saved / "secrets.toml").exists()
    # The test follows the answer (local, still saved), never PROMPT_PROVIDER.
    assert smoke_ok == ["ollama", "ollama"]


# --- setup: cloud or local, and the output (#390) -----------------------------------------


def test_setup_provider_on_a_terminal_opens_the_wizard_and_saves_nothing(
    saved: Path, espanso: Path, tty: None, monkeypatch: pytest.MonkeyPatch, fake_run: FakeRunner
) -> None:
    """Deprecated but still accepted for one release: on a terminal it opens the wizard, which
    names it on Welcome and never saves it; a local provider only preselects Local."""
    from promptmend.commands import ui as ui_cmd
    from promptmend.tui.setup_wizard import SetupOptions

    monkeypatch.setattr(common, "stdout_is_tty", lambda: True)
    opened: list[SetupOptions] = []
    monkeypatch.setattr(ui_cmd, "open_setup", opened.append)
    assert _setup(espanso, "--provider", "ollama").exit_code == 0
    assert _setup(espanso, "--provider", "anthropic").exit_code == 0
    assert _setup(espanso, "--provider", "lmstudio", "--use", "cloud").exit_code == 0
    assert [(o.provider, o.use) for o in opened] == [
        ("ollama", "local"),
        ("anthropic", "cloud"),
        ("lmstudio", "cloud"),
    ]
    assert not (saved / "config.toml").exists()


def test_setup_use_local_saves_although_the_shell_says_true(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Espanso does not start from the shell: config.toml must hold the answer."""
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert result.exit_code == 0, result.output
    assert config_store.read_settings().table.get("PROMPT_LOCAL_ONLY") is True
    assert "the environment variable PROMPT_LOCAL_ONLY is set and overrides" in result.stdout


@pytest.mark.usefixtures("ollama_models")
def test_setup_use_local_with_the_shell_saying_false_says_so(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "false")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert result.exit_code == 0, result.output
    assert config_store.read_settings().table.get("PROMPT_LOCAL_ONLY") is True
    assert (
        "to do: local, but the environment variable PROMPT_LOCAL_ONLY overrides the saved "
        "value, so the cloud triggers still send drafts off this computer wherever it is set"
        in result.stdout
    )
    # The keys follow the answer: the cloud key is neither needed nor left to do.
    assert "OPENROUTER_API_KEY" not in result.stdout
    assert "No key needed: PROMPT_LOCAL_ONLY=true refuses" in result.stdout
    assert "Setup finished with 1 thing(s) still to do" in result.stdout


def test_setup_use_cloud_removes_a_saved_local_only_the_shell_hides(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_store.save_settings(config_store.read_settings(), {"PROMPT_LOCAL_ONLY": "true"})
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "false")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "cloud")
    assert result.exit_code == 0, result.output
    assert "PROMPT_LOCAL_ONLY" not in config_store.read_settings().table
    assert "PROMPT_LOCAL_ONLY removed from " in result.stdout


@pytest.mark.parametrize(
    "env",
    [{"OLLAMA_BASE_URL": "https://ollama.example.com"}, {"OLLAMA_MODEL": "gpt-oss:120b-cloud"}],
)
def test_setup_local_tests_a_trigger_that_stays_local(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert result.exit_code == 0, result.output
    assert smoke_ok == ["lmstudio"]
    assert "ok: -ilm- (lmstudio): passed" in result.stdout
    assert "-ilm- needs LM Studio (no answer at LMSTUDIO_BASE_URL)" in result.stdout


def test_setup_local_with_no_local_trigger_runs_nothing(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.example.com")
    monkeypatch.setenv("LMSTUDIO_BASE_URL", "https://lm.example.com/v1")
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert result.exit_code == 0, result.output
    assert smoke_ok == []
    assert f"to do: local: not run: {setup_guide.NO_LOCAL_TRIGGER}" in result.stdout
    assert "ok:" not in result.stdout


@pytest.mark.usefixtures("ollama_models")
def test_setup_next_step_follows_the_answer_and_the_output(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", KEY)
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert "Setup finished. Try it: copy a rough draft, click into any text field, type -il- " in (
        result.stdout
    )
    result = _setup(
        espanso, "--non-interactive", "--no-deploy", "--use", "cloud", "--output", "clipboard"
    )
    assert "type -i- and wait without typing. The rewrite then waits on the clipboard" in (
        result.stdout
    )


def test_setup_next_step_names_the_local_trigger_whose_server_answers(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def get(url: str) -> httpx.Response:
        if url.endswith("/api/tags"):
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"data": [{"id": "a-model"}]})

    monkeypatch.setattr(local_probe, "_get", get)
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert "Setup finished. Try it: " in result.stdout
    assert "type -ilm- " in result.stdout


def test_setup_names_a_missing_local_model(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    ollama_models: list[str],
) -> None:
    ollama_models.clear()
    args = ("--non-interactive", "--no-deploy", "--use")
    result = _setup(espanso, *args, "local")
    assert result.exit_code == 0, result.output
    assert (
        "to do: Local model: -il- needs a model that Ollama does not have: `ollama pull qwen3:8b`"
    ) in result.stdout
    assert "Setup finished with 1 thing(s) still to do" in result.stdout
    assert "Local model" not in _setup(espanso, *args, "cloud").stdout


def test_setup_local_note_says_what_is_true(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--use", "local")
    assert "  Local saves PROMPT_LOCAL_ONLY=true: " in result.stdout
    # A re-run that asks nothing: it is set, not saved again.
    result = _setup(espanso, "--non-interactive", "--no-deploy")
    assert "  PROMPT_LOCAL_ONLY=true is set: " in result.stdout
    assert "Local saves" not in result.stdout


def test_setup_use_local_refuses_the_cloud_triggers(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--use", "local")
    assert result.exit_code == 0, result.output
    assert (
        "  Triggers: local; profile: general (PROMPT_LOCAL_PROFILE); output: paste"
    ) in result.stdout
    # What local does is said, with the triggers from the match files.
    assert "-i-, -iok-, -ip- and -if- then paste a refusal instead of sending" in result.stdout
    assert "PROMPT_LOCAL_ONLY=true saved in " in result.stdout
    assert settings_service.load_layers()[1].local_only
    assert "No key needed: PROMPT_LOCAL_ONLY=true refuses" in result.stdout
    assert "OPENROUTER_API_KEY is not set" not in result.stdout
    assert smoke_ok == ["ollama"]
    assert "ok: -il- (ollama): passed" in result.stdout
    # A re-run without --use keeps the answer: nothing about PROMPT_LOCAL_ONLY changes.
    result = _setup(espanso, "--non-interactive")
    assert "  Triggers: local;" in result.stdout
    assert settings_service.load_layers()[1].local_only
    assert smoke_ok == ["ollama", "ollama"]


# --profile is PROMPT_LOCAL_PROFILE after local, PROMPT_PROFILE after cloud or both (#404); a
# default is never pinned, and no --profile changes nothing.
def test_setup_profile_follows_the_answer(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    toml = saved / "config.toml"
    args = ("--non-interactive", "--no-deploy", "--no-smoke-test")
    result = _setup(espanso, *args, "--use", "local", "--profile", "default")
    assert result.exit_code == 0, result.output
    assert "PROMPT_LOCAL_PROFILE=default saved in " in result.stdout
    assert "profile: default (PROMPT_LOCAL_PROFILE)" in result.stdout
    held = toml.read_text("utf-8")
    assert 'PROMPT_LOCAL_PROFILE = "default"' in held
    assert "PROMPT_PROFILE" not in held.replace("PROMPT_LOCAL_PROFILE", "")
    # No --profile: the saved local profile stays, nothing is written.
    result = _setup(espanso, *args)
    assert "profile: default (PROMPT_LOCAL_PROFILE)" in result.stdout
    assert toml.read_text("utf-8") == held
    # Its default is removed, not pinned.
    result = _setup(espanso, *args, "--use", "local", "--profile", "general")
    assert "PROMPT_LOCAL_PROFILE removed from " in result.stdout
    assert "PROMPT_LOCAL_PROFILE" not in toml.read_text("utf-8")
    for use in ("cloud", "both"):
        result = _setup(espanso, *args, "--use", use, "--profile", "general")
        assert result.exit_code == 0, result.output
        assert "profile: general; -il- and -ilm-: general (PROMPT_LOCAL_PROFILE); " in (
            result.stdout
        )
        settings = settings_service.load_layers()[1]
        assert (settings.profile, settings.local_profile) == ("general", "general")
        assert _setup(espanso, *args, "--use", use, "--profile", "default").exit_code == 0
        assert "PROMPT_PROFILE" not in toml.read_text("utf-8")


# An empty PROMPT_LOCAL_PROFILE (PROMPT_PROFILE then applies) is kept and shown as the
# profile it gives; an unknown --profile after local is refused as after cloud.
def test_setup_keeps_an_empty_local_profile(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    args = ("--non-interactive", "--no-deploy", "--no-smoke-test")
    assert _run("config", "set", "PROMPT_LOCAL_PROFILE", "").exit_code == 0
    result = _setup(espanso, *args, "--use", "local")
    assert result.exit_code == 0, result.output
    assert "profile: default (PROMPT_LOCAL_PROFILE)" in result.stdout
    assert "PROMPT_LOCAL_PROFILE" in (saved / "config.toml").read_text("utf-8")
    assert settings_service.load_layers()[1].local_profile == ""
    refused = _setup(espanso, *args, "--use", "local", "--profile", "nosuch")
    assert refused.exit_code == 2
    assert "Unknown profile: 'nosuch'" in _plain(refused.output)


def test_setup_use_cloud_after_local_removes_local_only(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    assert _setup(espanso, "--non-interactive", "--use", "local").exit_code == 0
    result = _setup(espanso, "--non-interactive", "--use", "cloud")
    assert result.exit_code == 0, result.output
    assert "PROMPT_LOCAL_ONLY removed from " in result.stdout
    assert "PROMPT_LOCAL_ONLY" not in (saved / "config.toml").read_text("utf-8")
    assert not settings_service.load_layers()[1].local_only
    assert "OPENROUTER_API_KEY: not set; needed by -i-" in result.stdout
    assert smoke_ok == ["ollama", "openrouter"]
    assert "ok: -i- (openrouter): passed" in result.stdout


def test_setup_use_both_runs_both_paths_and_reads_the_openrouter_key(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--use", "both", "--api-key-stdin", input=KEY)
    assert result.exit_code == 0, result.output
    assert smoke_ok == ["openrouter", "ollama"]
    assert settings_service.load_layers()[0].entries["OPENROUTER_API_KEY"].value == KEY
    assert KEY not in result.output


def test_setup_both_paths_fail_alone(
    saved: Path, espanso: Path, fake_run: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        smoke, "run", lambda p: smoke.SmokeResult(p == "ollama", "", 1, f"{p} said so")
    )
    result = _setup(espanso, "--non-interactive", "--use", "both", "--no-deploy")
    assert result.exit_code == 1
    assert "-i- (openrouter): failed: openrouter said so" in (result.stderr)
    assert "ok: -il- (ollama): passed: ollama said so" in result.stdout


def test_setup_output_clipboard_and_back(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--output", "clipboard", "--no-smoke-test")
    assert result.exit_code == 0, result.output
    assert "PROMPT_OUTPUT=clipboard saved in " in result.stdout
    assert "Unchanged." not in result.stdout
    assert settings_service.load_layers()[1].output == "clipboard"
    result = _setup(espanso, "--non-interactive", "--output", "paste", "--no-smoke-test")
    assert "PROMPT_OUTPUT removed from " in result.stdout
    assert "PROMPT_OUTPUT" not in (saved / "config.toml").read_text("utf-8")


def test_setup_in_legacy_mode_saves_neither_new_choice(
    espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--use", "local", "--output", "clipboard")
    assert result.exit_code == 0, result.output
    # Nothing can be saved here: the note says what to add, never that setup saves it.
    assert "Local saves" not in result.stdout
    assert "Local needs PROMPT_LOCAL_ONLY=true, which this setup cannot save: add it to " in (
        result.stdout
    )
    legacy = os.environ["PROMPTMEND_ENV"]
    assert (
        f"to do: add PROMPT_LOCAL_ONLY=true to {legacy}; add PROMPT_OUTPUT=clipboard to {legacy}"
        in result.stdout
    )
    # Not needed once it is set, which it is not yet.
    assert "No key needed once PROMPT_LOCAL_ONLY=true is set: " in result.stdout
    assert not paths.settings_file().exists()
    settings = settings_service.load_layers()[1]
    assert (settings.local_only, settings.output) == (False, "paste")
    # The test still follows the answer.
    assert smoke_ok == ["ollama"]


def test_setup_key_from_stdin_in_legacy_mode_is_refused(
    espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--api-key-stdin", input=f"{KEY}\n")
    assert result.exit_code == 1
    assert "the key was not saved" in result.stderr


def test_setup_refuses_a_malformed_key(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--api-key-stdin", input="two words\n")
    assert result.exit_code == 1
    assert "one line of visible characters" in result.stderr
    assert not (saved / "secrets.toml").exists()


def test_setup_reports_a_set_key_without_showing_it(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    config_store_secret(saved)
    result = _setup(espanso, "--non-interactive")
    assert result.exit_code == 0
    assert "OPENROUTER_API_KEY is set (from" in result.stdout
    assert KEY not in result.output


def test_setup_deploys_then_finds_the_files_in_sync(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    args = ("--provider", "ollama", "--profile", "general")
    result = _setup(espanso, "--non-interactive", "--deploy", *args)
    assert result.exit_code == 0, result.output
    assert len(list((espanso / "match").iterdir())) == 3
    # A second run finds nothing to deploy.
    result = _setup(espanso, "--non-interactive")
    assert "Every match file is in sync." in result.stdout


def test_setup_forgets_gone_entries_without_asking(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str], tmp_path: Path
) -> None:
    """Every file in sync and only gone entries on record: nothing to write, so no question,
    no dry run and no "later" step; the entries are forgotten and the files left as they are."""
    deploy.apply(deploy.plan(espanso, LAUNCHER, deploy.Manifest.load()))
    old = tmp_path / "old-espanso"
    (old / "match").mkdir(parents=True)
    deploy.apply(deploy.plan(old, LAUNCHER, deploy.Manifest.load()))
    shutil.rmtree(old)
    before = {p: p.read_bytes() for p in (espanso / "match").iterdir()}
    result = _setup(espanso, "--non-interactive")
    assert result.exit_code == 0, result.output
    assert "Every match file is in sync." in result.stdout
    assert "(already gone)" in result.stdout
    assert "Dry run" not in result.stdout
    assert "deploy the match files" not in result.stdout
    assert _changes(fake_run.calls) == []
    assert {p: p.read_bytes() for p in (espanso / "match").iterdir()} == before
    assert all(Path(t).parent.parent == espanso for t in deploy.Manifest.load().entries)


def test_setup_deploy_keeps_an_edited_file(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    target = espanso / "match" / "prompts-llm.yml"
    target.write_text("# mine\n", "utf-8")
    result = _setup(espanso, "--non-interactive", "--deploy")
    assert result.exit_code == 0, result.output
    assert target.read_text("utf-8") == "# mine\n"
    assert "files you edited were kept" in result.stdout


def test_setup_deploy_keeps_an_edit_saved_since_its_plan(
    saved: Path,
    espanso: Path,
    fake_run: FakeRunner,
    smoke_ok: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = espanso / "match" / "prompts-llm.yml"
    apply = deploy.apply

    def late(plan: deploy.Plan) -> deploy.Outcome:
        target.write_text("# mine\n", "utf-8")
        return apply(plan)

    monkeypatch.setattr(deploy, "apply", late)
    result = _setup(espanso, "--non-interactive", "--deploy")
    assert result.exit_code == 1
    assert "failed: the match files or the deploy record changed" in result.stderr
    assert [p.name for p in target.parent.iterdir()] == [target.name]
    assert target.read_text("utf-8") == "# mine\n"


def test_setup_deploy_error_fails_the_step(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _run(
        "setup", "--non-interactive", "--espanso-dir", str(espanso), "--launcher", '/a"b/pw'
    )
    assert result.exit_code == 1
    assert "deploy failed" in result.stderr


def test_setup_no_deploy_and_no_smoke(
    saved: Path, espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--no-deploy", "--no-smoke-test")
    assert result.exit_code == 0
    assert "Skipped (--no-deploy)." in result.stdout
    assert "Skipped (--no-smoke-test)." in result.stdout
    assert smoke_ok == []


def test_setup_option_errors(
    saved: Path, espanso: Path, tty: None, monkeypatch: pytest.MonkeyPatch, fake_run: FakeRunner
) -> None:
    from promptmend.commands import ui as ui_cmd

    monkeypatch.setattr(common, "stdout_is_tty", lambda: True)
    opened: list[object] = []
    monkeypatch.setattr(ui_cmd, "open_setup", opened.append)
    assert _setup(espanso, "--api-key-stdin").exit_code == 2
    # On a terminal too, a bad choice is refused before the wizard opens.
    for option, value in (("--provider", "nope"), ("--use", "nope"), ("--output", "nope")):
        assert _setup(espanso, option, value).exit_code == 2
    assert _setup(espanso, "--profile", "nosuch").exit_code == 2
    assert opened == []
    assert _setup(espanso, "--non-interactive", "--profile", "nosuch").exit_code == 2
    # PROMPT_PROVIDER is no longer setup's business: a bad one does not stop it (doctor says).
    monkeypatch.setenv("PROMPT_PROVIDER", "nope")
    assert _setup(espanso, "--non-interactive", "--no-smoke-test").exit_code == 0


def test_setup_in_legacy_mode_lists_what_to_set(
    espanso: Path, fake_run: FakeRunner, smoke_ok: list[str]
) -> None:
    result = _setup(espanso, "--non-interactive", "--provider", "ollama")
    assert result.exit_code == 0
    assert f"to do: add PROMPT_PROVIDER=ollama to {os.environ['PROMPTMEND_ENV']}" in result.stdout


def test_smoke_reports_a_cli_that_cannot_start() -> None:
    def broken(argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, bytes]:
        raise OSError("no python")

    result = smoke.run("openrouter", runner=broken)
    assert not result.ok
    assert "could not run the CLI" in result.message


# --- odds and ends ------------------------------------------------------------------------


def test_stats_shows_estimated_unknown_and_local_costs(
    monkeypatch: pytest.MonkeyPatch, seed_history: SeedHistory
) -> None:
    for attempt in (
        {"provider": "ollama", "requested_model": "qwen3:8b", "cost_state": "not_applicable"},
        {"provider": "anthropic", "requested_model": "claude-sonnet-5"},
    ):
        op = {
            "id": history.new_operation_id(),
            "origin": "direct",
            "kind": "improve",
            "outcome": "ok",
        }
        seed_history(op, [{"endpoint": "remote", "status": 200, **attempt}])
    out = _run("stats", "--by", "provider").stdout
    assert "1 local (no cost)" in out
    assert "1 attempt(s) with an unknown cost" in out
    estimated: dict[str, Any] = {"estimated": {"USD": Decimal("0.5")}, "reported": {}}
    row = history.StatsRow("x", 1, 1, "2026-10-05T00:00:00.000000Z", None, None, {}, **estimated)
    from promptmend.commands import usage

    assert "estimated 0.5 USD" in " ".join(usage._row_text(row))


def test_stats_when_history_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_HISTORY", "false")
    assert "Usage history is off" in _run("stats").stdout


def test_an_unexpected_error_is_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend.commands import usage

    def broken(settings: Any) -> None:
        raise RuntimeError("kaput")

    monkeypatch.setattr(usage, "store", broken)
    result = _run("stats")
    assert result.exit_code == 1
    assert result.stderr == "error: unexpected RuntimeError: kaput\n"


def test_terminal_probes_survive_a_closed_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    class Closed:
        def isatty(self) -> None:
            raise ValueError("I/O operation on closed file")

    monkeypatch.setattr("sys.stdin", Closed())
    monkeypatch.setattr("sys.stdout", Closed())
    assert common.stdin_is_tty() is False
    assert common.stdout_is_tty() is False


def test_getpass_is_hidden_input(monkeypatch: pytest.MonkeyPatch) -> None:
    import getpass

    monkeypatch.setattr(getpass, "getpass", lambda prompt: f"typed for {prompt}")
    assert common._getpass("KEY: ") == "typed for KEY: "


def test_secrets_set_empty_hidden_input(
    saved: Path, tty: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common, "_getpass", lambda prompt: " ")
    result = _run("secrets", "set", "OPENROUTER_API_KEY")
    assert result.exit_code == 1
    assert "no value entered" in result.stderr


def test_config_show_quotes_an_unprintable_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", "a\tb")
    assert "PROMPT_EXTRA_PATTERNS            'a\\tb'" in _run("config", "show").stdout


def test_config_set_warns_when_the_environment_wins(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMPT_PROFILE", "default")
    result = _run("config", "set", "PROMPT_PROFILE", "general")
    assert result.exit_code == 0
    assert "environment variable PROMPT_PROFILE is set" in result.stderr


def test_config_unset_of_an_unsaved_setting(saved: Path) -> None:
    result = _run("config", "unset", "PROMPT_PROFILE")
    assert result.exit_code == 0
    assert "nothing to do" in result.stdout
    assert not (saved / "config.toml").exists()


def test_secrets_remove_says_where_a_key_still_comes_from(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_store_secret(saved)
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    result = _run("secrets", "remove", "OPENROUTER_API_KEY", "--yes")
    assert result.exit_code == 0
    assert "still set, from environment" in result.stdout
    assert KEY not in result.output
    assert "nothing to do" in _run("secrets", "remove", "OPENROUTER_API_KEY").stdout


# config set saves a persona the gate's patterns match (exit 0) and warns on stderr with the
# finding names only, as validate would (#29 follow-up). The same exemptions apply.
def test_config_set_warns_about_a_flagged_persona(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = "jane.doe" + "@" + "example.com"
    result = _run("config", "set", "PROMPT_PERSONA", f"I am an analyst, mail {address}.")
    assert result.exit_code == 0, result.output
    assert "PROMPT_PERSONA saved in" in result.stdout
    assert (
        "warning: PROMPT_PERSONA matches the data-protection patterns: email; it is sent "
        "unscanned with every cloud call"
    ) in result.stderr
    assert address not in result.output
    assert address in (saved / "config.toml").read_text("utf-8")
    # A setting that makes the persona go out warns as well (the interface sets these).
    assert _run("config", "set", "PROMPT_PROFILE", "general").stderr == ""
    assert "PROMPT_PERSONA matches" in _run("config", "set", "PROMPT_PROFILE", "default").stderr
    assert _run("config", "set", "PROMPT_TIMEOUT_SECONDS", "30").stderr == ""
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")  # nothing leaves the machine
    result = _run("config", "set", "PROMPT_PERSONA", f"I am an analyst, mail {address}.")
    assert result.exit_code == 0
    assert result.stderr == ""
    monkeypatch.delenv("PROMPT_LOCAL_ONLY")
    assert _run("config", "set", "PROMPT_PERSONA", "I am a data engineer.").stderr == ""


# An empty value set on purpose reads "(empty)" in config show; one left at an empty default
# stays blank, and config get prints the raw value for scripts.
def test_config_show_marks_an_empty_value(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run("config", "set", "PROMPT_TEMPERATURE", "").exit_code == 0
    monkeypatch.setenv("OPENROUTER_PRO_MAX_TOKENS", "")
    lines = _run("config", "show").stdout.splitlines()
    for name in ("PROMPT_TEMPERATURE", "OPENROUTER_PRO_MAX_TOKENS"):
        line = next(x for x in lines if x.startswith(f"{name} "))
        assert line.split()[1:2] == ["(empty)"], line
    line = next(x for x in lines if x.startswith("OPENROUTER_ENDPOINT "))
    assert "(empty)" not in line
    assert _run("config", "get", "PROMPT_TEMPERATURE").stdout == "\n"
