"""Saved settings: config.toml and the secrets file (#84).

Every file lives under tmp_path: conftest points HOME, XDG_CONFIG_HOME, APPDATA and the
editable-install root there, and these tests unset PROMPTMEND_ENV only through
``saved_mode``.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from promptmend import config, config_files, config_store, paths, winacl
from promptmend.cli import app
from promptmend.config import ConfigLayers, Finding, Settings, env_names, secret_names
from promptmend.config_files import FileSecretStore, SecretStoreError
from promptmend.config_store import (
    ConfigStoreError,
    ReadOnlyConfigError,
    StaleEditError,
)
from promptmend.prompt_builder import PERSONA_PLACEHOLDER

if TYPE_CHECKING:
    from conftest import FakeHttp, StubProvider

REPO = Path(__file__).resolve().parents[1]
runner = CliRunner()

# Built at runtime so secret scanners never see a key-shaped literal in the source, and named
# without "secret" so CodeQL does not read the fixture files written below as clear-text storage.
OPENROUTER_VALUE = "-".join(["sk", "or", "v1", "5e17e1" * 10])
ANTHROPIC_VALUE = "-".join(["sk", "ant", "api03", "c0ffee" * 10])


@pytest.fixture
def saved_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Leave legacy mode (PROMPTMEND_ENV unset); returns the per-test user config dir."""
    monkeypatch.delenv("PROMPTMEND_ENV")
    directory = paths.user_config_dir(os.environ)
    assert tmp_path in directory.parents
    directory.mkdir(parents=True)
    return directory


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The editable-install checkout (conftest points _PROJECT_ROOT at it)."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text("")
    return root


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _tree(*roots: Path, skip: Path) -> dict[str, bytes]:
    """Every file under ``roots`` (outside ``skip``) with its bytes."""
    return {
        str(p): p.read_bytes()
        for root in roots
        for p in sorted(root.rglob("*"))
        if p.is_file() and skip not in p.parents
    }


# --- reading config.toml and secrets.toml --------------------------------------------------


