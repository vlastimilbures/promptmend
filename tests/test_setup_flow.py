"""setup_flow.py (#282): the decisions and writes both setup flows share, driven directly (the
flows themselves are tested in test_commands.py and test_tui_setup.py)."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest
from conftest import resolved_settings

from promptmend import (
    config_files,
    config_store,
    deploy,
    paths,
    settings_service,
    setup_flow,
    setup_guide,
)

KEY = "sk-or-v1-" + "ab12" * 16


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Saved mode: config.toml and the secrets file are read (conftest's per-test dir)."""
    monkeypatch.delenv("PROMPTMEND_ENV")
    return paths.user_config_dir()


def _settings_file() -> Path:
    return config_store.read_settings().path


def test_history_line() -> None:
    assert setup_guide.history_line(False) == "Usage history is off; nothing is recorded."
    assert setup_guide.history_line(True).startswith("Usage history is on: metadata only")


# The advice to switch the history off is true in both modes (#396): `config set` normally;
# with PROMPTMEND_ENV set, where `config set` refuses, the line to add to that file (never its
# path, never "your .env" outside legacy mode). One source for stats, setup and the screens.
def test_history_off_advice_follows_the_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend.commands import usage

    command = "`promptmend config set PROMPT_HISTORY false`"
    in_file = "add PROMPT_HISTORY=false to the .env that PROMPTMEND_ENV names"
    assert settings_service.history_off(legacy=False) == command
    assert settings_service.history_off(legacy=True) == in_file
    assert setup_guide.history_line(True).endswith(f"Off: {command}.")
    assert setup_guide.history_line(True, legacy=True).endswith(f"Off: {in_file}.")
    # conftest's default is legacy mode: the file PROMPTMEND_ENV names, not its path.
    legacy = usage.disclosure(resolved_settings())[-1]
    assert legacy.startswith(f"Switch it off: {in_file}; ")
    assert "config set" not in legacy
    assert str(paths.env_file_override()) not in legacy
    monkeypatch.delenv("PROMPTMEND_ENV")
    saved = usage.disclosure(resolved_settings())[-1]
    assert saved == f"Switch it off: {command}; `promptmend history reset` deletes the records."
    assert ".env" not in saved


def test_save_choice_saves_and_unsets_a_default(saved: Path) -> None:
    assert setup_flow.save_choice("PROMPT_PROVIDER", "openrouter") is None
    message = setup_flow.save_choice("PROMPT_PROVIDER", "ollama")
    assert message is not None
    assert message.startswith("PROMPT_PROVIDER=ollama saved in ")
    assert config_store.read_settings().values == {"PROMPT_PROVIDER": "ollama"}
    message = setup_flow.save_choice("PROMPT_PROVIDER", "openrouter")
    assert message is not None
    assert "back to the built-in PROMPT_PROVIDER=openrouter" in message
    assert config_store.read_settings().values == {}
    assert setup_flow.choice_command("PROMPT_PROFILE", "default") == ["unset", "PROMPT_PROFILE"]
    assert setup_flow.choice_command("PROMPT_PROFILE", "general") == [
        "set",
        "PROMPT_PROFILE",
        "general",
    ]


def test_local_only_follows_the_answer(saved: Path) -> None:
    """#390: local saves PROMPT_LOCAL_ONLY=true; cloud and both remove it again, so its
    default applies; an unchanged answer writes nothing."""
    settings = settings_service.load_layers()[1]
    assert setup_flow.current_use(settings) == "cloud"
    assert [setup_flow.local_only_value(use) for use in setup_guide.USES] == [
        "false",
        "true",
        "false",
    ]
    assert setup_flow.save_choice("PROMPT_LOCAL_ONLY", "false") is None
    message = setup_flow.save_choice("PROMPT_LOCAL_ONLY", "true")
    assert message is not None
    assert message.startswith("PROMPT_LOCAL_ONLY=true saved in ")
    settings = settings_service.load_layers()[1]
    assert settings.local_only
    assert setup_flow.current_use(settings) == "local"
    assert setup_flow.save_choice("PROMPT_LOCAL_ONLY", "true") is None
    message = setup_flow.save_choice("PROMPT_LOCAL_ONLY", "false")
    assert message is not None
    assert "back to the built-in PROMPT_LOCAL_ONLY=false" in message
    assert "PROMPT_LOCAL_ONLY" not in config_store.read_settings().table


