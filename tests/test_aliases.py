"""The four renamed settings (#403): each old name in config.ALIASES is still read in every
layer that takes settings by name (config.toml, the legacy .env, the real environment), as its
new name's value in that layer; the new name wins inside a layer, the usual layer order holds
between layers, a trigger takes an old name silently and repair mode reports it as a warning.
The gate override (PROMPT_GATE_OVERRIDE, was ALLOW_CLOUD_OVERRIDE) is checked end to end."""

from __future__ import annotations

import json
import os
import sys
import warnings
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from conftest import LAUNCHER, FakeRunner
from typer.testing import CliRunner, Result

from promptmend import config, config_files, config_store, doctor, paths
from promptmend.cli import app
from promptmend.commands import common
from promptmend.config import ALIASES, ALIASES_REMOVED_IN, ConfigLayers, env_names, secret_names

if TYPE_CHECKING:
    from conftest import FakeHttp, StubProvider

runner = CliRunner()

# A valid value for each old name, unlike its default, and the Settings value it gives.
VALUES = {
    "OPENROUTER_PROVIDER": ("deepinfra/fp4", "deepinfra/fp4"),
    "OPENROUTER_PRO_PROVIDER": ("anthropic", "anthropic"),
    "ANTHROPIC_EFFORT": ("high", "high"),
    "ALLOW_CLOUD_OVERRIDE": ("true", True),
}
# A second valid value, for the new name when both are set.
OTHER = {
    "OPENROUTER_PROVIDER": ("together", "together"),
    "OPENROUTER_PRO_PROVIDER": ("openai/fast", "openai/fast"),
    "ANTHROPIC_EFFORT": ("max", "max"),
    "ALLOW_CLOUD_OVERRIDE": ("false", False),
}
FIELDS = {f.metadata["env"]: f.name for f in config.setting_fields()}
LAYERS = ["toml", "dotenv", "environ"]
WHERE = {"toml": "in config.toml", "dotenv": "in .env", "environ": "in the environment"}
DRAFT = "customer data 4111 1111 1111 1111"
REPLY = {"choices": [{"message": {"content": "rewrite"}}]}


def _toml_line(name: str, value: str) -> str:
    return f"{name} = {value}" if value in ("true", "false") else f'{name} = "{value}"'