# Precedence: default < config.toml < secrets file < real environment.
def test_saved_layers_precedence(saved_mode: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(
        saved_mode / "config.toml",
        'config_version = 1\nOPENROUTER_MODEL = "x/saved"\nOLLAMA_THINK = true\n'
        'OPENROUTER_MAX_TOKENS = 900\nPROMPT_TEMPERATURE = 0.5\nOLLAMA_MODEL = "saved"\n',
    )
    FileSecretStore(saved_mode / "secrets.toml").set("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    monkeypatch.setenv("OLLAMA_MODEL", "from-env")

    layers = ConfigLayers.resolve()
    settings = layers.settings()

    assert [layer.source for layer in layers.layers] == [
        "default",
        f"file:{saved_mode / 'config.toml'}",
        f"file:{saved_mode / 'secrets.toml'}",
        "env",
    ]
    assert settings.openrouter_model == "x/saved"
    assert settings.ollama_think is True
    assert (settings.openrouter_max_tokens, settings.temperature) == (900, 0.5)
    assert settings.openrouter_api_key == OPENROUTER_VALUE
    assert settings.ollama_model == "from-env"
    assert layers.entries["OLLAMA_MODEL"].shadows == (f"file:{saved_mode / 'config.toml'}",)


# Outside legacy mode no .env is read, with config.toml or without (#275): neither the
# checkout's nor one in the user config folder. No mode reports one.
@pytest.mark.parametrize("saved", [True, False], ids=["config.toml", "no-config.toml"])
def test_no_dotenv_is_read_outside_legacy_mode(
    saved_mode: Path, project: Path, saved: bool
) -> None:
    if saved:
        _write(saved_mode / "config.toml", 'OPENROUTER_MODEL = "x/saved"\n')
    _write(project / ".env", "OPENROUTER_MODEL=x/old\nOLLAMA_MODEL=old\n")
    _write(saved_mode / ".env", "OPENROUTER_MODEL=x/older\nOLLAMA_MODEL=older\n")

    settings = Settings.load()
    assert settings.openrouter_model == ("x/saved" if saved else Settings().openrouter_model)
    assert settings.ollama_model == Settings().ollama_model
    repair = ConfigLayers.resolve(strict=False)
    assert repair.findings == ()
    assert not any(layer.source.endswith(".env") for layer in repair.layers)


# Legacy mode: the PROMPTMEND_ENV file alone, exactly as before.
def test_legacy_mode_ignores_saved_files(tmp_path: Path) -> None:
    directory = paths.user_config_dir(os.environ)
    _write(directory / "config.toml", 'OLLAMA_MODEL = "saved"\n')
    FileSecretStore(directory / "secrets.toml").set("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    _write(tmp_path / ".env", "OLLAMA_MODEL=legacy\n")

    layers = ConfigLayers.resolve()

    assert layers.settings().ollama_model == "legacy"
    assert layers.settings().openrouter_api_key == ""
    assert [layer.source for layer in layers.layers] == [
        "default",
        f"file:{tmp_path / '.env'}",
        "env",
    ]


# A broken config.toml fails closed (strict raises with the position only, no content); the
# .env does not step in. Repair mode reports it and falls back to the defaults.
def test_invalid_toml_fails_closed(saved_mode: Path, project: Path) -> None:
    _write(
        saved_mode / "config.toml",
        f'OPENROUTER_MODEL = "x\nOPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n',
    )
    _write(project / ".env", "OPENROUTER_MODEL=x/env\n")

    with pytest.raises(ValueError, match=r"config.toml is not valid TOML \(at line 1") as exc:
        ConfigLayers.resolve()
    assert OPENROUTER_VALUE not in str(exc.value)
    repair = ConfigLayers.resolve(strict=False)
    assert repair.settings().openrouter_model == "google/gemini-3.5-flash-lite"
    assert "not valid TOML" in repair.findings[0].message


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("OLLAMA_THINK = 1\n", "OLLAMA_THINK must be true or false"),
        ("OLLAMA_MODEL = [1]\n", "OLLAMA_MODEL in config.toml must be text, a number"),
        ("config_version = 'one'\n", "config_version in config.toml must be a whole number"),
        ("config_version = true\n", "config_version in config.toml must be a whole number"),
    ],
    ids=["bad-value", "array", "text-version", "bool-version"],
)
def test_invalid_toml_values_raise(saved_mode: Path, text: str, error: str) -> None:
    _write(saved_mode / "config.toml", text)
    with pytest.raises(ValueError, match=error):
        ConfigLayers.resolve()
    assert ConfigLayers.resolve(strict=False).findings


# Unknown keys and a newer config_version are read but noted in repair mode only; a secret
# in config.toml is used, and repair mode says to move it.
def test_toml_notes(saved_mode: Path) -> None:
    _write(
        saved_mode / "config.toml",
        'config_version = 9\nFOO = 1\nOLLAMA_MODEL = "m"\n'
        f'OPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n',
    )
    assert ConfigLayers.resolve().findings == ()
    repair = ConfigLayers.resolve(strict=False)
    messages = " | ".join(f.message for f in repair.findings)
    assert "config_version 9, newer than this version reads (1)" in messages
    assert "'FOO' in config.toml is not a setting" in messages
    assert (
        "OPENROUTER_API_KEY in config.toml is a secret; clear it with `promptmend config unset "
        "OPENROUTER_API_KEY` and save the key with `promptmend secrets set OPENROUTER_API_KEY`"
    ) in messages
    assert OPENROUTER_VALUE not in messages
    assert repair.settings().ollama_model == "m"


# A removed setting (PROMPT_UI_INTRO, #245; skipped without a word until #414) is any
# unknown name now. The triggers (strict mode) ignore it in every layer; repair mode (doctor,
# `config validate`) names it, with the file, only in config.toml, where the user can delete
# the line. A .env and the environment give only env_names() keys, so it is never read there.
def test_a_removed_setting_is_ignored_by_the_triggers(
    saved_mode: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_provider: StubProvider
) -> None:
    assert "PROMPT_UI_INTRO" not in env_names()
    saved = _write(saved_mode / "config.toml", 'PROMPT_UI_INTRO = false\nOLLAMA_MODEL = "m"\n')
    note = f"file:{saved}", "'PROMPT_UI_INTRO' in config.toml is not a setting; it was ignored"
    for environ in ({}, {"PROMPT_UI_INTRO": "maybe"}):  # the real environment adds nothing
        for key, value in environ.items():
            monkeypatch.setenv(key, value)
        strict = ConfigLayers.resolve()
        assert (strict.findings, strict.settings().ollama_model) == ((), "m")
        repair = ConfigLayers.resolve(strict=False)
        assert [(f.source, f.message) for f in repair.findings] == [note]
        result = runner.invoke(app, ["improve", "--source", "argument", "--text", "draft"])
        assert (result.exit_code, result.stdout, result.stderr) == (0, "improved", "")
    monkeypatch.setenv("PROMPTMEND_ENV", str(_write(tmp_path / ".env", "PROMPT_UI_INTRO=no\n")))
    assert ConfigLayers.resolve().findings == ()
    assert ConfigLayers.resolve(strict=False).findings == ()
    result = runner.invoke(app, ["improve", "--source", "argument", "--text", "draft"])
    assert (result.exit_code, result.stdout, result.stderr) == (0, "improved", "")


# The secrets file only contributes secrets; anything else in it is ignored.
def test_secret_store_holds_only_secrets(saved_mode: Path) -> None:
    _write(
        saved_mode / "secrets.toml",
        f'OLLAMA_MODEL = "x"\nOPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n',
    )
    settings = Settings.load()
    assert (settings.ollama_model, settings.openrouter_api_key) == ("qwen3:8b", OPENROUTER_VALUE)
    repair = ConfigLayers.resolve(strict=False)
    assert "'OLLAMA_MODEL' is not a secret setting" in repair.findings[0].message


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_exposed_secrets_file_is_reported(saved_mode: Path) -> None:
    path = _write(saved_mode / "secrets.toml", f'OPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n')
    path.chmod(0o644)
    repair = ConfigLayers.resolve(strict=False)
    assert "can be read by other users" in repair.findings[0].message
    assert ConfigLayers.resolve().findings == ()


# --- fail closed ---------------------------------------------------------------------------


# An invalid config makes improve print its marker without building a provider; persona still
# prints a persona that an unrelated bad value does not affect (#32).
def test_invalid_config_fails_closed_in_cli(saved_mode: Path, stub_provider: StubProvider) -> None:
    _write(saved_mode / "config.toml", "OPENROUTER_MAX_TOKENS = 0\n")
    result = runner.invoke(app, ["improve", "--source", "argument", "--text", "draft"])
    assert result.exit_code == 0
    assert result.stdout == (
        "[promptmend: OPENROUTER_MAX_TOKENS must be a whole number above 0, got '0']"
    )
    assert stub_provider.built == []
    _write(saved_mode / "config.toml", 'PROMPT_PERSONA = "I am x."\nOLLAMA_THINK = "y"\n')
    assert runner.invoke(app, ["persona"]).stdout == "I am x."
    _write(saved_mode / "config.toml", 'PROMPT_PERSONA = "I am x."\nOLLAMA_THINK = \n')
    assert runner.invoke(app, ["persona"]).stdout == PERSONA_PLACEHOLDER


# A secrets backend that fails (a future keyring) fails the call: the marker, no provider and no
# fallback to a plaintext file.
def test_store_error_never_falls_back(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch, stub_provider: StubProvider
) -> None:
    class Broken:
        source = "keyring:test"

        def read(self) -> None:
            raise SecretStoreError("keyring is locked")

        def set(self, name: str, value: str) -> None:
            raise SecretStoreError("keyring is locked")

        def delete(self, name: str) -> None:
            raise SecretStoreError("keyring is locked")

    monkeypatch.setattr(config_files, "secret_store", lambda _directory: Broken())
    result = runner.invoke(app, ["improve", "--source", "argument", "--text", "draft"])
    assert result.stdout == "[promptmend: keyring is locked]"
    assert stub_provider.built == []
    with pytest.raises(SecretStoreError):
        config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert not list(saved_mode.rglob("*"))


# The trigger path never imports the TOML writer, even with saved files present.
def test_trigger_path_does_not_import_writer(saved_mode: Path, tmp_path: Path) -> None:
    _write(saved_mode / "config.toml", 'OLLAMA_MODEL = "m"\n')
    FileSecretStore(saved_mode / "secrets.toml").set("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    code = (
        "import sys, promptmend.cli as cli; cli.Settings.load(); "
        "print(sorted({'tomli_w', 'tomlkit', 'keyring'} & sys.modules.keys()))"
    )
    env = {k: v for k, v in os.environ.items() if k != "PROMPTMEND_ENV"}
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"


# --- saving config.toml --------------------------------------------------------------------


def test_save_settings_round_trip(saved_mode: Path) -> None:
    snapshot = config_store.read_settings()
    assert (snapshot.data, snapshot.values) == (None, {})

    saved = config_store.save_settings(
        snapshot,
        {"OPENROUTER_MODEL": "x/m", "OLLAMA_THINK": "TRUE", "PROMPT_TIMEOUT_SECONDS": "12"},
    )

    text = (saved_mode / "config.toml").read_text("utf-8")
    assert text.startswith("config_version = 1\n")
    assert "OLLAMA_THINK = true\n" in text
    assert "PROMPT_TIMEOUT_SECONDS = 12.0\n" in text
    assert saved.values["OPENROUTER_MODEL"] == "x/m"
    settings = Settings.load()
    assert (settings.openrouter_model, settings.ollama_think, settings.timeout) == (
        "x/m",
        True,
        12.0,
    )
    # None removes a setting (its default applies again); unknown keys survive a rewrite.
    _write(saved.path, saved.path.read_text("utf-8") + "FUTURE_KEY = 'kept'\n")
    saved = config_store.save_settings(config_store.read_settings(), {"OLLAMA_THINK": None})
    assert "OLLAMA_THINK" not in saved.table
    assert saved.table["FUTURE_KEY"] == "kept"
    assert [p.name for p in saved_mode.iterdir()] == ["config.toml"]  # no temp file left


# An empty value is saved as "" (PROMPT_TEMPERATURE: omit the temperature), never taken for
# None, which removes the setting so its default applies again.
def test_save_settings_empty_value(saved_mode: Path) -> None:
    saved = config_store.save_settings(config_store.read_settings(), {"PROMPT_TEMPERATURE": ""})
    assert saved.table["PROMPT_TEMPERATURE"] == ""
    assert Settings.load().temperature is None
    saved = config_store.save_settings(saved, {"PROMPT_TEMPERATURE": None})
    assert "PROMPT_TEMPERATURE" not in saved.table
    assert Settings.load().temperature == 0.2


# A representative valid value, different from the default where one exists, for every
# setting config.toml may hold. A new setting fails test_round_trip_covers_every_setting
# until it is listed here.
_ROUND_TRIP = {
    "PROMPT_PROVIDER": "ollama",
    "PROMPT_PROFILE": "general",
    "PROMPT_PERSONA": "Data engineer at a bank",
    "PROMPT_OUTPUT": "clipboard",
    "PROMPT_TIMEOUT_SECONDS": "45",
    "PROMPT_TEMPERATURE": "0.5",
    "OLLAMA_BASE_URL": "http://127.0.0.1:11500",
    "OLLAMA_MODEL": "llama3:8b",
    "OLLAMA_THINK": "true",
    "OLLAMA_NUM_CTX": "8192",
    "OPENROUTER_BASE_URL": "https://openrouter.example.com/api/v1",
    "OPENROUTER_MODEL": "openai/gpt-6-luna",
    "OPENROUTER_MAX_TOKENS": "1200",
    "OPENROUTER_ENDPOINT": "openai",
    "OPENROUTER_REASONING_EFFORT": "low",
    "OPENROUTER_ALLOW_FALLBACKS": "false",
    "OPENROUTER_DATA_COLLECTION": "deny",
    "OPENROUTER_PRO_MODEL": "google/gemini-3.5-flash-lite",
    "OPENROUTER_PRO_ENDPOINT": "google-ai-studio",
    "OPENROUTER_PRO_REASONING_EFFORT": "high",
    "OPENROUTER_PRO_MAX_TOKENS": "3000",
    "PROMPT_PRO_TIMEOUT_SECONDS": "90",
    "PROMPT_PRO_PROVIDER": "openai",
    "PROMPT_PRO_PROFILE": "general",
    "PROMPT_LOCAL_PROFILE": "default",
    "PROMPT_PROFILE_OVERRIDES": "general,default",
    "LMSTUDIO_BASE_URL": "http://127.0.0.1:1300/v1",
    "LMSTUDIO_MODEL": "qwen3-8b",
    "ANTHROPIC_BASE_URL": "https://anthropic.example.com",
    "ANTHROPIC_MODEL": "claude-opus-5",
    "ANTHROPIC_MAX_TOKENS": "1800",
    "ANTHROPIC_REASONING_EFFORT": "xhigh",
    "ANTHROPIC_TEMPERATURE": "0.3",
    "OPENAI_BASE_URL": "https://openai.example.com/v1",
    "OPENAI_MODEL": "gpt-6",
    "OPENAI_MAX_TOKENS": "1600",
    "OPENAI_REASONING_EFFORT": "medium",
    "OPENAI_TEMPERATURE": "0.7",
    "PROMPT_GATE_OVERRIDE": "true",
    "PROMPT_LOCAL_ONLY": "true",
    "PROMPT_GATE_LOCAL": "true",
    "PROMPT_EXTRA_PATTERNS": r"project[- ]falcon;CUST-\d{6}",
    "PROMPT_GATE_PACKS": "",
    "PROMPT_HISTORY": "false",
    "PROMPT_HISTORY_RETENTION_DAYS": "30",
    "PROMPT_UPDATE_CHECK": "false",
}
_ATTRS = {f.metadata["env"]: f for f in config.setting_fields()}


def test_round_trip_covers_every_setting() -> None:
    assert set(_ROUND_TRIP) == set(env_names()) - set(secret_names())


# Every setting `config set` (and the interface's Settings pane, the same save_setting())
# saves reads back in strict mode, as the triggers load it, to the value its parser gives.
# A list setting is saved as text: an array in config.toml failed every trigger (#231).
@pytest.mark.parametrize(
    ("name", "raw"),
    [
        *_ROUND_TRIP.items(),
        ("PROMPT_GATE_PACKS", "vn"),
        ("PROMPT_GATE_PACKS", " VN, vn "),
        ("PROMPT_PROFILE_OVERRIDES", "default"),
        ("PROMPT_PROFILE_OVERRIDES", ""),
        ("PROMPT_PRO_PROVIDER", "anthropic"),
        ("PROMPT_PRO_PROVIDER", " OpenRouter "),
        ("PROMPT_PRO_PROVIDER", ""),
    ],
)
def test_saved_setting_round_trips(saved_mode: Path, name: str, raw: str) -> None:
    from promptmend.settings_service import save_setting

    field_ = _ATTRS[name]
    expected = config.parse_setting(name, field_.metadata["parse"], raw)
    save_setting(name, raw)
    assert config_files.scalar_text(config_store.read_settings().table[name]) is not None
    assert getattr(Settings.load(), field_.name) == expected
    assert getattr(ConfigLayers.resolve(strict=True).settings(), field_.name) == expected


# A list setting saved as an array of text by 0.26.0 or earlier (#231) loads in strict mode,
# as the triggers read it, `config get` shows it as text, and it keeps loading after another
# setting is saved.
@pytest.mark.parametrize(
    ("toml", "attr", "expected"),
    [
        (
            'PROMPT_PROFILE_OVERRIDES = ["general", "default"]\n',
            "profile_overrides",
            ("general", "default"),
        ),
        ("PROMPT_PROFILE_OVERRIDES = []\n", "profile_overrides", ()),
        ('PROMPT_GATE_PACKS = ["vn"]\n', "gate_packs", ("vn",)),
        ("PROMPT_GATE_PACKS = []\n", "gate_packs", ()),
    ],
)
def test_array_saved_before_loads(
    saved_mode: Path, toml: str, attr: str, expected: tuple[str, ...]
) -> None:
    _write(saved_mode / "config.toml", toml)
    assert getattr(ConfigLayers.resolve(strict=True).settings(), attr) == expected
    assert getattr(Settings.load(), attr) == expected
    name = toml.split(" =")[0]
    assert config_store.read_settings().values[name] == ",".join(expected)
    config_store.save_settings(config_store.read_settings(), {"OLLAMA_MODEL": "m"})
    assert getattr(ConfigLayers.resolve(strict=True).settings(), attr) == expected


# Any other array stays refused: one for a scalar setting, or a list setting's array holding
# anything but text.
@pytest.mark.parametrize(
    "toml",
    [
        'OLLAMA_MODEL = ["a"]\n',
        'PROMPT_PROVIDER = ["ollama"]\n',
        "PROMPT_GATE_PACKS = [1]\n",
        'PROMPT_PROFILE_OVERRIDES = ["general", true]\n',
    ],
)
def test_other_arrays_stay_refused(saved_mode: Path, toml: str) -> None:
    _write(saved_mode / "config.toml", toml)
    with pytest.raises(ValueError, match="must be text, a number or true/false"):
        Settings.load()


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"OPENROUTER_API_KEY": OPENROUTER_VALUE}, "OPENROUTER_API_KEY is a secret"),
        ({"OLLAMA_THINK": "1"}, "OLLAMA_THINK must be true or false"),
        ({"NOT_A_SETTING": "x"}, "'NOT_A_SETTING' is not a setting"),
        ({"OPENROUTER_MAX_TOKENS": OPENROUTER_VALUE}, "redacted"),
    ],
    ids=["secret", "bad-bool", "unknown", "secret-as-value"],
)
def test_save_settings_validates_first(
    saved_mode: Path, changes: dict[str, str], error: str
) -> None:
    with pytest.raises(ValueError, match=error) as exc:
        config_store.save_settings(config_store.read_settings(), changes)
    assert OPENROUTER_VALUE not in str(exc.value)
    assert not (saved_mode / "config.toml").exists()


