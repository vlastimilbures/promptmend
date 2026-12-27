"""setup_guide.py: what setup says, from settings and triggers alone (no Textual)."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from promptmend import assets, deploy, doctor, settings_service, setup_guide
from promptmend.config import Settings


def _settings(**kw: Any) -> Settings:
    return dataclasses.replace(settings_service.load_layers()[1], **kw)


def test_steps_ask_cloud_or_local_first_and_never_the_provider() -> None:
    assert list(setup_guide.STEPS) == [
        "welcome",
        "use",
        "keys",
        "profile",
        "output",
        "espanso",
        "test",
        "done",
    ]
    assert setup_guide.STEPS["use"] == "Cloud or local"
    assert "provider" not in setup_guide.STEPS


def _trigger(name: str, provider: str) -> assets.Trigger:
    return assets.Trigger(name, "x.yml", True, "improve", provider)


# Another match set than the shipped one: a label typed in rather than derived fails here.
OTHER = [_trigger("-a-", "anthropic"), _trigger("-o-", "openai"), _trigger("-l-", "lmstudio")]


def test_use_choices_name_the_triggers_from_the_match_files() -> None:
    choices = setup_guide.use_choices(assets.triggers(), _settings())
    assert [c.value for c in choices] == list(setup_guide.USES)
    by = {c.value: c for c in choices}
    assert (by["cloud"].title, by["cloud"].detail) == (
        "Cloud (OpenRouter)",
        "-i- -iok- -ip- -if- · the draft leaves; needs a key",
    )
    assert (by["local"].title, by["local"].detail) == (
        "Local (Ollama, LM Studio)",
        "-il- -ilm- · PROMPT_LOCAL_ONLY=true: the rest refuse",
    )
    assert (by["both"].title, by["both"].detail) == (
        "Both",
        "every trigger above; needs the cloud key",
    )
    # Cloud and both are not stored: none is current unless PROMPT_LOCAL_ONLY is true.
    assert not any(c.current for c in choices)
    choices = setup_guide.use_choices(assets.triggers(), _settings(local_only=True))
    assert [c.value for c in choices if c.current] == ["local"]
    other = {c.value: c for c in setup_guide.use_choices(OTHER, _settings())}
    assert other["cloud"].title == "Cloud (Anthropic, OpenAI)"
    assert other["cloud"].detail.startswith("-a- -o- · ")
    assert other["local"].title == "Local (LM Studio)"
    assert other["local"].detail.startswith("-l- · ")


def test_local_note_names_what_is_refused_and_what_to_use() -> None:
    assert setup_guide.local_note(assets.triggers(), _settings()) == (
        "Local saves PROMPT_LOCAL_ONLY=true: -i-, -iok-, -ip- and -if- then paste a refusal "
        "instead of sending your draft to OpenRouter. Use -il- (Ollama) or -ilm- (LM Studio). "
        "Cloud or Both turns it off again."
    )
    assert setup_guide.local_note(OTHER, _settings(), headless=True) == (
        "Local saves PROMPT_LOCAL_ONLY=true: -a- and -o- then paste a refusal instead of "
        "sending your draft to Anthropic and OpenAI. Use -l- (LM Studio). `--use cloud` or "
        "`--use both` turns it off again."
    )


def test_local_note_follows_where_a_local_server_is() -> None:
    """A non-loopback Ollama leaves the machine (factory.leaves_machine()), so local refuses
    -il- too and the note does not offer it."""
    settings = _settings(ollama_base_url="http://192.0.2.7:11434")
    note = setup_guide.local_note(assets.triggers(), settings)
    assert (
        "-if- and -il- then paste a refusal instead of sending your draft to OpenRouter and "
        "Ollama." in note
    )
    assert " Use -ilm- (LM Studio). " in note
    by = {c.value: c for c in setup_guide.use_choices(assets.triggers(), settings)}
    assert by["cloud"].title == "Cloud (OpenRouter, Ollama)"
    assert by["local"].title == "Local (LM Studio)"
    assert by["local"].detail.startswith("-ilm- · ")
    every_one = _settings(
        ollama_base_url="http://192.0.2.7:11434", lmstudio_base_url="http://192.0.2.7:1234/v1"
    )
    note = setup_guide.local_note(assets.triggers(), every_one)
    assert (
        " No trigger stays on this computer (OLLAMA_BASE_URL points to another computer; "
        "LMSTUDIO_BASE_URL points to another computer). " in note
    )
    assert "Use " not in note
    by = {c.value: c for c in setup_guide.use_choices(assets.triggers(), every_one)}
    assert (by["local"].title, by["local"].detail) == (
        "Local (none)",
        "no trigger stays on this computer; every one would refuse",
    )
    cloud_model = setup_guide.local_note(
        [_trigger("-l-", "ollama")], _settings(ollama_model="gpt-oss:120b-cloud")
    )
    assert "(OLLAMA_MODEL is a cloud model)" in cloud_model
    assert setup_guide.local_note([], _settings()).startswith(
        "Local saves PROMPT_LOCAL_ONLY=true. No trigger stays on this computer. "
    )


def test_smoke_runs_follow_the_answer_not_the_provider() -> None:
    triggers = assets.triggers()
    settings = _settings(provider="anthropic")
    cloud = setup_guide.SmokeRun("-i-", "openrouter")
    local = setup_guide.SmokeRun("-il-", "ollama")
    assert setup_guide.smoke_runs("cloud", triggers, settings) == [cloud]
    assert setup_guide.smoke_runs("local", triggers, settings) == [local]
    assert setup_guide.smoke_runs("both", triggers, settings) == [cloud, local]
    # No trigger on that path: the cloud path itself, and no local run at all.
    assert setup_guide.smoke_runs("both", [], settings) == [
        setup_guide.SmokeRun(None, "openrouter"),
        setup_guide.SmokeRun(None, None),
    ]


def test_the_local_run_is_one_that_local_leaves_usable() -> None:
    """The local run follows factory.leaves_machine(), as PROMPT_LOCAL_ONLY and the note do:
    a remote Ollama or an Ollama cloud model is skipped for -ilm-, never tested as -il-."""
    triggers = assets.triggers()
    lmstudio = [setup_guide.SmokeRun("-ilm-", "lmstudio")]
    remote = _settings(ollama_base_url="https://ollama.example.com")
    assert setup_guide.smoke_runs("local", triggers, remote) == lmstudio
    cloud_model = _settings(ollama_model="gpt-oss:120b-cloud")
    assert setup_guide.smoke_runs("local", triggers, cloud_model) == lmstudio
    nothing = _settings(
        ollama_base_url="https://ollama.example.com", lmstudio_base_url="https://lm.example.com/v1"
    )
    runs = setup_guide.smoke_runs("local", triggers, nothing)
    assert runs == [setup_guide.SmokeRun(None, None)]
    assert setup_guide.smoke_intro(runs) == (
        "Nothing runs on the local path: no trigger stays on this computer with your settings."
    )
    both = setup_guide.smoke_runs("both", triggers, nothing)
    assert setup_guide.smoke_intro(both).endswith(
        "reads its settings. Nothing runs on the local path: no trigger stays on this "
        "computer with your settings."
    )
    assert setup_guide.smoke_result(runs[0], True, "") == (
        f"local: not run: {setup_guide.NO_LOCAL_TRIGGER}: point a local server's base URL "
        "(OLLAMA_BASE_URL, LMSTUDIO_BASE_URL) back to this computer, with a local model, or "
        "answer cloud (`--use cloud`)"
    )


def test_local_note_says_what_is_true_now() -> None:
    triggers = assets.triggers()
    assert setup_guide.local_note(triggers, _settings()).startswith(
        "Local saves PROMPT_LOCAL_ONLY=true: -i-, -iok-, -ip- and -if- then paste"
    )
    already = setup_guide.local_note(triggers, _settings(local_only=True), already=True)
    assert already.startswith("PROMPT_LOCAL_ONLY=true is set: -i-, -iok-, -ip- and -if- paste")
    assert "Local saves" not in already
    legacy = setup_guide.local_note(triggers, _settings(), legacy="/x/.env")
    assert legacy.startswith(
        "Local needs PROMPT_LOCAL_ONLY=true, which this setup cannot save: add it to /x/.env. "
        "Then -i-, -iok-, -ip- and -if- paste a refusal"
    )
    assert "Cloud or both" not in legacy
    assert setup_guide.local_note([], _settings(), already=True).startswith(
        "PROMPT_LOCAL_ONLY=true is set. No trigger"
    )
    assert setup_guide.local_note([], _settings(), legacy="/x/.env") == (
        "Local needs PROMPT_LOCAL_ONLY=true, which this setup cannot save: add it to /x/.env. "
        "No trigger stays on this computer."
    )


def test_a_remote_ollama_is_not_called_a_cloud_api() -> None:
    settings = _settings(ollama_base_url="https://ollama.example.com")
    cloud = setup_guide.use_choices(assets.triggers(), settings)[0]
    assert (cloud.title, cloud.detail) == (
        "Cloud (OpenRouter, Ollama)",
        "-i- -iok- -ip- -if- -il- · the draft leaves; needs a key",
    )


def test_next_step_names_a_trigger_the_answer_leaves_usable() -> None:
    triggers = assets.triggers()
    assert "type -i- and wait without typing or switching windows. The rewrite replaces the" in (
        setup_guide.next_step("cloud", triggers, _settings())
    )
    assert "type -i- " in setup_guide.next_step("both", triggers, _settings())
    local = setup_guide.next_step("local", triggers, _settings(local_only=True))
    assert "type -il- " in local
    assert "-i- " not in local
    remote = _settings(local_only=True, ollama_base_url="https://ollama.example.com")
    assert "type -ilm- " in setup_guide.next_step("local", triggers, remote)
    clipboard = setup_guide.next_step("cloud", triggers, _settings(output="clipboard"))
    assert "replaces the trigger" not in clipboard
    assert "The rewrite then waits on the clipboard: paste it where you want it." in clipboard
    nothing = _settings(
        ollama_base_url="https://ollama.example.com", lmstudio_base_url="https://lm.example.com/v1"
    )
    assert setup_guide.next_step("local", triggers, nothing).startswith("Nothing to try yet: ")


def test_next_step_goes_by_the_local_server_that_is_there() -> None:
    local = _settings(local_only=True)

    def step(ollama: bool, lmstudio: bool) -> str:
        servers = {"ollama": {"answers": ollama}, "lmstudio": {"answers": lmstudio}}
        check = doctor.Check("local_servers", doctor.INFO, "says so", {"servers": servers})
        model = setup_guide.model_row("local", assets.triggers(), local, check)
        assert model is not None
        return setup_guide.next_step("local", assets.triggers(), local, [model], check)

    assert step(True, True).startswith("Try it: ")
    assert "type -il- " in step(True, True)
    assert step(False, True).startswith("Try it: ")
    assert "type -ilm- " in step(False, True)
    assert step(False, False).startswith("First fix Local model (✗ above). Then try it: ")


def test_persona_hint_only_while_the_chosen_profile_would_use_one() -> None:
    hint = (
        "Optional: your role can open each golden-template rewrite: "
        '`promptmend config set PROMPT_PERSONA "I am working as [role]"`.'
    )
    plain = _settings()  # default for the cloud triggers, general (no persona) for the local
    assert setup_guide.persona_hint("cloud", plain, None) == hint
    assert setup_guide.persona_hint("both", plain, None) == hint
    assert setup_guide.persona_hint("local", plain, None) is None
    assert setup_guide.persona_hint("local", _settings(local_profile="default"), None) == hint
    assert setup_guide.persona_hint("cloud", _settings(profile="general"), None) is None
    assert setup_guide.persona_hint("cloud", _settings(persona="I am a tester."), None) is None
    assert setup_guide.persona_hint("cloud", plain, "/x/.env") is None


def test_use_problem_names_an_environment_variable() -> None:
    assert setup_guide.use_problem(_settings(local_only=True), "local") is None
    assert setup_guide.use_problem(_settings(), "cloud") is None
    assert setup_guide.use_problem(_settings(), "local", from_env=True) == (
        "local, but the environment variable PROMPT_LOCAL_ONLY overrides the saved value, so "
        "the cloud triggers still send drafts off this computer wherever it is set: remove it "
        "from the environment"
    )
    assert setup_guide.use_problem(_settings(local_only=True), "both", from_env=True) == (
        "both, but the environment variable PROMPT_LOCAL_ONLY overrides the saved value, so "
        "the cloud triggers refuse wherever it is set: remove it from the environment"
    )
    row = setup_guide.done_rows(_settings(), "local", [], None, None, from_env=True)[0]
    assert not row.ok
    assert "config set" not in row.text
    assert row.text.endswith("remove it from the environment")


def test_smoke_intro_and_result_name_the_trigger() -> None:
    cloud = setup_guide.SmokeRun("-i-", "openrouter")
    local = setup_guide.SmokeRun("-il-", "ollama")
    assert setup_guide.smoke_intro([cloud, local]).startswith(
        "Runs `promptmend improve --provider openrouter` (the path -i- takes) and "
        "`promptmend improve --provider ollama` (the path -il- takes) against a stub server "
        "on 127.0.0.1"
    )
    assert "(no active trigger takes it)" in setup_guide.smoke_intro(
        [setup_guide.SmokeRun(None, "ollama")]
    )
    # Its promise: no provider is called and the real key is never sent.
    assert setup_guide.smoke_intro([cloud]).endswith(
        "against a stub server on 127.0.0.1 that answers like the provider. No provider is "
        "called and your real key is never sent; it checks that the CLI starts and reads its "
        "settings."
    )
    assert setup_guide.smoke_result(cloud, True, "ok") == "-i- (openrouter): passed: ok"
    assert setup_guide.smoke_result(local, False, "down") == "-il- (ollama): failed: down"
    assert setup_guide.smoke_result(setup_guide.SmokeRun(None, "ollama"), True, "ok") == (
        "ollama: passed: ok"
    )


# A run with nothing to run is not run, never failed, as headless setup lists it (#456).
def test_smoke_outcome() -> None:
    assert setup_guide.smoke_outcome([True, True]) is True
    assert setup_guide.smoke_outcome([None]) is None
    assert setup_guide.smoke_outcome([True, None]) is None
    assert setup_guide.smoke_outcome([False, None]) is False
    assert setup_guide.smoke_outcome([]) is None  # nothing ran: never a pass


def test_output_step() -> None:
    intro = setup_guide.output_intro(_settings())
    assert intro.startswith(
        "Espanso shows nothing while a rewrite runs (up to 30 s, 45 s on the pro tier) and "
        "pastes it wherever the focus is when it arrives;"
    )
    assert "up to 12.5 s, 60 s" in setup_guide.output_intro(
        _settings(timeout=12.5, pro_timeout=60.0)
    )
    choices = setup_guide.output_choices(_settings())
    assert [(c.value, c.current) for c in choices] == [("paste", True), ("clipboard", False)]
    choices = setup_guide.output_choices(_settings(output="clipboard"))
    assert [c.value for c in choices if c.current] == ["clipboard"]


def test_profile_choices_mark_current() -> None:
    choices = setup_guide.profile_choices(_settings(profile="general"), [])
    assert {c.value for c in choices} >= {"default", "general"}
    assert [c.value for c in choices if c.current] == ["general"]


# PROMPT_LOCAL_PROFILE's choices mark its value; an empty one marks PROMPT_PROFILE's, which
# then applies (#404).
def test_profile_choices_for_the_local_profile() -> None:
    name = setup_guide.LOCAL_PROFILE
    settings = _settings(profile="default", local_profile="general")
    choices = setup_guide.profile_choices(settings, [], name)
    assert [c.value for c in choices if c.current] == ["general"]
    empty = setup_guide.profile_choices(_settings(profile="default", local_profile=""), [], name)
    assert [c.value for c in empty if c.current] == ["default"]
    assert setup_guide.profile_value(settings, "PROMPT_PROFILE") == "default"


# The Profile step's intro names its setting and the triggers that follow it, from the match
# files (#404).
def test_profile_intro_names_the_triggers_of_its_setting() -> None:
    triggers, settings = assets.triggers(), _settings()
    assert setup_guide.profile_intro("local", triggers, settings) == (
        "The profile is how a draft is rewritten. This step sets PROMPT_LOCAL_PROFILE, for "
        "-il- and -ilm-; -i-, -iok-, -ip- and -if- keep PROMPT_PROFILE."
    )
    for use in ("cloud", "both"):
        assert setup_guide.profile_intro(use, triggers, settings) == (
            "The profile is how a draft is rewritten. This step sets PROMPT_PROFILE, for -i-, "
            "-iok-, -ip- and -if-; -il- and -ilm- follow PROMPT_LOCAL_PROFILE."
        )
    # A trigger that names its own --profile follows no setting; with no trigger left, it says so.
    named = [dataclasses.replace(t, profile="general") for t in triggers]
    assert setup_guide.profile_intro("local", named, settings) == (
        "The profile is how a draft is rewritten. This step sets PROMPT_LOCAL_PROFILE, for no "
        "trigger."
    )
    assert setup_guide.profile_intro("cloud", named, settings).endswith("for no trigger.")


def test_done_rows_name_the_local_profile() -> None:
    settings = _settings(local_profile="default")
    row = setup_guide.done_rows(settings, "local", [], None, None)[1]
    assert (row.label, row.text) == (
        "Profile",
        "default (PROMPT_LOCAL_PROFILE, for the local triggers)",
    )
    assert setup_guide.done_rows(settings, "cloud", [], None, None)[1].text == "default"


def test_key_rows_follow_the_triggers_not_only_the_provider() -> None:
    layers, _ = settings_service.load_layers()
    rows = {
        r.name: r
        for r in setup_guide.key_rows(layers, _settings(provider="ollama"), assets.triggers())
    }
    assert rows["OPENROUTER_API_KEY"].needed
    assert "-i-" in rows["OPENROUTER_API_KEY"].triggers
    assert not rows["ANTHROPIC_API_KEY"].needed  # -ic- is commented out
    assert not rows["OPENAI_API_KEY"].needed  # -io- too
    line = setup_guide.key_line(rows["ANTHROPIC_API_KEY"])
    assert line == "ANTHROPIC_API_KEY: not set; not needed by any active trigger"
    rows = {
        r.name: r
        for r in setup_guide.key_rows(layers, _settings(provider="anthropic"), assets.triggers())
    }
    assert rows["ANTHROPIC_API_KEY"].needed
    assert "bare `promptmend improve`" in setup_guide.key_line(rows["ANTHROPIC_API_KEY"])


def test_key_rows_local_only_needs_none() -> None:
    layers, _ = settings_service.load_layers()
    rows = setup_guide.key_rows(layers, _settings(local_only=True), assets.triggers())
    assert not any(r.needed for r in rows)
    # The refused triggers are named as refused, never as needing the key.
    line = setup_guide.key_line(next(r for r in rows if r.name == "OPENROUTER_API_KEY"))
    assert line == (
        "OPENROUTER_API_KEY: not set; not needed: PROMPT_LOCAL_ONLY=true refuses -i-, -iok-, "
        "-ip-, -if-"
    )
    assert setup_guide.no_key_line(_settings(local_only=True)).startswith(
        "No key needed: PROMPT_LOCAL_ONLY=true refuses"
    )
    assert setup_guide.no_key_line(_settings()).startswith("No key needed: every active trigger")


def test_key_line_names_the_source() -> None:
    row = setup_guide.KeyRow("OPENROUTER_API_KEY", True, "file:/x/secrets.toml", ("-i-",), True)
    assert setup_guide.key_line(row) == "OPENROUTER_API_KEY: set (secrets.toml); needed by -i-"
    row = dataclasses.replace(row, source="env")
    assert "(environment variable)" in setup_guide.key_line(row)


def test_file_states_cover_every_deploy_state() -> None:
    states = {deploy.MISSING, deploy.IN_SYNC, deploy.STALE, deploy.MODIFIED, deploy.FOREIGN}
    assert set(setup_guide.FILE_STATES) == states


def _plan(tmp_path: Path) -> deploy.Plan:
    (tmp_path / "match").mkdir()
    return deploy.plan(
        tmp_path, deploy.launcher_text("/bin/pm"), deploy.Manifest(tmp_path / "manifest.json")
    )


def test_deploy_summary_and_done_rows(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    assert setup_guide.deploy_summary(plan) == (
        "Deploy writes 3 file(s) and then restarts Espanso."
    )
    assert all(words.startswith("not deployed") for _, words in setup_guide.file_rows(plan))
    key = setup_guide.KeyRow("OPENROUTER_API_KEY", False, None, ("-i-",), True)
    unused = setup_guide.KeyRow("ANTHROPIC_API_KEY", False, None, (), False)
    rows = setup_guide.done_rows(_settings(), "cloud", [key, unused], plan, None)
    assert [(r.ok, r.label, r.text) for r in rows[:3]] == [
        (True, "Triggers", "cloud"),
        (True, "Profile", "default"),
        (True, "Output", "paste"),
    ]
    assert [(r.status, r.label, r.step) for r in rows[3:]] == [
        (setup_guide.FAILED, "OPENROUTER_API_KEY", "keys"),
        (setup_guide.FAILED, "Match files", "espanso"),
        (setup_guide.UNKNOWN, "Espanso", "espanso"),
        (setup_guide.SKIPPED, "Test", "test"),  # not run: not a failure (#393)
    ]
    assert rows[6].text == "not run"
    rows = setup_guide.done_rows(_settings(), "both", [], None, False)
    assert (rows[3].status, rows[3].text) == (
        setup_guide.FAILED,
        "Espanso's folder was not found",
    )
    assert (rows[5].status, rows[5].mark) == (setup_guide.FAILED, "✗")
    assert rows[5].text.startswith("failed")
    passed = setup_guide.done_rows(_settings(), "both", [], None, True)[5]
    assert (passed.ok, passed.mark, passed.text) == (True, "✓", "passed")


def test_espanso_row_says_whether_the_triggers_can_run() -> None:
    def row(answers: dict[str, str | deploy.CommandFailure]) -> tuple[str, str]:
        check, _ = doctor.espanso_check(lambda argv: answers.get(" ".join(argv)), None)
        found = setup_guide.espanso_row(check)
        return found.status, found.text

    path, status = "espanso path config", "espanso status"
    assert row({path: "/e", status: "espanso is running"}) == (setup_guide.OK, "running")
    stopped = deploy.CommandFailure(found=True, returncode=1)
    assert row({path: "/e", status: stopped}) == (
        setup_guide.FAILED,
        "not running: `espanso start`",
    )
    assert row({}) == (
        setup_guide.FAILED,
        "not found: install it from https://espanso.org/install/ and start it",
    )
    # Not asked, or asked with no answer: never called stopped.
    for failure in (
        deploy.CommandFailure(found=True, timed_out=True),
        deploy.CommandFailure(found=True, error="no permission"),
    ):
        assert row({path: "/e", status: failure})[0] == setup_guide.UNKNOWN
        assert row({path: failure, status: failure})[0] == setup_guide.UNKNOWN
    broken = doctor.Check("espanso", doctor.FAIL, "check failed: OSError", {"config_dir": "/e"})
    assert setup_guide.espanso_row(broken).status == setup_guide.UNKNOWN
    assert setup_guide.espanso_row(None).status == setup_guide.UNKNOWN


def test_model_row_says_whether_a_local_trigger_can_run() -> None:
    triggers = assets.triggers()

    def row(
        ollama: bool | None,
        lmstudio: bool,
        missing: str | None = None,
        use: str = "local",
        **settings: str,
    ) -> str | None:
        servers = {
            "ollama": {"answers": ollama, "missing_model": missing},
            "lmstudio": {"answers": lmstudio, "missing_model": None},
        }
        check = doctor.Check("local_servers", doctor.INFO, "doctor's words", {"servers": servers})
        found = setup_guide.model_row(use, triggers, _settings(**settings), check)
        assert found is None or found.text == "doctor's words"
        return found.status if found else None

    assert row(True, False) == row(False, True, use="both") == setup_guide.OK
    assert row(False, False) == setup_guide.FAILED
    # A program on LM Studio's port does not hide the missing model.
    assert row(True, True, "qwen3:8b") == setup_guide.FAILED
    assert row(None, False) == setup_guide.UNKNOWN  # a refused URL: not asked
    # A cloud model's Ollama is no local trigger's; after cloud there is no row.
    assert row(True, False, ollama_model="m:cloud") == setup_guide.FAILED
    assert row(False, False, use="cloud") is None
    away = {"ollama_model": "m:cloud", "lmstudio_base_url": "https://lm.example.com/v1"}
    assert row(False, False, **away) is None
    # A check that failed, or none yet: nobody knows.
    broken = doctor.Check("local_servers", doctor.FAIL, "check failed: OSError")
    for check in (broken, None):
        unknown = setup_guide.model_row("local", triggers, _settings(), check)
        assert unknown is not None
        assert unknown.status == setup_guide.UNKNOWN


def test_key_line_says_where_to_get_an_openrouter_key_only_when_it_is_asked_for() -> None:
    asked = setup_guide.KeyRow("OPENROUTER_API_KEY", False, None, ("-i-",), True)
    line = setup_guide.key_line(asked)
    assert line.endswith("Get one at https://openrouter.ai/keys (the account needs credits)")
    for change in ({"set": True}, {"needed": False}, {"name": "OPENAI_API_KEY"}):
        assert "openrouter.ai" not in setup_guide.key_line(dataclasses.replace(asked, **change))


def test_done_rows_check_the_answer_against_local_only() -> None:
    def first(settings: Settings, use: str, legacy: str | None = None) -> tuple[bool, str]:
        row = setup_guide.done_rows(settings, use, [], None, None, legacy)[0]
        return row.ok, row.text

    assert first(_settings(local_only=True), "local") == (
        True,
        "local (PROMPT_LOCAL_ONLY=true: the cloud triggers refuse)",
    )
    # Not saved (legacy mode, or an environment variable outranks config.toml): said, with
    # the fix, so no cloud trigger calls out unannounced.
    assert first(_settings(), "local") == (
        False,
        "local, but PROMPT_LOCAL_ONLY is off, so the cloud triggers still send drafts off "
        "this computer: `promptmend config set PROMPT_LOCAL_ONLY true`",
    )
    assert first(_settings(), "local", "/x/.env")[1].endswith(
        "add PROMPT_LOCAL_ONLY=true to /x/.env"
    )
    assert first(_settings(local_only=True), "cloud") == (
        False,
        "cloud, but PROMPT_LOCAL_ONLY=true makes the cloud triggers refuse: "
        "`promptmend config unset PROMPT_LOCAL_ONLY`",
    )
    assert first(_settings(local_only=True), "both", "/x/.env")[1].endswith(
        "remove PROMPT_LOCAL_ONLY from /x/.env"
    )


def test_done_rows_count_a_kept_edited_file_as_installed(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan.steps = [dataclasses.replace(s, state=deploy.MODIFIED) for s in plan.steps]
    assert setup_guide.deploy_summary(plan).startswith("Nothing to write")
    match = setup_guide.done_rows(_settings(), "cloud", [], plan, None)[3]
    assert (match.ok, match.text) == (
        True,
        f"deployed to {tmp_path / 'match'}; 3 file(s) you changed were kept",
    )


def test_done_rows_say_a_skipped_step_is_skipped() -> None:
    rows = setup_guide.done_rows(_settings(), "cloud", [], None, None, skipped=["espanso", "test"])
    assert [(r.status, r.mark, r.label, r.text) for r in rows[3:]] == [
        (setup_guide.SKIPPED, "\u2013", "Match files", "skipped (--no-deploy)"),
        (setup_guide.SKIPPED, "\u2013", "Test", "skipped (--no-smoke-test)"),
    ]


def test_done_rows_point_a_missing_key_at_the_legacy_env_file() -> None:
    key = setup_guide.KeyRow("OPENROUTER_API_KEY", False, None, ("-i-",), True)
    rows = setup_guide.done_rows(_settings(), "cloud", [key], None, None, "/x/.env")
    assert rows[3].text == "not set: add OPENROUTER_API_KEY= to /x/.env"


def _row(status: str, step: str) -> setup_guide.DoneRow:
    return setup_guide.DoneRow(status, step, "", step)


def test_step_status_takes_the_worst_of_its_rows() -> None:
    ok, skipped, failed = setup_guide.OK, setup_guide.SKIPPED, setup_guide.FAILED
    rows = [_row(ok, "keys"), _row(failed, "keys"), _row(skipped, "test"), _row(ok, "use")]
    assert setup_guide.step_status("keys", rows) == failed
    assert setup_guide.step_status("test", rows) == skipped
    assert setup_guide.step_status("use", rows) == ok
    # No row (Welcome, or no key needed): nothing could fail.
    assert setup_guide.step_status("welcome", rows) == ok
    assert setup_guide.step_status("keys", [_row(ok, "keys"), _row(skipped, "keys")]) == skipped


def test_rail_marks_ok_skipped_failed_current_and_not_reached() -> None:
    order = [s for s in setup_guide.STEPS if s != "test"]  # as --no-smoke-test leaves it
    rows = setup_guide.done_rows(
        _settings(),
        "local",  # PROMPT_LOCAL_ONLY is off: the Triggers row fails
        [],
        None,
        None,
        skipped=["test"],
    )
    assert setup_guide.rail("output", order, rows) == [
        ("welcome", "✓"),
        ("use", "✗"),
        ("keys", "✓"),  # no key needed
        ("profile", "✓"),
        ("output", "▶"),
        ("espanso", ""),  # not reached yet, though its row would fail
        ("test", "\u2013"),  # left out by the option: marked as Done lists it
        ("done", ""),
    ]


def test_rail_on_done_says_what_the_checklist_says(tmp_path: Path) -> None:
    """The acceptance criterion of #393: for the same facts, each step's mark on Done is the
    mark of its rows in the checklist (every row of a step, the worst for the keys)."""
    order = list(setup_guide.STEPS)
    missing = setup_guide.KeyRow("OPENROUTER_API_KEY", False, None, ("-i-",), True)
    present = dataclasses.replace(missing, set=True)
    plan = _plan(tmp_path)
    installed = dataclasses.replace(
        plan, steps=[dataclasses.replace(s, state=deploy.IN_SYNC) for s in plan.steps]
    )
    cases = [
        ([missing], None, None),  # key missing, Espanso's folder not found, test not run
        ([present], plan, False),  # match files not deployed, test failed
        ([present], installed, True),  # everything done, test passed
    ]
    running = doctor.Check("espanso", doctor.OK, "", {"query_failed": False, "running": True})
    for keys, shown, test in cases:
        rows = setup_guide.done_rows(_settings(), "cloud", keys, shown, test, espanso=running)
        marks = dict(setup_guide.rail("done", order, rows))
        for row in rows:
            assert marks[row.step] == setup_guide.MARKS[setup_guide.step_status(row.step, rows)]
        assert marks["done"] == "▶"
    done = setup_guide.done_rows(_settings(), "cloud", [present], installed, True, espanso=running)
    assert {mark for _, mark in setup_guide.rail("done", order, done)} == {"✓", "▶"}
    rows = setup_guide.done_rows(_settings(), "cloud", [missing], None, None)
    assert [(r.label, r.mark) for r in rows[3:]] == [
        ("OPENROUTER_API_KEY", "✗"),
        ("Match files", "✗"),
        ("Espanso", "\u2026"),
        ("Test", "\u2013"),
    ]


def test_a_fact_not_known_yet_is_neither_ok_nor_failed() -> None:
    """The match folder still being read is not "not found" (#393), and with no State at all
    a passed step is not ✓; the rail and the checklist use the same mark."""
    rows = setup_guide.done_rows(_settings(), "cloud", [], None, None, reading=True)
    match = rows[3]
    assert (match.status, match.mark, match.text) == (
        setup_guide.UNKNOWN,
        "\u2026",
        "the match folder is being read",
    )
    assert dict(setup_guide.rail("done", list(setup_guide.STEPS), rows))["espanso"] == "\u2026"
    # FAILED still outranks it, and it outranks SKIPPED.
    mixed = [_row(setup_guide.UNKNOWN, "keys"), _row(setup_guide.SKIPPED, "keys")]
    assert setup_guide.step_status("keys", mixed) == setup_guide.UNKNOWN
    mixed.append(_row(setup_guide.FAILED, "keys"))
    assert setup_guide.step_status("keys", mixed) == setup_guide.FAILED
    # Read and not found: failed, as before.
    assert setup_guide.done_rows(_settings(), "cloud", [], None, None)[3].mark == "✗"
    order = [s for s in setup_guide.STEPS if s != "espanso"]
    assert setup_guide.rail("output", order, None) == [
        ("welcome", "✓"),  # nothing to know
        ("use", "\u2026"),
        ("keys", "\u2026"),
        ("profile", "\u2026"),
        ("output", "▶"),
        ("espanso", "\u2013"),  # left out by the option: known without a State
        ("test", ""),
        ("done", ""),
    ]


def test_settings_row_is_only_for_a_file() -> None:
    """A bad variable in setup's own environment may never reach Espanso: it has no row."""

    def check(source: str) -> doctor.Check:
        found = {"source": source, "message": "PROMPT_TIMEOUT is wrong", "warning": False}
        message = "improve would stop with: PROMPT_TIMEOUT is wrong"
        return doctor.Check("config", doctor.FAIL, message, {"valid": False, "findings": [found]})

    row = setup_guide.settings_row(check("file:/x/config.toml"))
    assert row is not None
    assert (row.mark, row.text) == ("✗", "/x/config.toml: PROMPT_TIMEOUT is wrong")
    assert setup_guide.settings_row(check("env")) is None
    assert setup_guide.settings_row(None) is None