class Layers:
    """Writes settings into one of LAYERS, or several."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        self.toml: list[str] = []
        self.dotenv: list[str] = []

    def saved_mode(self) -> Path:
        self.monkeypatch.delenv("PROMPTMEND_ENV", raising=False)
        directory = paths.user_config_dir(os.environ)
        directory.mkdir(parents=True, exist_ok=True)
        return directory / config_files.SETTINGS_FILE

    def set(self, layer: str, name: str, value: str) -> None:
        if layer == "toml":
            self.toml.append(_toml_line(name, value))
            self.saved_mode().write_text("\n".join(self.toml) + "\n", "utf-8")
        elif layer == "dotenv":
            self.dotenv.append(f"{name}={value}")
            (self.tmp_path / ".env").write_text("\n".join(self.dotenv) + "\n", "utf-8")
        else:
            self.monkeypatch.setenv(name, value)

    def source(self, layer: str) -> str:
        if layer == "toml":
            return f"file:{paths.settings_file(os.environ)}"
        if layer == "dotenv":
            return f"file:{self.tmp_path / '.env'}"
        return config.ENV_SOURCE


@pytest.fixture
def layers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Layers:
    return Layers(tmp_path, monkeypatch)


def _value(name: str) -> object:
    return getattr(ConfigLayers.resolve().settings(), FIELDS[name])


# --- the table ------------------------------------------------------------------------------


# Every new name is a setting, no old name is, no alias is a secret, and each new name has one
# old name.
def test_aliases_are_sane() -> None:
    assert set(ALIASES.values()) <= set(env_names())
    assert not set(ALIASES) & set(env_names())
    assert not ({*ALIASES, *ALIASES.values()} & set(secret_names()))
    assert len(set(ALIASES.values())) == len(ALIASES)
    assert ALIASES_REMOVED_IN == "0.30.0"
    assert set(VALUES) == set(OTHER) == set(ALIASES)


# --- each layer ------------------------------------------------------------------------------


# An old name alone in a layer gives the new name's value, from that layer; strict mode says
# nothing, repair mode one warning naming the layer and the new name.
@pytest.mark.parametrize("layer", LAYERS)
@pytest.mark.parametrize("old", list(ALIASES))
def test_an_old_name_in_each_layer(layers: Layers, layer: str, old: str) -> None:
    new = ALIASES[old]
    raw, parsed = VALUES[old]
    layers.set(layer, old, raw)
    strict = ConfigLayers.resolve()
    assert strict.findings == ()
    assert strict.entries[new].value == raw
    assert strict.entries[new].source == layers.source(layer)
    assert getattr(strict.settings(), FIELDS[new]) == parsed
    assert old not in strict.entries
    repair = ConfigLayers.resolve(strict=False)
    message = f"{old} {WHERE[layer]} is now {new}; the old name works until 0.30.0"
    assert repair.findings == (config.Finding(layers.source(layer), message, warning=True),)
    assert all(old not in layer.values for layer in repair.layers)


# Both names in one layer: the new one wins there, and repair mode says the old one is ignored.
@pytest.mark.parametrize("layer", LAYERS)
@pytest.mark.parametrize("old", list(ALIASES))
def test_both_names_in_one_layer(layers: Layers, layer: str, old: str) -> None:
    new = ALIASES[old]
    layers.set(layer, old, VALUES[old][0])
    layers.set(layer, new, OTHER[old][0])
    assert _value(new) == OTHER[old][1]
    (finding,) = ConfigLayers.resolve(strict=False).findings
    assert finding.warning
    assert finding.message == (
        f"{old} {WHERE[layer]} is now {new}, which is set there too, so {old} is ignored "
        f"there; remove {old}"
    )


# Between layers the usual order holds: an old name in the environment outranks a new name in
# config.toml or the .env, and a new name in the environment outranks an old one there.
@pytest.mark.parametrize("lower", ["toml", "dotenv"])
@pytest.mark.parametrize("old", list(ALIASES))
def test_layer_order_holds_across_names(layers: Layers, lower: str, old: str) -> None:
    new = ALIASES[old]
    layers.set(lower, new, OTHER[old][0])
    layers.set("environ", old, VALUES[old][0])
    assert _value(new) == VALUES[old][1]
    entry = ConfigLayers.resolve().entries[new]
    assert (entry.source, entry.shadows) == (config.ENV_SOURCE, (layers.source(lower),))


@pytest.mark.parametrize("lower", ["toml", "dotenv"])
@pytest.mark.parametrize("old", list(ALIASES))
def test_a_new_name_above_an_old_one_wins(layers: Layers, lower: str, old: str) -> None:
    new = ALIASES[old]
    layers.set(lower, old, VALUES[old][0])
    layers.set("environ", new, OTHER[old][0])
    assert _value(new) == OTHER[old][1]


# A bad value under an old name is the usual ValueError, naming the name the user wrote; repair
# mode records it and falls back to the default.
@pytest.mark.parametrize("layer", LAYERS)
def test_a_bad_value_names_the_old_name(layers: Layers, layer: str) -> None:
    layers.set(layer, "ALLOW_CLOUD_OVERRIDE", "maybe")
    with pytest.raises(ValueError, match=r"^ALLOW_CLOUD_OVERRIDE must be true or false"):
        ConfigLayers.resolve()
    repair = ConfigLayers.resolve(strict=False)
    assert repair.settings().gate_override is False
    problems = [f.message for f in repair.findings if not f.warning]
    assert len(problems) == 1
    assert problems[0].startswith("ALLOW_CLOUD_OVERRIDE must be true or false")


# Nothing else becomes readable: only env_names() and exactly the four old names.
def test_no_other_name_becomes_readable(layers: Layers) -> None:
    layers.set("environ", "HTTPS_PROXY", "http://proxy.invalid")
    layers.set("environ", "OPENROUTER_PROVIDERS", "x")
    layers.set("dotenv", "ALLOW_CLOUD_OVERRIDES", "true")
    resolved = ConfigLayers.resolve()
    keys = {key for layer in resolved.layers for key in layer.values}
    assert keys <= set(env_names())
    assert resolved.settings().gate_override is False


# A .env line merged into the next is caught for an old name too (it is a key the file reads).
def test_a_merged_line_under_an_old_name(layers: Layers) -> None:
    layers.set("dotenv", "OPENROUTER_MODEL", "x/m ALLOW_CLOUD_OVERRIDE=true")
    with pytest.raises(ValueError, match=r"OPENROUTER_MODEL in \.env runs into the next line"):
        ConfigLayers.resolve()


# `persona` (only=PROMPT_PERSONA) still finds the persona when an old name is set beside it.
def test_persona_reads_past_an_old_name(layers: Layers) -> None:
    layers.set("environ", "ANTHROPIC_EFFORT", "bogus")
    layers.set("environ", "PROMPT_PERSONA", "I am a tester.")
    entries = ConfigLayers.resolve(only="PROMPT_PERSONA").entries
    assert entries["PROMPT_PERSONA"].value == "I am a tester."


# --- the gate override, end to end ----------------------------------------------------------


def _improve(fake_http: FakeHttp) -> tuple[Result, int]:
    fake_http.reply(REPLY)
    before = len(fake_http.requests)
    result = runner.invoke(
        app, ["improve", "--provider", "openrouter", "--source", "argument", "--text", DRAFT]
    )
    assert (result.exit_code, result.stderr) == (0, "")
    return result, len(fake_http.requests) - before


def _opens(fake_http: FakeHttp) -> bool:
    result, sent = _improve(fake_http)
    if sent:
        assert result.stdout == "rewrite"
        return True
    assert result.stdout.startswith("[promptmend: Blocked cloud call.")
    assert "4111" not in result.stdout
    return False


@pytest.fixture
def keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")


# ALLOW_CLOUD_OVERRIDE=true alone still opens the gate, in each layer.
@pytest.mark.parametrize("layer", LAYERS)
def test_the_old_override_alone_opens_the_gate(
    layers: Layers, keyed: None, fake_http: FakeHttp, layer: str
) -> None:
    assert not _opens(fake_http)
    layers.set(layer, "ALLOW_CLOUD_OVERRIDE", "true")
    assert _opens(fake_http)


# PROMPT_GATE_OVERRIDE=false beside ALLOW_CLOUD_OVERRIDE=true in the same layer: closed.
@pytest.mark.parametrize("layer", LAYERS)
def test_the_new_override_wins_in_its_layer(
    layers: Layers, keyed: None, fake_http: FakeHttp, layer: str
) -> None:
    layers.set(layer, "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set(layer, "PROMPT_GATE_OVERRIDE", "false")
    assert not _opens(fake_http)
    assert fake_http.requests == []


# The old true in config.toml or the .env, the new false in the environment: closed.
@pytest.mark.parametrize("lower", ["toml", "dotenv"])
def test_the_environment_closes_over_an_old_override(
    layers: Layers, keyed: None, fake_http: FakeHttp, lower: str
) -> None:
    layers.set(lower, "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set("environ", "PROMPT_GATE_OVERRIDE", "false")
    assert not _opens(fake_http)


# The old true in the environment, the new false in config.toml: open, as the layer order
# says, and repair mode names the old one.
def test_an_old_override_in_the_environment_outranks_config_toml(
    layers: Layers, keyed: None, fake_http: FakeHttp
) -> None:
    layers.set("toml", "PROMPT_GATE_OVERRIDE", "false")
    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "true")
    assert _opens(fake_http)
    (finding,) = ConfigLayers.resolve(strict=False).findings
    assert (finding.source, finding.warning) == (config.ENV_SOURCE, True)
    assert finding.message.startswith("ALLOW_CLOUD_OVERRIDE in the environment is now")


# Neither name set: closed. --allow-flagged and PROMPT_LOCAL_ONLY behave as before with an old
# name set: a hard finding stays blocked by --allow-flagged without the override, and local
# only refuses the cloud provider whatever the override says.
def test_the_override_rules_are_unchanged(
    layers: Layers, keyed: None, fake_http: FakeHttp, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not _opens(fake_http)
    argv = ["improve", "--provider", "openrouter", "--allow-flagged", "--source", "argument"]
    flagged = runner.invoke(app, [*argv, "--text", DRAFT])
    assert flagged.stdout.startswith("[promptmend: Blocked cloud call.")
    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set("environ", "PROMPT_LOCAL_ONLY", "true")
    result, sent = _improve(fake_http)
    assert sent == 0
    assert "PROMPT_LOCAL_ONLY" in result.stdout
    assert fake_http.requests == []


# --- the trigger path -------------------------------------------------------------------------


# A trigger run in process with an old name set: the normal output, exit 0, nothing on stderr.
def test_a_trigger_takes_an_old_name_silently(
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    stub_provider: StubProvider,
) -> None:
    from promptmend import entry

    # Never on pytest's own fd 2 (CLAUDE.md): the warning filter alone.
    monkeypatch.setattr(entry, "discard_stderr", lambda: None)
    monkeypatch.setenv("OPENROUTER_PROVIDER", "deepinfra/fp4")
    argv = ["promptmend", "improve", "--trigger-id", "i", "--provider", "openrouter"]
    monkeypatch.setattr(sys, "argv", [*argv, "--source", "argument", "--text", "a draft"])
    with warnings.catch_warnings(), pytest.raises(SystemExit) as exited:
        entry.main()
    assert exited.value.code == 0
    out, err = capfd.readouterr()
    assert (out, err) == ("improved", "")
    ((_, cfg),) = stub_provider.built
    assert cfg.openrouter_endpoint == "deepinfra/fp4"


# --- config set, unset, validate and doctor ---------------------------------------------------


def _run(*args: str) -> Result:
    return runner.invoke(app, list(args))


def _table() -> dict[str, object]:
    return dict(config_store.read_settings().table)


# `config set OLD v` saves the new name and says so; an old name the file held goes.
def test_config_set_an_old_name_saves_the_new_one(layers: Layers) -> None:
    toml = layers.saved_mode()
    layers.set("toml", "ANTHROPIC_EFFORT", "medium")
    result = _run("config", "set", "ANTHROPIC_EFFORT", "high")
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout == (
        "ANTHROPIC_EFFORT is now ANTHROPIC_REASONING_EFFORT; the old name works until 0.30.0\n"
        f"ANTHROPIC_REASONING_EFFORT saved in {toml}\n"
    )
    assert _table() == {"config_version": 1, "ANTHROPIC_REASONING_EFFORT": "high"}
    assert ConfigLayers.resolve(strict=False).findings == ()


# A refused value under an old name: the rename note comes first, so the error naming the new
# name is explained, and nothing is saved.
def test_config_set_an_old_name_with_a_bad_value(layers: Layers) -> None:
    layers.saved_mode()
    result = _run("config", "set", "ALLOW_CLOUD_OVERRIDE", "maybe")
    assert result.exit_code != 0
    assert result.stdout == (
        "ALLOW_CLOUD_OVERRIDE is now PROMPT_GATE_OVERRIDE; the old name works until 0.30.0\n"
    )
    assert "PROMPT_GATE_OVERRIDE must be true or false" in result.stderr
    assert _table() == {}


# The service itself (setup and the interface share it) saves an old name as the new one.
def test_save_setting_takes_an_old_name(layers: Layers) -> None:
    from promptmend import settings_service

    layers.saved_mode()
    settings_service.save_setting("OPENROUTER_PROVIDER", "together")
    assert _table() == {"config_version": 1, "OPENROUTER_ENDPOINT": "together"}


# `config get OLD` prints the setting's value.
def test_config_get_an_old_name(layers: Layers) -> None:
    layers.set("environ", "OPENROUTER_PRO_ENDPOINT", "x")
    result = _run("config", "get", "OPENROUTER_PRO_PROVIDER")
    assert (result.exit_code, result.stdout) == (0, "x\n")


# `config unset` with either name removes both from config.toml.
@pytest.mark.parametrize("given", ["old", "new"])
@pytest.mark.parametrize("held", ["old", "both"])
def test_config_unset_removes_both_names(layers: Layers, given: str, held: str) -> None:
    toml = layers.saved_mode()
    layers.set("toml", "OLLAMA_MODEL", "m")
    layers.set("toml", "OPENROUTER_PROVIDER", "deepinfra/fp4")
    if held == "both":
        layers.set("toml", "OPENROUTER_ENDPOINT", "together")
    name = "OPENROUTER_PROVIDER" if given == "old" else "OPENROUTER_ENDPOINT"
    result = _run("config", "unset", name)
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout.endswith(
        f"OPENROUTER_ENDPOINT removed from {toml}; its default applies.\n"
    )
    assert result.stdout.startswith("OPENROUTER_PROVIDER is now") == (given == "old")
    assert _table() == {"config_version": 1, "OLLAMA_MODEL": "m"}
    assert _value("OPENROUTER_ENDPOINT") == "google-ai-studio/flex"


# TOML values no setting takes, as written under an old name.
WRONG_TYPES = ['["high"]', "2026-01-01", "{ x = 1 }"]


# An old name's value of a wrong type stops the triggers only while it would be used: beside the
# new name it is ignored, and repair mode says so.
@pytest.mark.parametrize("value", WRONG_TYPES)
def test_a_wrong_type_under_an_old_name(layers: Layers, value: str) -> None:
    toml = layers.saved_mode()
    toml.write_text(f"ANTHROPIC_EFFORT = {value}\n", "utf-8")
    with pytest.raises(ValueError, match=r"^ANTHROPIC_EFFORT in config\.toml must be text"):
        ConfigLayers.resolve()
    toml.write_text(f'ANTHROPIC_EFFORT = {value}\nANTHROPIC_REASONING_EFFORT = "low"\n', "utf-8")
    assert _value("ANTHROPIC_REASONING_EFFORT") == "low"
    (finding,) = ConfigLayers.resolve(strict=False).findings
    assert finding.warning
    assert "is ignored there; remove ANTHROPIC_EFFORT" in finding.message


# Saving a setting drops its old name whatever that holds; another setting's save leaves it.
@pytest.mark.parametrize("value", WRONG_TYPES)
def test_config_set_drops_a_wrong_type_under_the_old_name(layers: Layers, value: str) -> None:
    toml = layers.saved_mode()
    toml.write_text(f"ANTHROPIC_EFFORT = {value}\n", "utf-8")
    assert _run("config", "set", "OLLAMA_MODEL", "m").exit_code == 0
    assert "ANTHROPIC_EFFORT" in _table()
    assert _run("config", "set", "ANTHROPIC_REASONING_EFFORT", "high").exit_code == 0
    assert _table() == {
        "config_version": 1,
        "OLLAMA_MODEL": "m",
        "ANTHROPIC_REASONING_EFFORT": "high",
    }


# `config unset` with either name removes the line it says it removed (a section is refused).
@pytest.mark.parametrize("name", ["ANTHROPIC_EFFORT", "ANTHROPIC_REASONING_EFFORT"])
@pytest.mark.parametrize("value", WRONG_TYPES[:2])
def test_config_unset_removes_a_wrong_type(layers: Layers, name: str, value: str) -> None:
    toml = layers.saved_mode()
    toml.write_text(f"ANTHROPIC_EFFORT = {value}\n", "utf-8")
    result = _run("config", "unset", name)
    assert (result.exit_code, result.stderr) == (0, "")
    assert "ANTHROPIC_REASONING_EFFORT removed from" in result.stdout
    assert _table() == {"config_version": 1}


# `config unset OLD` with neither name saved: nothing to do; a section under an old name is
# refused, as for any setting (#454).
def test_config_unset_an_old_name_keeps_the_guards(layers: Layers) -> None:
    toml = layers.saved_mode()
    toml.write_text('OLLAMA_MODEL = "m"\n', "utf-8")
    result = _run("config", "unset", "ALLOW_CLOUD_OVERRIDE")
    assert result.exit_code == 0
    assert result.stdout.endswith(f"PROMPT_GATE_OVERRIDE is not saved in {toml}; nothing to do.\n")
    toml.write_text("[ALLOW_CLOUD_OVERRIDE]\nx = 1\n", "utf-8")
    section = _run("config", "unset", "PROMPT_GATE_OVERRIDE")
    assert section.exit_code == 2
    assert "is a section, not a setting" in section.output
    assert "[ALLOW_CLOUD_OVERRIDE]" in toml.read_text("utf-8")


# In legacy mode `config set OLD` refuses as for any setting.
def test_config_set_an_old_name_in_legacy_mode() -> None:
    result = _run("config", "set", "ALLOW_CLOUD_OVERRIDE", "true")
    assert result.exit_code == 1
    assert "PROMPTMEND_ENV is set" in result.output


# Any save rewrites the old names in config.toml: an old one alone moves to its new name, one
# beside its new name goes (the new one wins), and the rest stays.
def test_an_unrelated_save_rewrites_the_old_names(layers: Layers) -> None:
    layers.saved_mode()
    layers.set("toml", "OPENROUTER_PROVIDER", "deepinfra/fp4")
    layers.set("toml", "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set("toml", "PROMPT_GATE_OVERRIDE", "false")
    layers.set("toml", "OLLAMA_MODEL", "m")
    assert _run("config", "set", "PROMPT_OUTPUT", "clipboard").exit_code == 0
    assert _table() == {
        "config_version": 1,
        "OPENROUTER_ENDPOINT": "deepinfra/fp4",
        "PROMPT_GATE_OVERRIDE": False,
        "OLLAMA_MODEL": "m",
        "PROMPT_OUTPUT": "clipboard",
    }
    settings = ConfigLayers.resolve().settings()
    assert (settings.openrouter_endpoint, settings.gate_override) == ("deepinfra/fp4", False)


# An old name whose value is no setting text stays where it is, still reported.
def test_a_save_leaves_an_old_name_holding_a_section(layers: Layers) -> None:
    toml = layers.saved_mode()
    toml.write_text('OLLAMA_MODEL = "m"\n[ANTHROPIC_EFFORT]\nx = 1\n', "utf-8")
    assert _run("config", "set", "OLLAMA_MODEL", "n").exit_code == 0
    assert _table()["ANTHROPIC_EFFORT"] == {"x": 1}
    assert "ANTHROPIC_REASONING_EFFORT" not in _table()


# The digest check still refuses a write over an edit made since the read, naming an old name.
def test_a_stale_edit_of_an_old_name_is_refused(layers: Layers) -> None:
    toml = layers.saved_mode()
    layers.set("toml", "OLLAMA_MODEL", "m")
    snapshot = config_store.read_settings()
    toml.write_text('OLLAMA_MODEL = "m"\nANTHROPIC_EFFORT = "max"\n', "utf-8")
    with pytest.raises(config_store.StaleEditError) as exc:
        config_store.save_settings(snapshot, {"PROMPT_OUTPUT": "clipboard"})
    assert exc.value.changed == ("ANTHROPIC_EFFORT",)


# SavedSettings.values (what setup reads back) shows an old name as its new one.
def test_saved_values_show_the_new_name(layers: Layers) -> None:
    layers.saved_mode()
    layers.set("toml", "OPENROUTER_PRO_PROVIDER", "anthropic")
    assert config_store.read_settings().values == {"OPENROUTER_PRO_ENDPOINT": "anthropic"}


# `config validate` shows an old name as a note and exits 0; `config show` warns of it.
@pytest.mark.parametrize("layer", LAYERS)
def test_config_validate_notes_an_old_name(layers: Layers, layer: str) -> None:
    layers.set(layer, "OPENROUTER_PRO_PROVIDER", "anthropic")
    result = _run("config", "validate")
    assert result.exit_code == 0, result.output
    label = common.source_label(layers.source(layer))
    assert result.stdout == (
        f"note: {label}: OPENROUTER_PRO_PROVIDER {WHERE[layer]} is now OPENROUTER_PRO_ENDPOINT; "
        "the old name works until 0.30.0\n"
        "The settings are valid.\n"
    )
    shown = _run("config", "show")
    assert shown.exit_code == 0
    assert "OPENROUTER_PRO_PROVIDER" in shown.stderr
    assert "\nOPENROUTER_PRO_ENDPOINT " in shown.stdout
    assert "\nOPENROUTER_PRO_PROVIDER " not in shown.stdout


# An old name beside a real problem: validate still exits 4 for the problem alone.
def test_config_validate_still_fails_on_a_problem(layers: Layers) -> None:
    layers.set("environ", "ANTHROPIC_EFFORT", "high")
    layers.set("environ", "PROMPT_TIMEOUT_SECONDS", "0")
    result = _run("config", "validate")
    assert result.exit_code == common.PROBLEMS
    assert result.stdout.count("problem: ") == 2  # improve would stop, and the finding
    assert "note: environment: ANTHROPIC_EFFORT in the environment" in result.stdout


# doctor: the config check warns of an old name (never fails), its JSON keeps its shape, and
# the exit code is what it would be without the old name.
def test_doctor_warns_of_an_old_name(layers: Layers, monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import deploy

    monkeypatch.setattr(deploy, "run_command", FakeRunner())
    args = ["doctor", "--json", "--no-clipboard", "--launcher", LAUNCHER]
    before = _run(*args)
    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "false")
    check = doctor._config_check(ConfigLayers.resolve(strict=False), None)
    assert (check.status, check.message) == (doctor.WARN, "1 finding(s); run `config validate`")
    after = _run(*args)
    assert after.exit_code == before.exit_code
    data = json.loads(after.stdout)
    assert data["schema_version"] == 1
    config_check = data["checks"]["config"]
    assert tuple(config_check["data"]) == doctor.DATA_KEYS["config"]
    assert config_check["status"] == "warn"
    assert config_check["data"]["findings"] == [
        {
            "source": "env",
            "message": "ALLOW_CLOUD_OVERRIDE in the environment is now PROMPT_GATE_OVERRIDE; "
            "the old name works until 0.30.0",
            "warning": True,
        }
    ]
    assert config_check["data"]["valid"] is True


# --- review round 1 -----------------------------------------------------------------------


# After a save, an old name in the environment still outranks it: `config set` with either
# name warns, naming the variable that is set (#403 review, M1).
@pytest.mark.parametrize("given", ["old", "new"])
@pytest.mark.parametrize("old", list(ALIASES))
def test_a_save_warns_of_an_old_name_in_the_environment(
    layers: Layers, old: str, given: str
) -> None:
    new = ALIASES[old]
    layers.saved_mode()
    layers.set("environ", old, VALUES[old][0])
    result = _run("config", "set", old if given == "old" else new, OTHER[old][0])
    assert result.exit_code == 0, result.output
    assert (
        f"the environment variable {old} (the old name of {new}) is set and overrides the "
        "saved value"
    ) in result.stderr
    assert _value(new) == VALUES[old][1]


# Both names in the environment: the warning names the new one, which wins there.
def test_a_save_warning_names_the_new_variable_when_both_are_set(layers: Layers) -> None:
    from promptmend import settings_service

    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set("environ", "PROMPT_GATE_OVERRIDE", "true")
    assert settings_service.env_override("ALLOW_CLOUD_OVERRIDE") == (
        "the environment variable PROMPT_GATE_OVERRIDE is set and overrides the saved value"
    )


# The interface and setup show after_save()'s warnings: they hold the old name's too.
def test_after_save_warns_of_an_old_name(layers: Layers) -> None:
    from promptmend import settings_service

    assert settings_service.after_save("PROMPT_GATE_OVERRIDE") == []
    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "true")
    assert settings_service.after_save("PROMPT_GATE_OVERRIDE") == [
        "the environment variable ALLOW_CLOUD_OVERRIDE (the old name of PROMPT_GATE_OVERRIDE) "
        "is set and overrides the saved value"
    ]


# The gate case end to end: the environment's old true stays in force after saving the new
# false, and the save says so.
def test_saving_the_gate_closed_warns_while_the_old_name_keeps_it_open(
    layers: Layers, keyed: None, fake_http: FakeHttp
) -> None:
    layers.saved_mode()
    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "true")
    result = _run("config", "set", "PROMPT_GATE_OVERRIDE", "false")
    assert result.exit_code == 0
    assert "ALLOW_CLOUD_OVERRIDE (the old name of PROMPT_GATE_OVERRIDE)" in result.stderr
    assert _table()["PROMPT_GATE_OVERRIDE"] is False
    assert ConfigLayers.resolve().settings().gate_override is True
    assert _opens(fake_http)


# A new name config.toml holds as a section still drops its old name there: the old true
# never applies, in repair mode either, and the finding says it is ignored (L1).
def test_a_broken_new_name_in_config_toml_drops_the_old_one(layers: Layers) -> None:
    toml = layers.saved_mode()
    toml.write_text("ALLOW_CLOUD_OVERRIDE = true\n[PROMPT_GATE_OVERRIDE]\nx = 1\n", "utf-8")
    with pytest.raises(ValueError, match=r"PROMPT_GATE_OVERRIDE in config\.toml must be text"):
        ConfigLayers.resolve()
    repair = ConfigLayers.resolve(strict=False)
    assert repair.settings().gate_override is False
    assert repair.entries["PROMPT_GATE_OVERRIDE"].source == config.DEFAULT_SOURCE
    (warning,) = [f for f in repair.findings if f.warning]
    assert "so ALLOW_CLOUD_OVERRIDE is ignored there" in warning.message


# An empty new name beside an old true in one layer never yields the old true: strict mode
# fails on the empty value, repair mode falls back past the layer (L1).
@pytest.mark.parametrize("layer", LAYERS)
def test_an_empty_new_name_beside_an_old_true(layers: Layers, layer: str) -> None:
    layers.set(layer, "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set(layer, "PROMPT_GATE_OVERRIDE", "")
    with pytest.raises(ValueError, match=r"^PROMPT_GATE_OVERRIDE must be true or false"):
        ConfigLayers.resolve()
    repair = ConfigLayers.resolve(strict=False)
    assert repair.settings().gate_override is False
    (warning,) = [f for f in repair.findings if f.warning]
    assert "so ALLOW_CLOUD_OVERRIDE is ignored there" in warning.message


# A new name on a .env line merged into the next drops its old name too.
def test_a_merged_new_name_in_the_env_file_drops_the_old_one(layers: Layers) -> None:
    layers.set("dotenv", "ALLOW_CLOUD_OVERRIDE", "true")
    layers.set("dotenv", "PROMPT_GATE_OVERRIDE", "falseOLLAMA_MODEL=m")
    repair = ConfigLayers.resolve(strict=False)
    assert repair.settings().gate_override is False


# The old-name warning is for `config show`, `config validate`, doctor and the interface; a
# command a CI job runs every time says nothing about it on stderr (L2). A real problem is
# still reported everywhere.
def test_only_the_settings_commands_warn_of_an_old_name(layers: Layers) -> None:
    from promptmend import deploy

    layers.set("environ", "ALLOW_CLOUD_OVERRIDE", "false")
    for args in (["stats"], ["history", "last"], ["config", "get", "PROMPT_OUTPUT"]):
        result = _run(*args)
        assert result.exit_code == 0, (args, result.output)
        assert "ALLOW_CLOUD_OVERRIDE" not in result.stderr, args
    assert "ALLOW_CLOUD_OVERRIDE in the environment" in _run("config", "show").stderr
    assert "ALLOW_CLOUD_OVERRIDE in the environment" in _run("config", "validate").stdout
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(deploy, "run_command", FakeRunner())
        plain = _run("doctor", "--no-clipboard", "--launcher", LAUNCHER)
    assert "ALLOW_CLOUD_OVERRIDE in the environment" in plain.stdout
    layers.set("environ", "PROMPT_TIMEOUT_SECONDS", "0")
    for args in (["stats"], ["history", "last"], ["config", "get", "PROMPT_OUTPUT"]):
        assert "PROMPT_TIMEOUT_SECONDS must be" in _run(*args).stderr, args