# A name that is no setting can only be removed, and only when the file holds it (a setting a
# release removed, #414); config_version is never removed.
def test_save_settings_removes_only_an_unknown_name_the_file_holds(saved_mode: Path) -> None:
    saved_mode.mkdir(parents=True, exist_ok=True)
    toml = saved_mode / "config.toml"
    text = 'config_version = 1\nPROMPT_UI_INTRO = false\nOLLAMA_MODEL = "m"\n'
    toml.write_text(text, "utf-8")
    refused: dict[str, str | None] = {
        "NOT_THERE": None,
        config_files.VERSION_KEY: None,
        "PROMPT_UI_INTRO": "true",
    }
    for name, raw in refused.items():
        with pytest.raises(ValueError, match="is not a setting"):
            config_store.save_settings(config_store.read_settings(), {name: raw})
        assert toml.read_text("utf-8") == text
    saved = config_store.save_settings(config_store.read_settings(), {"PROMPT_UI_INTRO": None})
    assert saved.table == {"config_version": 1, "OLLAMA_MODEL": "m"}


# One wording for "a secret never goes in config.toml" (#408): save_settings() and `config
# set|unset` (settings_service) give the same text.
def test_a_secret_is_refused_in_one_wording(saved_mode: Path) -> None:
    from promptmend import settings_service

    assert config_store.secret_refusal("OLLAMA_MODEL", "set") is None
    removal = config_store.secret_refusal("OPENROUTER_API_KEY", "remove")
    assert removal is not None
    assert "`promptmend secrets remove OPENROUTER_API_KEY`" in removal
    with pytest.raises(ValueError, match="is a secret: remove it") as raised:
        config_store.save_settings(config_store.read_settings(), {"OPENROUTER_API_KEY": None})
    assert str(raised.value) == removal
    with pytest.raises(settings_service.ServiceError) as refused:
        settings_service.unset_setting("OPENROUTER_API_KEY")
    assert (str(refused.value), refused.value.usage) == (removal, True)


