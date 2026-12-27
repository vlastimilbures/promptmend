"""Every command the interface names (#111, stage 1) parses against the CLI: each button's
tooltip and the command a result shows. A renamed command, option or
argument fails here instead of teaching a command that no longer works."""

from __future__ import annotations

import pytest
import typer
from typer._click import Command, Context
from typer.core import TyperGroup

from promptmend import cli
from promptmend.tui import teach

# What a placeholder stands for, so the command can be parsed.
EXAMPLES = {
    "<NAME>": "PROMPT_PROFILE",
    "<VALUE>": "general",
    "<PROFILE>": "mine",
    "<SOURCE>": "general",
    "<FILE>": "usage.json",
    "<DAYS>": "30",
    "<PROVIDER>": "openrouter",
    "<TIER>": "standard",
    "<DRAFT>": "a rough draft",
    "<N>": "5",
}


def parse(argv: tuple[str, ...]) -> None:
    """Walk ``argv`` down the Click tree and parse the leaf's arguments and options, as the
    CLI would before running it, but with no callback run; raises on an unknown command,
    option or argument, a word left over or a missing required one."""
    command: Command = typer.main.get_command(cli.app)
    words = [EXAMPLES.get(word, word) for word in argv]
    while isinstance(command, TyperGroup):
        assert words, f"{argv}: names a group, not a command"
        sub = command.get_command(Context(command), words.pop(0))
        assert sub is not None, f"{argv}: no such command"
        assert not sub.hidden, f"{argv}: a hidden command"
        command = sub
    values, left, _ = command.make_parser(Context(command)).parse_args(words)
    assert not left, f"{argv}: {left} left over"
    for param in command.params:
        assert not param.required or values.get(param.name or "") is not None, param.name


ALL = sorted(
    {argv for commands in teach.BUTTONS.values() for argv in commands}
    | set(teach.SETTING_ACTIONS.values())
    | set(teach.HINTS.values())
)


# Each Settings list action (#199), filled in for every row it applies to, parses too.
def test_every_settings_list_command_parses() -> None:
    from promptmend.tui import settings_model

    for meta in settings_model.SETTINGS:
        if meta.kind == settings_model.KEY:
            commands = [teach.for_setting(a, meta.name) for a in ("set-key", "remove-key")]
        else:
            commands = [
                teach.for_setting("set", meta.name, "x"),
                teach.for_setting("set", meta.name, teach.WITHHELD),
                teach.for_setting("reset", meta.name),
            ]
        for command in commands:
            words = command.split()
            assert words[0] == teach.PROGRAM
            parse(tuple(" ".join(words[1:]).replace(teach.WITHHELD, "v").split()))
    assert teach.for_setting("set", "PROMPT_OUTPUT", "") == (
        "promptmend config set PROMPT_OUTPUT ''"
    )
    assert teach.for_setting("set", "PROMPT_OUTPUT") == (
        "promptmend config set PROMPT_OUTPUT <VALUE>"
    )


@pytest.mark.parametrize("argv", ALL, ids=" ".join)
def test_every_command_parses(argv: tuple[str, ...]) -> None:
    parse(argv)
    assert all(w in EXAMPLES for w in argv if teach.PLACEHOLDER.fullmatch(w))


def test_the_drift_check_catches_a_wrong_command() -> None:
    for wrong in [
        ("espanso", "deplo"),
        ("history", "prune", "--days", "3"),
        ("config",),
        ("secrets", "set"),
        ("doctor", "x"),
    ]:
        with pytest.raises(Exception):  # noqa: B017, PT011  an assert or a Click UsageError
            parse(wrong)


def test_equivalent_quotes_values_and_keeps_placeholders() -> None:
    assert teach.equivalent("config", "set", "<NAME>", "<VALUE>") == (
        "promptmend config set <NAME> <VALUE>"
    )
    assert teach.equivalent("history", "export", "-o", "my file.csv") == (
        "promptmend history export -o 'my file.csv'"
    )
    assert teach.equivalent("config", "set", "X", teach.WITHHELD).endswith("X <value withheld>")


def test_tooltips() -> None:
    assert teach.tooltip("deploy") == "In a terminal:\n$ promptmend espanso deploy"
    setup_test = teach.tooltip("setup-run-test") or ""
    assert setup_test.startswith("In a terminal:\n$ promptmend setup\n")
    assert "smoke test" in setup_test
    assert teach.tooltip("home-copy") == teach.NO_COMMAND["home-copy"]
    assert teach.tooltip("setup-back") is None
    assert teach.tooltip("no-such-button") is None


# Home's fix button (#395): one id per action, each naming the same command as the button it
# stands in for (the Triggers tab's Deploy, Enter on a key on the Settings tab).
def test_home_fix_tooltips_name_the_command_of_the_action_they_open() -> None:
    assert teach.BUTTONS["home-deploy"] == teach.BUTTONS["deploy"]
    assert teach.BUTTONS["home-set-key"] == (teach.SETTING_ACTIONS["set-key"],)
    deploy = teach.tooltip("home-deploy") or ""
    assert deploy.startswith(f"{teach.tooltip('deploy')}\n")
    assert "nothing is written until you press Deploy" in deploy
    set_key = teach.tooltip("home-set-key") or ""
    assert set_key.startswith("In a terminal:\n$ promptmend secrets set <NAME>\n")
    assert teach.tooltip("home-open") == teach.NO_COMMAND["home-open"]
    assert "home-open" not in teach.BUTTONS


# Buttons no command does the same as (#396): no `$ promptmend …` line, each tooltip saying
# what it does, and naming the closest command where there is one.
@pytest.mark.parametrize(
    ("button", "words", "closest"),
    [
        ("home-reload", "run every check again, as r does", "promptmend doctor"),
        ("smoke", "a stub on 127.0.0.1 with a placeholder key", "Test step"),
        ("edit-profile", "$VISUAL or $EDITOR", "promptmend profiles list"),
    ],
)
def test_buttons_without_a_true_command_say_what_they_do(
    button: str, words: str, closest: str
) -> None:
    assert button not in teach.BUTTONS
    assert button not in teach.NOTES
    tip = teach.tooltip(button) or ""
    assert tip == teach.NO_COMMAND[button]
    assert "In a terminal" not in tip
    assert "$ " not in tip
    assert words in tip.replace("\n", " ")
    assert closest in tip


def test_entry_summary_is_the_first_line() -> None:
    assert teach.Entry("c", "one\ntwo").summary == "one"
    assert teach.Entry("c", "").summary == ""