def test_output_choice_saves_and_unsets(saved: Path) -> None:
    message = setup_flow.save_choice("PROMPT_OUTPUT", "clipboard")
    assert message is not None
    assert setup_flow.current_choice("PROMPT_OUTPUT") == "clipboard"
    assert setup_flow.save_choice("PROMPT_OUTPUT", "paste") is not None
    assert config_store.read_settings().values == {}


def _file() -> dict[str, object]:
    return {k: v for k, v in config_store.read_settings().table.items() if k != "config_version"}


def test_save_choice_writes_the_answer_whatever_the_environment_says(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """config.toml is what the deployed triggers read (Espanso does not start from the
    shell): an environment variable that already says true must not keep "local" unsaved."""
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "true")
    message = setup_flow.save_choice("PROMPT_LOCAL_ONLY", "true")
    assert message is not None
    assert message.startswith("PROMPT_LOCAL_ONLY=true saved in ")
    assert "the environment variable PROMPT_LOCAL_ONLY is set and overrides" in message
    assert _file() == {"PROMPT_LOCAL_ONLY": True}
    # Held by the file now: unchanged.
    assert setup_flow.save_choice("PROMPT_LOCAL_ONLY", "true") is None


def test_save_choice_removes_a_saved_value_the_environment_hides(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_store.save_settings(config_store.read_settings(), {"PROMPT_LOCAL_ONLY": "true"})
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", "false")
    message = setup_flow.save_choice("PROMPT_LOCAL_ONLY", "false")
    assert message is not None
    assert message.startswith("PROMPT_LOCAL_ONLY removed from ")
    assert _file() == {}


def test_save_choice_never_pins_a_default(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A default answer removes the file's entry, never writes it, even while an environment
    variable makes another value apply (a pinned default would not beat it either)."""
    for name, default, other in (
        ("PROMPT_LOCAL_ONLY", "false", "true"),
        ("PROMPT_OUTPUT", "paste", "clipboard"),
        ("PROMPT_PROFILE", "default", "general"),
        ("PROMPT_PROVIDER", "openrouter", "ollama"),
    ):
        monkeypatch.setenv(name, other)
        assert setup_flow.save_choice(name, default) is None
        config_store.save_settings(config_store.read_settings(), {name: other})
        message = setup_flow.save_choice(name, default)
        assert message is not None
        assert "applies" not in message
        assert f"the environment variable {name} is set and overrides" in message
        assert _file() == {}


def test_key_provider_follows_the_answer() -> None:
    settings = settings_service.load_layers()[1]
    assert setup_flow.key_provider("local", settings) is None
    assert setup_flow.key_provider("cloud", settings) == "openrouter"
    assert setup_flow.key_provider("both", settings) == "openrouter"


def test_create_settings_file_writes_an_empty_one_once(saved: Path) -> None:
    assert setup_flow.create_settings_file() == _settings_file()
    assert config_files.is_file(_settings_file())
    assert setup_flow.create_settings_file() is None


def test_choice_value_and_profile() -> None:
    settings = settings_service.load_layers()[1]
    assert setup_flow.choice_value("PROMPT_PROVIDER", settings) == settings.provider
    local = dataclasses.replace(settings, local_only=True)
    assert setup_flow.choice_value("PROMPT_LOCAL_ONLY", local) == "true"
    setup_flow.check_profile("general", ())
    with pytest.raises(ValueError, match="nosuch"):
        setup_flow.check_profile("nosuch", ())


# The Profile step's setting follows the answer (#404): PROMPT_LOCAL_PROFILE after local, where
# empty is valid (PROMPT_PROFILE then applies), PROMPT_PROFILE after cloud or both.
def test_profile_setting_follows_the_answer(saved: Path) -> None:
    assert setup_guide.profile_setting(setup_guide.LOCAL) == "PROMPT_LOCAL_PROFILE"
    assert setup_guide.profile_setting(setup_guide.CLOUD) == "PROMPT_PROFILE"
    assert setup_guide.profile_setting(setup_guide.BOTH) == "PROMPT_PROFILE"
    assert setup_guide.profile_setting(None) == "PROMPT_PROFILE"
    setup_flow.check_profile("", (), "PROMPT_LOCAL_PROFILE")
    with pytest.raises(ValueError, match="Unknown profile"):
        setup_flow.check_profile("", ())
    with pytest.raises(ValueError, match="nosuch"):
        setup_flow.check_profile("nosuch", (), "PROMPT_LOCAL_PROFILE")
    saved.mkdir(parents=True, exist_ok=True)
    _settings_file().write_text('PROMPT_LOCAL_PROFILE = "default"\n', "utf-8")
    shown = setup_flow.saved_settings(settings_service.load_layers()[1])
    assert (shown.profile, shown.local_profile) == ("default", "default")
    assert setup_flow.picked_profile(setup_guide.LOCAL, shown, None) == "default"
    assert setup_flow.picked_profile(setup_guide.LOCAL, shown, "general") == "general"
    assert setup_flow.picked_profile(setup_guide.CLOUD, shown, None) == "default"
    local = setup_flow.with_profile(shown, "PROMPT_LOCAL_PROFILE", "x")
    assert (local.profile, local.local_profile) == ("default", "x")
    cloud = setup_flow.with_profile(shown, "PROMPT_PROFILE", "x")
    assert (cloud.profile, cloud.local_profile) == ("x", "default")
    # Saving its default removes it; another value is saved under its own name only.
    message = setup_flow.save_choice("PROMPT_LOCAL_PROFILE", "general")
    assert message is not None
    assert "PROMPT_LOCAL_PROFILE" not in config_store.read_settings().values
    assert setup_flow.save_choice("PROMPT_LOCAL_PROFILE", "general") is None


def test_env_overrides_name_the_local_profile(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "default")
    layers, settings = settings_service.load_layers()
    over = setup_flow.env_overrides(layers, setup_flow.saved_settings(settings))
    assert over == {"PROMPT_LOCAL_PROFILE": "default"}


def test_keys(saved: Path) -> None:
    layers, settings = settings_service.load_layers()
    rows = setup_flow.needed_keys(layers, settings, "cloud")
    assert [row.name for row in rows] == ["OPENROUTER_API_KEY"]
    assert all(row.needed for row in rows)
    # The keys follow the answer, not an effective PROMPT_LOCAL_ONLY that disagrees with it.
    assert setup_flow.needed_keys(layers, settings, "local") == []
    local = dataclasses.replace(settings, local_only=True)
    assert [row.name for row in setup_flow.needed_keys(layers, local, "both")] == [
        "OPENROUTER_API_KEY"
    ]
    message = setup_flow.save_keys([("OPENROUTER_API_KEY", KEY)])
    assert message.startswith("OPENROUTER_API_KEY saved")
    assert KEY not in message
    assert settings_service.load_layers()[0].entries["OPENROUTER_API_KEY"].value == KEY
    assert not _settings_file().exists()  # a key never goes in config.toml


def test_save_key_refused_in_legacy_mode() -> None:
    with pytest.raises(settings_service.ServiceError):
        setup_flow.save_keys([("OPENROUTER_API_KEY", KEY)])


def test_read_plan_install_and_in_sync(tmp_path: Path) -> None:
    root = tmp_path / "espanso"
    (root / "match").mkdir(parents=True)
    plan, fallback = setup_flow.read_plan(str(root), "/bin/pm")
    assert fallback is None
    assert not plan.in_sync
    outcome = deploy.apply(plan)
    assert outcome.changed
    plan, _ = setup_flow.read_plan(str(root), "/bin/pm")
    assert plan.in_sync
    # Another folder's entries, its folder gone: only those are left to drop.
    old = tmp_path / "old-espanso"
    (old / "match").mkdir(parents=True)
    deploy.apply(setup_flow.read_plan(str(old), "/bin/pm")[0])
    shutil.rmtree(old)
    plan, _ = setup_flow.read_plan(str(root), "/bin/pm")
    assert plan.only_forgets
    assert plan.in_sync
    assert deploy.apply(plan).lines
    assert setup_flow.read_plan(str(root), "/bin/pm")[0].is_noop


def test_read_plan_refuses_a_key_in_an_option(tmp_path: Path) -> None:
    # settings_service.refuse_key()'s usage error; `setup --espanso-dir`/`--launcher` give its
    # text as Click's (commands.common.no_key()).
    with pytest.raises(settings_service.ServiceError, match="--espanso-dir looks like a key") as e:
        setup_flow.read_plan(KEY, "/bin/pm")
    assert e.value.usage
    with pytest.raises(settings_service.ServiceError, match="--launcher looks like a key"):
        setup_flow.read_plan(str(tmp_path), KEY)


def test_read_plan_finds_espanso(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        deploy, "locate_espanso_dir", lambda: deploy.EspansoDir(tmp_path, "no answer")
    )
    monkeypatch.setattr(deploy, "resolve_launcher", lambda: deploy.Launcher(Path("/bin/pm"), "uv"))
    plan, fallback = setup_flow.read_plan(None, None)
    assert plan.espanso_dir == tmp_path.resolve()
    assert fallback == "no answer"


def test_setup_reports_a_failed_settings_step(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end: the first choice's line on stdout, then the failure on stderr, exit 1."""
    from typer.testing import CliRunner

    from promptmend.cli import app

    real = config_store.save_settings
    writes: list[object] = []

    def second_fails(*args: object, **kwargs: object) -> config_store.SavedSettings:
        writes.append(args)
        if len(writes) == 2:
            raise config_store.ConfigStoreError("disk full")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(config_store, "save_settings", second_fails)
    args = ["--use", "local", "--profile", "default", "--no-deploy", "--no-smoke-test"]
    result = CliRunner().invoke(app, ["setup", "--non-interactive", *args])
    assert result.exit_code == 1, result.output
    assert "  PROMPT_LOCAL_ONLY=true saved in " in result.stdout
    assert "PROMPT_PROFILE" not in result.stdout.split("saved in ")[1].split("API keys")[0]
    assert "  failed: disk full" in result.stderr
    assert "settings failed" in result.stderr


def test_setup_reports_a_setting_it_refuses_to_remove(saved: Path) -> None:
    """A ServiceError: the answer is the default, but config.toml holds a section there."""
    from typer.testing import CliRunner

    from promptmend.cli import app

    saved.mkdir(parents=True, exist_ok=True)
    _settings_file().write_text("[PROMPT_OUTPUT]\nx = 1\n", "utf-8")
    args = ["--output", "paste", "--no-deploy", "--no-smoke-test"]
    result = CliRunner().invoke(app, ["setup", "--non-interactive", *args])
    assert result.exit_code == 1, result.output
    assert "  failed: 'PROMPT_OUTPUT' in " in result.stderr
    assert "is a section, not a setting" in result.stderr
    assert "setup did not finish: settings failed" in result.stderr


def test_setup_reports_a_settings_file_it_cannot_create(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from promptmend.cli import app

    def refuse(*_: object) -> None:
        raise config_store.ConfigStoreError("read-only")

    monkeypatch.setattr(config_store, "save_settings", refuse)
    args = ["setup", "--non-interactive", "--no-deploy", "--no-smoke-test"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1, result.output
    assert "  failed: read-only" in result.stderr