# settings_service.check_setting(): `config set`'s checks, which the Settings dialog shows.
def test_check_setting(saved_mode: Path) -> None:
    from promptmend import settings_service

    settings_service.check_setting("OLLAMA_THINK", "true")
    with pytest.raises(settings_service.ServiceError, match="is a secret") as secret:
        settings_service.check_setting("OPENROUTER_API_KEY", "x")
    assert secret.value.usage
    with pytest.raises(settings_service.ServiceError) as keyish:
        settings_service.check_setting("OLLAMA_MODEL", OPENROUTER_VALUE)
    assert (str(keyish.value), keyish.value.usage) == (settings_service.KEY_LIKE, True)
    with pytest.raises(ValueError, match="OLLAMA_THINK must be true or false"):
        settings_service.check_setting("OLLAMA_THINK", "1")
    with pytest.raises(ValueError, match="'NOT_A_SETTING' is not a setting"):
        settings_service.check_setting("NOT_A_SETTING", "x")
    for name in ("OPENROUTER_MODEL", "OPENROUTER_PRO_MODEL"):
        with pytest.raises(settings_service.ServiceError, match="takes the model alone") as pinned:
            settings_service.check_setting(name, "google/gemini-3.8-flash@google-ai-studio")
        assert name.replace("MODEL", "ENDPOINT") in str(pinned.value)
        assert pinned.value.usage
        settings_service.check_setting(name, "@preset/mine")
        settings_service.check_setting(name, "openai/gpt-4@preset/mine")
    settings_service.check_setting("OLLAMA_MODEL", "qwen@sha256:12")
    assert not (saved_mode / "config.toml").exists()


# A concurrent edit is refused and reported by setting name, never by value.
def test_concurrent_edit_is_refused_with_diff(saved_mode: Path) -> None:
    path = _write(saved_mode / "config.toml", 'OLLAMA_MODEL = "a"\nLMSTUDIO_MODEL = "b"\n')
    snapshot = config_store.read_settings()
    _write(path, 'OLLAMA_MODEL = "changed"\nLMSTUDIO_MODEL = "b"\nPROMPT_PROFILE = "general"\n')
    edited = path.read_bytes()

    with pytest.raises(StaleEditError) as exc:
        config_store.save_settings(snapshot, {"OPENROUTER_MODEL": "x/m"})

    assert exc.value.changed == ("OLLAMA_MODEL", "PROMPT_PROFILE")
    assert "changed since it was read (OLLAMA_MODEL, PROMPT_PROFILE)" in str(exc.value)
    assert "general" not in str(exc.value)
    assert path.read_bytes() == edited
    snapshot = config_store.read_settings()
    _write(path, edited.decode() + "# a comment\n")
    with pytest.raises(StaleEditError, match="comments or layout only") as exc:
        config_store.save_settings(snapshot, {"OPENROUTER_MODEL": "x/m"})
    assert exc.value.changed == ()


# A newer config_version is read-only; a secret already in config.toml blocks a rewrite.
def test_save_settings_refusals(saved_mode: Path) -> None:
    path = _write(saved_mode / "config.toml", "config_version = 2\n")
    with pytest.raises(ReadOnlyConfigError, match="unknown config_version"):
        config_store.save_settings(config_store.read_settings(), {"OLLAMA_MODEL": "m"})
    _write(path, f'OPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n')
    with pytest.raises(ConfigStoreError, match=r"OPENROUTER_API_KEY in config\.toml is a secret"):
        config_store.save_settings(config_store.read_settings(), {"OLLAMA_MODEL": "m"})
    # Removing it is the one change allowed, alone or with others (#454).
    removed = {"OPENROUTER_API_KEY": None, "OLLAMA_MODEL": "m"}
    saved = config_store.save_settings(config_store.read_settings(), removed)
    assert saved.table == {"config_version": 1, "OLLAMA_MODEL": "m"}
    assert OPENROUTER_VALUE not in path.read_text("utf-8")


# --- the secrets file ----------------------------------------------------------------------


def test_save_and_delete_secret(saved_mode: Path) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", f"  {OPENROUTER_VALUE}\n")
    config_store.save_secret("ANTHROPIC_API_KEY", ANTHROPIC_VALUE)
    assert config_store.saved_secret_names() == ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY")
    assert Settings.load().openrouter_api_key == OPENROUTER_VALUE
    assert not (saved_mode / "config.toml").exists()

    config_store.delete_secret("ANTHROPIC_API_KEY")
    config_store.delete_secret("ANTHROPIC_API_KEY")  # already gone: no error
    assert config_store.saved_secret_names() == ("OPENROUTER_API_KEY",)
    with pytest.raises(ValueError, match="'OLLAMA_MODEL' is not a secret; choose from"):
        config_store.save_secret("OLLAMA_MODEL", "x")
    with pytest.raises(ValueError, match="one line of visible characters") as exc:
        config_store.save_secret("OPENROUTER_API_KEY", f"{OPENROUTER_VALUE}\nOLLAMA_MODEL=x")
    assert OPENROUTER_VALUE not in str(exc.value)


def _save_lands_after_the_read(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    """Make another process's save of ``name`` land right after the next save or removal has
    read the secrets file, before it writes (#413)."""
    real_load = FileSecretStore._load
    landed: list[bool] = []

    def load(self: FileSecretStore) -> tuple[dict[str, str], bytes | None]:
        read = real_load(self)
        if not landed:
            landed.append(True)
            FileSecretStore(self.path).set(name, value)
        return read

    monkeypatch.setattr(FileSecretStore, "_load", load)


# Two key saves at the same moment (the interface and `secrets set`): the later write no
# longer replaces the file the other one just wrote, losing its key without a word (#413).
def test_a_secret_save_over_a_concurrent_one_is_refused(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _save_lands_after_the_read(monkeypatch, "ANTHROPIC_API_KEY", ANTHROPIC_VALUE)
    with pytest.raises(config_files.StaleSecretsError) as refused:
        config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    message = str(refused.value)
    assert message == (
        "secrets.toml changed while OPENROUTER_API_KEY was being saved (another save at the "
        "same moment?); nothing was written: run it again"
    )
    assert OPENROUTER_VALUE not in message
    assert ANTHROPIC_VALUE not in message
    assert isinstance(refused.value, SecretStoreError)
    assert FileSecretStore(saved_mode / "secrets.toml").read() == {
        "ANTHROPIC_API_KEY": ANTHROPIC_VALUE
    }
    assert sorted(p.name for p in saved_mode.iterdir()) == ["secrets.toml"]  # no temp file
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)  # run again: both kept
    assert config_store.saved_secret_names() == ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY")


def test_a_secret_removal_over_a_concurrent_save_is_refused(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    _save_lands_after_the_read(monkeypatch, "ANTHROPIC_API_KEY", ANTHROPIC_VALUE)
    with pytest.raises(config_files.StaleSecretsError, match="was being removed") as refused:
        config_store.delete_secret("OPENROUTER_API_KEY")
    assert "nothing was written: run it again" in str(refused.value)
    assert config_store.saved_secret_names() == ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY")


def test_secrets_set_shows_a_stale_save_without_a_traceback(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _save_lands_after_the_read(monkeypatch, "ANTHROPIC_API_KEY", ANTHROPIC_VALUE)
    result = runner.invoke(
        app, ["secrets", "set", "OPENROUTER_API_KEY", "--stdin"], input=f"{OPENROUTER_VALUE}\n"
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith("error: secrets.toml changed while OPENROUTER_API_KEY")
    assert "Traceback" not in result.output
    assert OPENROUTER_VALUE not in result.output
    assert config_store.saved_secret_names() == ("ANTHROPIC_API_KEY",)


def _link(link: Path, target: Path | str, *, folder: bool = False) -> None:
    """`folder`: Windows must be told so when the target is missing."""
    try:
        link.symlink_to(target, target_is_directory=folder)
    except OSError:  # Windows without the symlink privilege
        pytest.skip("cannot create symlinks here")


def _dotfiles(saved_mode: Path, tmp_path: Path, *, relative: bool = False) -> Path:
    """Link config.toml and secrets.toml to a dotfiles folder holding neither (dangling)."""
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    for name in ("config.toml", "secrets.toml"):
        target = dotfiles / name
        _link(saved_mode / name, os.path.relpath(target, saved_mode) if relative else target)
    return dotfiles


# A config.toml or secrets.toml kept as a symlink (into a dotfiles repo) is written through
# to its target; the link stays a link (#236). A dangling link creates its target, and a
# relative link resolves from the link's folder.
@pytest.mark.parametrize("relative", [False, True], ids=["absolute", "relative"])
def test_saving_writes_through_a_symlink(saved_mode: Path, tmp_path: Path, relative: bool) -> None:
    dotfiles = _dotfiles(saved_mode, tmp_path, relative=relative)
    (dotfiles / "config.toml").write_text("config_version = 1\n", "utf-8")

    config_store.save_settings(config_store.read_settings(), {"OPENROUTER_MODEL": "x/m"})
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)

    assert (saved_mode / "config.toml").is_symlink()
    assert (saved_mode / "secrets.toml").is_symlink()
    assert 'OPENROUTER_MODEL = "x/m"' in (dotfiles / "config.toml").read_text("utf-8")
    if os.name != "nt":
        assert stat.S_IMODE((dotfiles / "secrets.toml").stat().st_mode) == 0o600
    settings = Settings.load()
    assert (settings.openrouter_model, settings.openrouter_api_key) == ("x/m", OPENROUTER_VALUE)
    assert sorted(p.name for p in dotfiles.iterdir()) == ["config.toml", "secrets.toml"]


# A link into a missing folder fails (no folder tree is created elsewhere), and a link to a
# folder is refused by name, not with a raw error from the rename.
def test_saving_through_a_bad_symlink_fails(saved_mode: Path, tmp_path: Path) -> None:
    _link(saved_mode / "secrets.toml", tmp_path / "missing" / "secrets.toml")
    with pytest.raises(SecretStoreError, match="the folder the link points to is missing"):
        config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert not (tmp_path / "missing").exists()

    (tmp_path / "folder").mkdir()
    (saved_mode / "secrets.toml").unlink()
    _link(saved_mode / "secrets.toml", tmp_path / "folder")
    with pytest.raises(SecretStoreError, match="it is a folder, not a file"):
        config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert list((tmp_path / "folder").iterdir()) == []


def _refuse_replace(monkeypatch: pytest.MonkeyPatch, times: int) -> list[int]:
    """os.replace() fails ``times`` times, as while another process holds the file on Windows;
    the clock moves only while replace_file() sleeps. Returns the tries."""
    tries: list[int] = []
    now = [0.0]
    real = os.replace

    def replace(src: Path, dst: Path) -> None:
        tries.append(1)
        if len(tries) <= times:
            raise PermissionError(13, "in use")
        real(src, dst)

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(os, "replace", replace)
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    monkeypatch.setattr(config_files, "time", clock)
    return tries


# A virus scanner holding the file for a moment does not lose a save (#542): it is tried again,
# checking for a concurrent save before every try, for about 2 seconds, on Windows only.
def test_a_briefly_locked_file_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path / "f.toml", "old")
    tries = _refuse_replace(monkeypatch, 3)
    checks: list[int] = []
    monkeypatch.setattr(config_files, "_WINDOWS", True)
    config_files.write_atomic(path, b"new", private=False, before_replace=lambda: checks.append(1))
    assert path.read_bytes() == b"new"
    assert (len(tries), len(checks)) == (4, 4)


# Another save that lands while a locked config.toml is tried again is not overwritten: its
# PROMPT_LOCAL_ONLY would be lost without a word.
def test_a_save_during_the_retry_is_stale(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(saved_mode / "config.toml", "PROMPT_LOCAL_ONLY = false\n")
    snapshot = config_store.read_settings()
    other = b"PROMPT_LOCAL_ONLY = true\n"

    def replace(src: Path, dst: Path) -> None:
        path.write_bytes(other)
        raise PermissionError(13, "in use")

    monkeypatch.setattr(config_files, "_WINDOWS", True)
    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(StaleEditError):
        config_store.save_settings(snapshot, {"PROMPT_PERSONA": "me"})
    assert path.read_bytes() == other
    assert list(saved_mode.iterdir()) == [path]


@pytest.mark.parametrize(("windows", "most"), [(True, 45), (False, 1)])
def test_a_locked_file_fails_in_the_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows: bool, most: int
) -> None:
    path = _write(tmp_path / "locked" / "f.toml", "old")
    tries = _refuse_replace(monkeypatch, 1000)
    monkeypatch.setattr(config_files, "_WINDOWS", windows)
    with pytest.raises(PermissionError):
        config_files.write_atomic(path, b"new", private=False)
    assert 1 <= len(tries) <= most
    assert list(path.parent.iterdir()) == [path]  # no temporary file is left
    assert path.read_bytes() == b"old"


@pytest.mark.skipif(os.name != "nt", reason="only Windows locks an open file")
def test_a_file_another_handle_holds_is_replaced_on_windows(tmp_path: Path) -> None:
    path = _write(tmp_path / "f.toml", "old")
    held = path.open("rb")
    with pytest.raises(PermissionError):
        os.replace(_write(tmp_path / "other", "x"), path)
    timer = threading.Timer(0.3, held.close)
    timer.start()
    try:
        config_files.write_atomic(path, b"new", private=False)
    finally:
        timer.join()
        held.close()
    assert path.read_bytes() == b"new"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_secrets_file_is_mode_600_from_creation(saved_mode: Path) -> None:
    old = os.umask(0)  # even with no umask, the file is never group or world readable
    try:
        config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    finally:
        os.umask(old)
    assert stat.S_IMODE((saved_mode / "secrets.toml").stat().st_mode) == 0o600


def _icacls_principals(path: Path) -> list[str]:
    """The principals in the file's ACL as icacls (an independent tool) lists them."""
    icacls = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "icacls.exe"
    out = subprocess.run([str(icacls), str(path)], capture_output=True, timeout=30, check=True)
    lines = out.stdout.decode("utf-8", errors="replace").splitlines()
    aces = [lines[0][len(str(path)) :], *lines[1:]]
    entries = []
    for ace in aces:
        if not ace.strip():
            break
        principal, _, perms = ace.strip().rpartition(":")
        assert "(I)" not in perms, f"inherited entry: {ace}"
        entries.append(principal)
    return entries


# Exactly one ACE, for the current user: not SYSTEM, Administrators, OWNER RIGHTS or anything
# inherited, even though Python creates the config dir with mode 0o700 (a protected DACL of
# its own on Windows).
@pytest.mark.skipif(os.name != "nt", reason="native Windows ACL check")
def test_secrets_file_is_private_to_the_user_on_windows(saved_mode: Path) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    config_store.save_secret("ANTHROPIC_API_KEY", ANTHROPIC_VALUE)  # a rewrite keeps it private
    path = saved_mode / "secrets.toml"
    sid = winacl.current_user_sid()
    dacl = winacl._read_dacl(path)
    alias = winacl._canonical_dacl(f"D:P(A;;FA;;;{sid})").rpartition(";")[2].rstrip(")")
    assert winacl.only_user(dacl, (sid, alias)), dacl
    assert dacl.count("(") == 1, dacl
    whoami = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "whoami.exe"
    me = subprocess.run([str(whoami)], capture_output=True, timeout=30, check=True).stdout
    principals = _icacls_principals(path)
    assert [p.lower() for p in principals] == [me.decode("utf-8", "replace").strip().lower()]
    assert Settings.load().anthropic_api_key == ANTHROPIC_VALUE


SID = "S-1-5-21-1-2-3-1001"


@pytest.mark.parametrize(
    ("sddl", "private"),
    [
        (f"D:P(A;;FA;;;{SID})", True),
        ("D:P(A;;FA;;;LA)", True),
        ("D:P(A;;FA;;;LA)(A;;FA;;;BA)", False),
        (f"D:PAI(A;;FA;;;{SID})", True),
        (f"D:P(A;;FA;;;{SID})(A;;FA;;;SY)", False),
        (f"D:P(A;;FA;;;{SID})(A;;FA;;;BA)(A;;FA;;;OW)", False),
        (f"D:(A;;FA;;;{SID})", False),
        (f"D:P(D;;FA;;;{SID})", False),
        ("D:P", False),
        ("D:NO_ACCESS_CONTROL", False),
    ],
    ids=[
        "user",
        "alias",
        "alias-and-admins",
        "auto-inherited-flag",
        "system",
        "python-0o700",
        "unprotected",
        "deny",
        "empty",
        "null-dacl",
    ],
)
def test_only_user(sddl: str, private: bool) -> None:
    assert winacl.only_user(sddl, (SID, "LA")) is private


# restrict_to_user sets a protected single-ACE DACL, reads it back, and refuses anything
# else; write_atomic then removes its temporary file, so a secret never lands in a file open
# to other accounts and nothing falls back to plaintext.
@pytest.mark.parametrize(
    ("read_back", "error"),
    [
        (f"D:P(A;;FA;;;{SID})(A;;FA;;;SY)", "still open to other accounts"),
        (OSError(5, "denied"), "could not make .* private to your user"),
    ],
    ids=["leftover-ace", "os-error"],
)
def test_restrict_to_user_refuses_leftovers(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch, read_back: str | OSError, error: str
) -> None:
    applied: list[str] = []

    def read_dacl(path: Path) -> str:
        if isinstance(read_back, Exception):
            raise read_back
        return read_back

    monkeypatch.setattr(config_files, "_WINDOWS", True)
    monkeypatch.setattr(winacl, "current_user_sid", lambda: SID)
    monkeypatch.setattr(winacl, "_set_dacl", lambda path, sddl: applied.append(sddl))
    monkeypatch.setattr(winacl, "_read_dacl", read_dacl)
    monkeypatch.setattr(winacl, "_canonical_dacl", lambda sddl: sddl)
    with pytest.raises(SecretStoreError, match=error):
        config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert applied == [f"D:P(A;;FA;;;{SID})"]
    assert list(saved_mode.iterdir()) == []

    monkeypatch.setattr(winacl, "_read_dacl", lambda path: f"D:P(A;;FA;;;{SID})")
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert Settings.load().openrouter_api_key == OPENROUTER_VALUE


# On read, the secrets file counts as exposed on Windows when its owner or an allow entry is
# anyone but the user (SID or alias), SYSTEM or Administrators (#284). Deny and inherit-only
# entries grant nothing; a null DACL or an unreadable descriptor counts as open.
@pytest.mark.parametrize(
    ("sddl", "open_"),
    [
        (f"O:{SID}D:P(A;;FA;;;{SID})", False),
        ("O:LAD:P(A;;FA;;;LA)", False),
        (f"D:P(A;;FA;;;{SID})", False),
        (f"O:BAD:AI(A;ID;FA;;;SY)(A;ID;FA;;;BA)(A;ID;FA;;;{SID})", False),
        ("O:S-1-5-18D:(A;;FA;;;S-1-5-18)(A;;FA;;;S-1-5-32-544)", False),
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;;FA;;;OW)", False),
        (f"O:{SID}D:P(A;;FA;;;{SID})(D;;FA;;;WD)", False),
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;OICIIO;FA;;;CO)", False),
        (f"O:{SID}D:P", False),
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;;FR;;;BU)", True),
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;;0x1200a9;;;WD)", True),
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;ID;FR;;;AU)", True),
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;;FA;;;S-1-5-21-9-9-9-1002)", True),
        (f'O:{SID}D:P(A;;FA;;;{SID})(XA;;FR;;;{SID};(WIN://SYSAPPID Contains "x"))', True),
        (f"O:S-1-5-21-9-9-9-1002D:P(A;;FA;;;{SID})", True),
        (f"D:P(A;;FA;;;{SID})(A;;FA;;;OW)", True),
        (f"O:{SID}D:NO_ACCESS_CONTROL", True),
        (f"O:{SID}D:P(A;;FA)", True),
        ("", True),
    ],
    ids=[
        "user",
        "alias",
        "no-owner-part",
        "profile-default",
        "system-and-admins-by-sid",
        "owner-rights",
        "deny-everyone",
        "inherit-only",
        "empty-dacl",
        "users-group",
        "everyone-read",
        "inherited-authenticated-users",
        "another-account",
        "conditional-ace-fails-closed",
        "another-owner",
        "owner-rights-unknown-owner",
        "null-dacl",
        "short-ace",
        "unparsable",
    ],
)
def test_opens_to_others(sddl: str, open_: bool) -> None:
    assert winacl.opens_to_others(sddl, (SID, "LA")) is open_


_FIX = (
    "save a key again with `promptmend secrets set <NAME>`, which rewrites it private to "
    "your account"
)
_WINDOWS_OPEN = f"the secrets file's access list or owner is not private to your account; {_FIX}"
_WINDOWS_UNKNOWN = f"could not check the secrets file's access list; {_FIX}"


# exposure() on Windows reads the owner and DACL of the file a symlink points to (Windows API
# mocked, so this runs on every OS); repair mode (doctor, config validate) then reports it
# with the Windows fix, strict mode (the triggers) never asks. A descriptor that cannot be
# read, whatever the error, is reported as not checked and never breaks the settings.
@pytest.mark.parametrize(
    ("descriptor", "finding"),
    [
        (f"O:{SID}D:P(A;;FA;;;{SID})(A;;FR;;;BU)", _WINDOWS_OPEN),
        (f"O:S-1-5-21-9-9-9-1002D:P(A;;FA;;;{SID})", _WINDOWS_OPEN),
        (f"O:{SID}D:P(A;;FA;;;{SID})", None),
        (OSError(5, "denied"), _WINDOWS_UNKNOWN),
        (RuntimeError("ctypes"), _WINDOWS_UNKNOWN),
    ],
    ids=["widened", "foreign-owner", "private", "os-error", "other-error"],
)
def test_windows_exposed_secrets_file_is_reported(
    saved_mode: Path,
    monkeypatch: pytest.MonkeyPatch,
    descriptor: str | Exception,
    finding: str | None,
) -> None:
    path = _write(saved_mode / "secrets.toml", f'OPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n')
    asked: list[tuple[Path, int]] = []

    def read_security(target: Path, info: int) -> str:
        asked.append((target, info))
        if isinstance(descriptor, Exception):
            raise descriptor
        return descriptor

    monkeypatch.setattr(config_files, "_WINDOWS", True)
    monkeypatch.setattr(winacl, "current_user_sid", lambda: SID)
    monkeypatch.setattr(winacl, "_canonical_dacl", lambda sddl: sddl)
    monkeypatch.setattr(winacl, "_read_security", read_security)
    assert FileSecretStore(path).exposure() == finding
    assert asked == [(Path(os.path.realpath(path)), 0x1 | 0x4)]
    assert ConfigLayers.resolve().findings == ()
    messages = [f.message for f in ConfigLayers.resolve(strict=False).findings]
    assert messages == ([finding] if finding else [])


# No file: nothing to check, nothing reported. A SID lookup that fails counts as not checked.
def test_windows_exposed_without_a_file_or_a_sid(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_files, "_WINDOWS", True)
    missing = FileSecretStore(saved_mode / "secrets.toml")
    assert missing.exposure() is None
    path = _write(saved_mode / "secrets.toml", f'OPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n')
    monkeypatch.setattr(winacl, "current_user_sid", lambda: "")
    assert FileSecretStore(path).exposure() == _WINDOWS_UNKNOWN


# POSIX: a mode that cannot be read is reported as not checked, not as private.
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_posix_mode_that_cannot_be_checked(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_files, "is_file", lambda path: True)
    store = FileSecretStore(saved_mode / "missing.toml")
    assert store.exposure() == "could not check the secrets file's permissions"


def _widen(path: Path, sddl: str) -> None:
    """Windows: give ``path`` the DACL in ``sddl``, as another tool (icacls, Explorer) could;
    the CLI's own ctypes helper, so no external command runs."""
    winacl._set_dacl(path, sddl)


# The real Windows API: a file saved by secrets set is not exposed; widened to the Users group
# it is, and repair mode (doctor's config check) names it; saving a key again makes it
# private again.
@pytest.mark.skipif(os.name != "nt", reason="native Windows ACL check")
def test_widened_secrets_file_is_exposed_on_windows(saved_mode: Path) -> None:
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    path = saved_mode / "secrets.toml"
    store = FileSecretStore(path)
    assert store.exposure() is None
    sid = winacl.current_user_sid()
    _widen(path, f"D:P(A;;FA;;;{sid})(A;;FR;;;BU)")
    assert store.exposure() == _WINDOWS_OPEN
    findings = [f.message for f in ConfigLayers.resolve(strict=False).findings]
    assert _WINDOWS_OPEN in findings, findings
    _widen(path, f"D:P(A;;FA;;;{sid})(A;;FA;;;SY)(A;;FA;;;BA)")
    assert store.exposure() is None
    _widen(path, f"D:P(A;;FA;;;{sid})(A;;FR;;;WD)")
    assert store.exposure() == _WINDOWS_OPEN
    config_store.save_secret("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert store.exposure() is None
    assert Settings.load().openrouter_api_key == OPENROUTER_VALUE


# --- sentinel: a secret never reaches config.toml or anything shown ------------------------


def test_secret_sentinel(saved_mode: Path) -> None:
    config_store.save_secret("ANTHROPIC_API_KEY", ANTHROPIC_VALUE)
    _write(saved_mode / ".env", f"OPENROUTER_API_KEY={OPENROUTER_VALUE}\n")  # no longer read
    snapshot = config_store.save_settings(config_store.read_settings(), {"OLLAMA_MODEL": "m"})
    shown = [(saved_mode / "config.toml").read_text("utf-8"), repr(snapshot)]
    shown += [repr(ConfigLayers.resolve(strict=False))]
    shown += [f.message for f in ConfigLayers.resolve(strict=False).findings]
    _write(saved_mode / "config.toml", "OLLAMA_MODEL = 'edited'\n")
    with pytest.raises(StaleEditError) as stale:
        config_store.save_settings(snapshot, {"OLLAMA_MODEL": "m"})
    shown.append(str(stale.value))
    for secret in (OPENROUTER_VALUE, ANTHROPIC_VALUE):
        assert not [text for text in shown if secret in text]
    assert Settings.load().anthropic_api_key == ANTHROPIC_VALUE
    assert Settings.load().openrouter_api_key == ""
    # A key put into config.toml by hand (#454): neither the table nor the bytes show it.
    _write(saved_mode / "config.toml", f"OPENROUTER_API_KEY = '{OPENROUTER_VALUE}'\n")
    assert OPENROUTER_VALUE not in repr(config_store.read_settings())


# Every secret field is flagged, so it can never be saved in config.toml.
def test_secret_names() -> None:
    assert secret_names() == ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")
    assert set(secret_names()) <= set(env_names())


# --- .env.example --------------------------------------------------------------------------


# Copying .env.example sets only the key and the persona: the model, endpoint and effort keep
# following the defaults (#28).
def test_copied_env_example_pins_no_defaults(tmp_path: Path) -> None:
    shutil.copy(REPO / ".env.example", tmp_path / ".env")
    layers = ConfigLayers.resolve()
    active = {k for layer in layers.layers[1:-1] for k in layer.values}
    assert active == {"OPENROUTER_API_KEY", "PROMPT_PERSONA"}
    for name in ("OPENROUTER_MODEL", "OPENROUTER_ENDPOINT", "OPENROUTER_REASONING_EFFORT"):
        assert layers.entries[name].source == "default"


# A secrets.toml or config.toml that cannot be parsed fails closed, naming only the file.
@pytest.mark.parametrize(
    ("name", "data", "error"),
    [
        ("secrets.toml", b'OPENROUTER_API_KEY = "unterminated\n', "secrets.toml is not valid TOML"),
        ("config.toml", b"OLLAMA_MODEL = '\xff'\n", "config.toml is not UTF-8 text"),
    ],
    ids=["secrets-syntax", "config-encoding"],
)
def test_unreadable_saved_file_fails_closed(
    saved_mode: Path, name: str, data: bytes, error: str
) -> None:
    (saved_mode / name).write_bytes(data)
    with pytest.raises(ValueError, match=error):
        Settings.load()
    assert ConfigLayers.resolve(strict=False).findings[0].message.startswith(error)


# --- odd config paths behave exactly as when nothing is saved -----------------------------


def _baseline(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[object, str]]:
    monkeypatch.setenv("OLLAMA_MODEL", "from-env")
    return {k: (e.value, e.source) for k, e in ConfigLayers.resolve().entries.items()}


def _check_same(baseline: dict[str, tuple[object, str]]) -> list[str]:
    """Strict mode matches the baseline exactly; repair mode runs and returns its messages."""
    assert {k: (e.value, e.source) for k, e in ConfigLayers.resolve().entries.items()} == baseline
    assert Settings.load().ollama_model == "from-env"
    return [f.message for f in ConfigLayers.resolve(strict=False).findings]


# The config dir is a file: there is no config.toml or secrets.toml, as before #84.
def test_config_dir_that_is_a_file(saved_mode: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    baseline = _baseline(monkeypatch)
    saved_mode.rmdir()
    saved_mode.write_text("not a folder\n")
    assert _check_same(baseline) == []


# config.toml or secrets.toml is a folder: ignored, reported in repair mode only.
@pytest.mark.parametrize("name", ["config.toml", "secrets.toml"])
def test_saved_file_that_is_a_folder(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    baseline = _baseline(monkeypatch)
    (saved_mode / name).mkdir()
    assert _check_same(baseline) == [f"{name} is not a file; it was ignored"]


# A config folder without access, or a folder above it, may hold PROMPT_LOCAL_ONLY=true: the
# triggers send nothing, the commands report it and work, and a save says why it fails.
@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX permissions")
@pytest.mark.parametrize("above", [False, True], ids=["config-folder", "above-it"])
def test_config_folder_without_access_stops_the_triggers(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch, fake_http: FakeHttp, above: bool
) -> None:
    _write(saved_mode / "config.toml", "PROMPT_LOCAL_ONLY = true\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    denied = (
        "cannot be read (Permission denied): check the access to it and to the folders above it"
    )
    folder = saved_mode.parent if above else saved_mode
    folder.chmod(0)
    try:
        args = ["improve", "--source", "stdin", "--provider", "openrouter"]
        result = runner.invoke(app, args, input="a draft")
        assert (result.exit_code, result.stderr) == (0, "")
        assert result.stdout.strip() == f"[promptmend: config.toml {denied}]"
        assert fake_http.requests == []

        messages = [f.message for f in ConfigLayers.resolve(strict=False).findings]
        assert messages == [f"config.toml {denied}", f"secrets.toml {denied}"]
        result = runner.invoke(app, ["config", "validate"])
        assert result.exit_code == 4
        assert f"problem: {saved_mode / 'config.toml'}: config.toml {denied}" in result.stdout
        result = runner.invoke(app, ["config", "set", "PROMPT_HISTORY", "true"])
        assert (result.exit_code, result.stderr) == (1, f"error: config.toml {denied}\n")
    finally:
        folder.chmod(0o700)
    assert Settings.load().local_only


# A config.toml that is a real file but cannot be read still fails closed.
@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX permissions")
def test_unreadable_config_toml_fails_closed(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _baseline(monkeypatch)
    path = _write(saved_mode / "config.toml", 'OLLAMA_MODEL = "saved"\n')
    path.chmod(0)
    try:
        with pytest.raises(ValueError, match=r"config\.toml cannot be read"):
            Settings.load()
    finally:
        path.chmod(0o600)


# config.toml is a link whose target is gone (a dotfiles folder that was moved or is not
# mounted): what it said, PROMPT_LOCAL_ONLY=true here, is unknown, so nothing is sent, although
# a key is still there. The commands report it and work, and a save creates the target again
# (#527). secrets.toml, the same kind of link, only means that no key is saved.
def test_config_toml_link_without_its_target(
    saved_mode: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_http: FakeHttp
) -> None:
    dotfiles = _dotfiles(saved_mode, tmp_path)
    missing = (
        "config.toml is a link to a missing file: put the file back, or delete the link to start "
        "from the defaults"
    )
    improve = ["improve", "--source", "stdin", "--provider", "openrouter"]
    target = _write(dotfiles / "config.toml", "PROMPT_LOCAL_ONLY = true\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    assert "PROMPT_LOCAL_ONLY" in runner.invoke(app, improve, input="a draft").stdout

    target.unlink()
    result = runner.invoke(app, improve, input="a draft")
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout.strip() == f"[promptmend: {missing}]"
    assert fake_http.requests == []

    result = runner.invoke(app, ["config", "validate"])
    assert result.exit_code == 4
    assert missing in " ".join(result.output.split())
    shown = runner.invoke(app, ["config", "get", "OLLAMA_MODEL"])
    assert (shown.exit_code, shown.stdout.strip()) == (0, Settings().ollama_model)

    recreated = (
        "warning: config.toml was missing and was created again; earlier settings, such as "
        "PROMPT_LOCAL_ONLY, are not in it\n"
    )
    result = runner.invoke(app, ["config", "set", "PROMPT_LOCAL_ONLY", "true"])
    assert (result.exit_code, result.stderr) == (0, recreated)
    result = runner.invoke(app, ["config", "set", "PROMPT_HISTORY", "true"])
    assert (result.exit_code, result.stderr) == (0, "")  # said once
    assert (saved_mode / "config.toml").is_symlink()
    assert "PROMPT_LOCAL_ONLY = true" in target.read_text("utf-8")
    messages = [f.message for f in ConfigLayers.resolve(strict=False).findings]
    assert messages == ["secrets.toml is not a file; it was ignored"]
    assert Settings.load().local_only


OFFLINE = (
    "the drive or share that holds the config folder cannot be reached: connect it, then try again"
)


# The config folder is on a drive or share that is not connected: not even its root is there, so
# what the settings said (PROMPT_LOCAL_ONLY, say) is unknown and nothing is sent (#542).
def test_config_on_an_offline_drive(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch, fake_http: FakeHttp
) -> None:
    assert ConfigLayers.resolve(strict=False).findings == ()  # a first run: nothing saved
    monkeypatch.setattr(config_files, "lexists", lambda path: False)
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    improve = ["improve", "--source", "stdin", "--provider", "openrouter"]
    result = runner.invoke(app, improve, input="a draft")
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout.strip() == f"[promptmend: {OFFLINE}]"
    assert fake_http.requests == []
    assert [f.message for f in ConfigLayers.resolve(strict=False).findings] == [OFFLINE]


@pytest.mark.skipif(os.name != "nt", reason="needs drive letters")
def test_config_on_an_unused_drive_letter(
    saved_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unused = next((c for c in "ZYXWVUTSRQ" if not os.path.lexists(f"{c}:\\")), None)
    if unused is None:
        pytest.skip("every drive letter is in use")
    monkeypatch.setenv("APPDATA", f"{unused}:\\Users\\me\\AppData\\Roaming")
    assert [f.message for f in ConfigLayers.resolve(strict=False).findings] == [OFFLINE]


def test_nearest_existing(tmp_path: Path) -> None:
    assert config_files.nearest_existing(tmp_path / "a" / "b") == tmp_path
    assert config_files.nearest_existing(Path("a", "b")) == Path()  # relative: the cwd


# The same when the config folder, or a folder above it (~/.config), is the link, as GNU Stow
# makes it. Nothing is created where the link points, and a save says which folder is missing.
@pytest.mark.parametrize("above", [False, True], ids=["config-folder", "above-it"])
def test_config_folder_link_without_its_target(
    saved_mode: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_http: FakeHttp,
    above: bool,
) -> None:
    saved_mode.rmdir()
    if above:
        saved_mode.parent.rmdir()
    _link(saved_mode.parent if above else saved_mode, tmp_path / "gone", folder=True)
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    missing = (
        "the config folder is a link to a missing folder: put the folder back, or delete the link "
        "to start from the defaults"
    )
    result = runner.invoke(
        app, ["improve", "--source", "stdin", "--provider", "openrouter"], input="a draft"
    )
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout.strip() == f"[promptmend: {missing}]"
    assert fake_http.requests == []
    assert [f.message for f in ConfigLayers.resolve(strict=False).findings] == [missing]

    for args, key in (
        (["config", "set", "PROMPT_LOCAL_ONLY", "true"], None),
        (["secrets", "set", "OPENROUTER_API_KEY", "--stdin"], OPENROUTER_VALUE),
    ):
        result = runner.invoke(app, args, input=key)
        assert result.exit_code == 1
        assert "the folder the link points to is missing" in result.stderr
    assert not (tmp_path / "gone").exists()

    (tmp_path / "gone").mkdir()  # back, and empty: nothing is saved
    assert Settings.load().openrouter_api_key == OPENROUTER_VALUE


# The same for the file PROMPTMEND_ENV names (#529): moved, its folder not mounted, or a link
# to it whose target is gone. Both ways out in the marker work.
@pytest.mark.parametrize("where", ["file", "folder", "link"])
def test_missing_env_file_stops_the_triggers(
    saved_mode: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_http: FakeHttp,
    where: str,
) -> None:
    named = tmp_path / ("gone/my.env" if where == "folder" else "my.env")
    if where == "link":
        _link(named, tmp_path / "gone.env")
    monkeypatch.setenv("PROMPTMEND_ENV", str(named))
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    missing = (
        "the settings file named by the environment variable PROMPTMEND_ENV is missing: put it "
        "back, or remove the variable to use the saved settings (or the defaults)"
    )

    def improve() -> str:
        args = ["improve", "--source", "stdin", "--provider", "openrouter"]
        result = runner.invoke(app, args, input="a draft")
        assert (result.exit_code, result.stderr) == (0, "")
        return result.stdout.strip()

    assert improve() == f"[promptmend: {missing}]"
    assert fake_http.requests == []
    assert runner.invoke(app, ["persona"]).stdout.strip() == PERSONA_PLACEHOLDER

    assert ConfigLayers.resolve(strict=False).findings == (Finding(f"file:{named}", missing),)
    result = runner.invoke(app, ["config", "validate"])
    assert result.exit_code == 4
    assert f"problem: {named}: {missing}" in result.stdout
    assert "valid." not in result.stdout
    assert f"{named}: {missing}" in runner.invoke(app, ["config", "show"]).stderr

    _write(saved_mode / "config.toml", "PROMPT_LOCAL_ONLY = true\n")
    monkeypatch.delenv("PROMPTMEND_ENV")
    assert "PROMPT_LOCAL_ONLY" in improve()
    (saved_mode / "config.toml").unlink()
    assert Settings.load() == Settings(openrouter_api_key=OPENROUTER_VALUE)

    monkeypatch.setenv("PROMPTMEND_ENV", str(named))
    (tmp_path / "gone").mkdir()
    _write(named, "PROMPT_LOCAL_ONLY=true\n")
    assert "PROMPT_LOCAL_ONLY" in improve()
    assert fake_http.requests == []


# A folder there, or a file without access, stops them too, and is not called missing.
@pytest.mark.parametrize("error", [None, PermissionError(13, "denied")], ids=["folder", "denied"])
def test_unreadable_env_file_stops_the_triggers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_http: FakeHttp,
    error: PermissionError | None,
) -> None:
    named = tmp_path / "my.env"
    monkeypatch.setenv("PROMPTMEND_ENV", str(named))
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_VALUE)
    if error is None:
        named.mkdir()
    else:

        def denied(path: Path) -> bytes:
            raise error

        monkeypatch.setattr(Path, "read_bytes", denied)
    args = ["improve", "--source", "stdin", "--provider", "openrouter"]
    result = runner.invoke(app, args, input="a draft")
    assert (result.exit_code, result.stderr, fake_http.requests) == (0, "", [])
    (finding,) = ConfigLayers.resolve(strict=False).findings
    assert finding.message.startswith(
        "the settings file named by the environment variable PROMPTMEND_ENV cannot be read ("
    )
    assert result.stdout.strip() == f"[promptmend: {finding.message}]"


# The null device is a file that can be read, and empty: the settings are the defaults.
def test_null_device_as_env_file_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPTMEND_ENV", os.devnull)
    assert ConfigLayers.resolve().settings() == Settings()


# Legacy mode never looks at config.toml, whatever is there.
def test_legacy_mode_ignores_a_link_without_its_target(
    saved_mode: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dotfiles(saved_mode, tmp_path)
    env = _write(tmp_path / "named.env", "OLLAMA_MODEL=m\n")
    monkeypatch.setenv("PROMPTMEND_ENV", str(env))
    assert Settings.load().ollama_model == "m"
    assert ConfigLayers.resolve(strict=False).findings == ()


# A byte-order mark (Windows Notepad) is not a syntax error.
def test_bom_is_accepted(saved_mode: Path) -> None:
    (saved_mode / "config.toml").write_bytes(b'\xef\xbb\xbfOLLAMA_MODEL = "m"\n')
    (saved_mode / "secrets.toml").write_bytes(
        b"\xef\xbb\xbf" + f'OPENROUTER_API_KEY = "{OPENROUTER_VALUE}"\n'.encode()
    )
    settings = Settings.load()
    assert (settings.ollama_model, settings.openrouter_api_key) == ("m", OPENROUTER_VALUE)
