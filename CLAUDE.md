# CLAUDE.md

This file holds the contracts and rules an agent must keep. The details live in the code:
read a module's docstring (and the tests named here) before editing it, and docs/ for
user-facing behaviour.

## What this is

A Python CLI (`promptmend`, PromptMend) invoked by Espanso text-expansion triggers to rewrite
a clipboard/stdin draft into a more precise prompt via a local or cloud LLM. Espanso match
files in `espanso/match/` call the CLI from `type: script` vars and paste back stdout. Besides
the triggers (`improve`, `persona`) there are management commands (`src/promptmend/commands/`)
and a Textual interface (`promptmend ui`, `src/promptmend/tui/`).

## Commands

Checks (what CI runs on which Python: CONTRIBUTING "Checks"), after `uv sync --locked`:

```bash
uv run pytest --cov                             # unit tests, offline
uv run ruff check . && uv run ruff format --check .
uv run mypy                                     # strict: src, scripts, tests, packaging
uv run pre-commit run --all-files               # also YAML checks, gitleaks and zizmor
```

## Rules for agents

- `scripts/bench_models.py` and `uv run pytest -m live` (`tests/test_live.py`) call the paid
  OpenRouter API: run them only when asked.
- Never run the installers (`scripts/install_macos.sh`, `scripts/install_windows.ps1`,
  `scripts/install.ps1`), `promptmend espanso …` (`deploy`, `status`, `detach`),
  `setup --deploy` or `espanso` itself: they read or rewrite the user's live Espanso match
  files, and a deploy restarts Espanso. The only place Espanso may be run is CI's
  `.github/workflows/e2e-windows.yml` (`scripts/e2e_windows.py`, on a throwaway
  GitHub-hosted runner).
- Tests stay offline: no external API calls; mock HTTP (`fake_http` in `tests/conftest.py`).
  conftest also refuses `deploy.run_command` (Espanso, uv, brew), the PyPI update check
  and the local-server probe, stubs the clipboard guard, and points `PROMPTMEND_ENV`,
  `HOME`, `XDG_*`, `APPDATA` and the project root at temp dirs. Keep new tests inside those fences.
- Every user-visible change gets a CHANGELOG `## Unreleased` entry and an update of the README
  or the relevant docs/ page.
- A comment or docstring says what holds now and why; past behaviour belongs in the CHANGELOG.
- After editing `espanso/match/`, rerun `scripts/update_match_history.py` (it regenerates
  `match_history.KNOWN_SOURCES`; `tests/test_deploy.py` checks it).
- The fixed wordings live only in `src/promptmend/prompts/default.md` (parsed by
  `scripts/wordings.py`). After editing one, run `scripts/render_prompt_template.py`
  (`tests/test_wordings.py` fails while the `-p-` template is stale), then
  `scripts/update_match_history.py`, and keep the in-file few-shot examples in step (tested).
  `tests/test_bench.py::test_needles_are_unchanged` fails when a needle moves. Before shipping
  a `default` change, ask the owner to re-run the benchmark (`--suite all
  --system-prompt-file`) on both default models. `general.md`, the benchmark and the known
  gaps: CONTRIBUTING "Common changes".
- After a `tui/` screen change, regenerate the SVG snapshots (CONTRIBUTING "Checks").
- A test that runs `entry.main()` for `improve`/`persona` in process patches
  `entry.discard_stderr`; never let it point pytest's own fd 2 at the null device.
- Never tag, release, publish to PyPI, push the Homebrew formula or submit WinGet manifests:
  `.github/workflows/release.yml` is the only way a version is tagged and released, and the
  rest are owner steps (CONTRIBUTING "Releasing").

## Docs map

README.md is the landing page and the PyPI long description; what it may contain and how its
flow diagram is rendered: CONTRIBUTING "Ground rules".

The depth lives in `docs/` (index `docs/README.md`): `install`, `usage`, `commands` (the only
home of the exit codes), `configuration` (the only home of the settings tables, matched
against `config.env_names()`), `profiles`, `privacy`, `interface`, `troubleshooting`,
`benchmark` (the only home of benchmark numbers). Each page: `# Title`, an intro paragraph,
sections, `## See also` last.

`tests/test_docs.py` checks every `promptmend …` invocation and `--flag` against the Click
tree, every link and anchor, README's PyPI safety and each page's skeleton (`DOC_PAGES`).

## Espanso integration contract

- Every CLI call (commented-out matches too) is a `type: script` var, `params: args:
  ["__PROMPT_WORKFLOW__", "improve", "--trigger-id", "i", …]`, one double-quoted string per
  argv item. Espanso runs `args[0]` directly, no shell; never `type: shell` (PowerShell on
  Windows cannot run a quoted path with arguments). `deploy` replaces `__PROMPT_WORKFLOW__`
  with the stable absolute path of the installed CLI; there is no `cd`.
- A nonzero exit **or any stderr output** fails the expansion. So `improve`/`persona` keep
  stderr empty (`entry.main()`'s `quiet_trigger()` silences warnings and points fd 2 at the
  null device before importing the CLI), catch every failure and exit 0: `improve` prints a
  `[promptmend: ...]` marker on stdout, `persona` the persona alone or its placeholder (or the
  watchdog's marker when the settings load stalls). Never `ignore_error: true`: a crash must
  still fail visibly.
- `improve` and `persona` print through `trigger.emit()`; only the watchdog, which ends a
  stuck run, writes its marker (through the same `clean()`) straight to fd 1. Markers are
  pasted into the focused app, so an error that quotes a value goes through
  `redaction.safe_repr()` / `redact_words()`.
- `tests/test_yaml.py` enforces, for every match (commented-out ones too): `force_mode:
  clipboard` on every CLI match, its own `label:` (`PromptMend: …`), `left_word: true`, and a
  literal `--trigger-id <id>` right after the subcommand from `recorder.TRIGGER_IDS`
  (`i iok ip if il ilm ic io p`), never a `{{form}}` value.
- Every `improve` match passes one literal `--source clipboard` (`tests/test_yaml.py`):
  without `--source`, the source depends on stdin (#407).
- No match passes `--fail-on-marker` (`tests/test_yaml.py`): its exit code 1 fails the expansion.
- The `-if-` form's fields stay fixed choices, each a whole args item (no free text reaches
  the CLI), each list starting with and defaulting to `default`, timeouts at most 120 s.
- `espanso/match/prompts-core.yml` holds static snippets (no CLI call); `-ic-` (Anthropic)
  and `-io-` (OpenAI) stay commented out. `tests/test_triggers.py` replays every match's args
  as a real process against `smoke`'s stub.
- Nothing is ever deployed to Espanso's `config/`: in Espanso's folder `deploy` writes only
  `match/` (its manifest is in the user data folder). It never overwrites a file the user
  edited without an explicit choice, and routes every external command through
  `deploy.run_command`.

## Data-protection gate

- `factory.make_provider()` is the only place providers are built (the CLI, the interface and
  `scripts/bench_models.py` all use it). It wraps everything that can send the draft off the
  machine (`leaves_machine()`: OpenRouter, Anthropic and OpenAI always; Ollama/LM Studio on a
  non-loopback URL or an Ollama `cloud` model) in `gate.GatedProvider`, which runs
  `redaction.scan_draft()` and blocks a flagged draft unless `PROMPT_GATE_OVERRIDE=true`.
  Region-specific patterns are named packs (`redaction.GATE_PACKS`), switched by
  `PROMPT_GATE_PACKS` (default `vn`); a new pack keeps the default findings unchanged.
- **A new provider that can leave the machine must return through `_gate()` and be reported by
  `leaves_machine()`:** a cloud API is a `cloud=True` spec in `providers/registry.PROVIDERS`
  (always gated, key required, https only; `tests/test_registry.py`).
- `--allow-flagged` (the `-iok-` trigger) lets one call through only when every finding is in
  `redaction.SOFT_FINDINGS`; the output then starts with a `sent despite` marker naming the
  findings (names only, never the text).
- Cloud base URLs must be `https` (plain `http` only to loopback). `PROMPT_LOCAL_ONLY=true`
  refuses any remote provider, whatever `--provider` a trigger passes. `PROMPT_GATE_LOCAL=true`
  gates loopback providers too without making them count as remote.
- The smoke and Try-tab stub runs get `smoke.PLACEHOLDER_KEY`, never the real key.
- `providers.base.post_json()` is the only HTTP call that carries a draft (doctor's PyPI and
  local-server checks make their own GETs); a loopback URL bypasses env/system
  proxies. Every https client verifies with `tls.verify()` (the OS trust store via
  `truststore`, or the bundle `SSL_CERT_FILE`/`SSL_CERT_DIR` names, or certifi when
  truststore cannot load); never `verify=False`.
- The gate is a heuristic, not a guarantee (say so in docs).

## Settings

- `config.Settings` is a frozen dataclass; values are parsed strictly and a bad one raises a
  `ValueError` naming the variable (never quoting a secret). API keys are `secret` (out of
  `repr()`), and only `secret_names()` live in the secrets file, never in `config.toml`.
- `ConfigLayers.resolve()` merges, lowest first: built-in default < saved settings
  (`config.toml`; `PROMPTMEND_ENV` names a single `.env` instead, the only `.env` ever read) <
  the secrets file < the real environment; per-call overrides come after
  (`Settings.for_call()`/`with_overrides()`). It never reads the cwd, never writes
  `os.environ`, and takes only `env_names()` keys (a `.env` cannot set `HTTPS_PROXY` or
  anything else). Strict mode (the triggers, the Try tab) raises the first problem, so no
  draft is sent; repair mode (`strict=False`, the management commands) reports findings and
  falls back a layer.
- Renamed settings live in `config.ALIASES` (old → new): the old names are read per layer
  (the new name wins inside a layer; between layers the usual order holds), listed nowhere in
  `env_names()`, taken silently by a trigger, reported as a warning `Finding` in repair mode
  (shown only by `config validate`, `config show`, `doctor` and the interface; validate and
  doctor still exit 0), and removed as CONTRIBUTING "Compatibility paths" says. A new name in
  a layer, even a rejected value, always drops its old one there; anything that looks a
  setting up in the environment by name also checks `config.former_names()`.
- Legacy mode: with `PROMPTMEND_ENV` set (the conftest default) there is no `config.toml` and
  no secrets file, and `config set`/`secrets set` refuse.
- What may be saved is decided once, in `settings_service.py` (`check_setting()`,
  `save_setting()`, `unset_setting()`, `store_key()`, `key_like()`, the legacy-mode refusal,
  repair-mode `load_layers()`), Typer-free and shared by the commands, `setup_flow.py` and
  `tui/`; it raises `ServiceError` (`usage` for exit 2). `settings_checks.py` holds the
  persona and gate-pack checks and `rewrites()`. No module outside `commands/`, `tui/` and
  `cli.py`'s lazy imports imports `promptmend.commands`, and `setup_flow`, `settings_service`,
  `settings_checks`, `profile_service`, `doctor`, `timing` and `try_run` reach neither Typer
  nor `cli`/`trigger` (`tests/test_layering.py`).
- Adding a setting: CONTRIBUTING "Add a setting" lists the four places it goes.
- `config.toml` and the secrets file are written only by `config_files.write_atomic()`, the
  secrets file with `private=True` (mode 600 / owner-only DACL; a failure is an error, never a
  less private file). A new file uses it too, unless a comment says why not, as deploy and the
  history's side files do.

## Trigger-path import contract

`improve` and `persona` start on every keystroke trigger, so their import set is pinned by
`tests/test_trigger_contract.py` (`FORBIDDEN`, ceilings). They run through `cli.py` (the Typer
wiring), `trigger.py` (`emit()`, the watchdog, `run_improve()`), `pipeline.py` (the rewrite's
steps, Typer-free) and `sanitize.py`; none of them imports `cli`. The Try tab's run is
`try_run.py` (Typer- and Textual-free, on top of `pipeline`, never on the trigger path). New
heavy imports go inside the function that needs them; `cli._LAZY_COMMANDS` loads a management
command only when it runs. `entry.self_command()` is the argv prefix for any child that runs
the CLI again.

## Usage history

- Local SQLite (`history.py`), **metadata only**: never prompt, response, body or key text.
  Columns are exactly `OPERATION_COLUMNS` and `ATTEMPT_COLUMNS`; `tests/test_history.py`
  holds the allowlist. Add a column only through a new `_MIGRATIONS` step (forward only).
- Money is exact decimal text plus a unit, never REAL; a missing cost is `unknown`, never 0.
- `record()` never raises and stays within `_BUDGET` (plus `_CREATE_EXTRA` when it creates the
  database); recording never changes stdout, the exit code or a retry. A record that cannot be
  written in time waits in a file of its own (`history_spool.py`); a dropped one is counted by an
  empty file. No process rewrites another's file, so there is no lock: keep it so. With
  `PROMPT_HISTORY=false` the trigger path never imports `history`, `history_spool` or
  `sqlite3`.

## Management commands

- Exit codes 0 ok, 1 failed, 2 usage, 3 needs a terminal, 4 doctor/validate found problems
  (`commands/common.py`).
- Errors go to stderr via `@guard` (never a traceback; a `ServiceError` keeps its text); never
  prompt without a TTY (`stdin_is_tty()`); a key comes only from stdin or `getpass`
  (`read_secret()`), never from an option or argument; `config set` refuses secret names and
  key-like values.
- `setup` on a terminal opens the wizard (its flags only prefill or skip steps; nothing is
  written without a press); `--non-interactive`/`--plain` asks nothing, deploys only with
  `--deploy`, and always discloses the usage history (D-HIST-0). It never asks for
  `PROMPT_PROVIDER` (no trigger reads it; `--provider` is deprecated, #390): it asks cloud,
  local (`PROMPT_LOCAL_ONLY=true`) or both, and its keys step and test follow that answer's
  triggers, whose names come from the match files.
- `tests/test_commands.py` walks the whole command tree (no secret-named option, no key saved
  from a value, no traceback on broken config): add a new command to its `_commands()`.
- `doctor` changes nothing except replaying the history spool (which also removes history
  temp files a killed write left, once a minute old) and refreshing the update-check cache.
  `doctor --json` keeps `schema_version` 1: only add check ids and keys, and keep the ones
  that are always empty (CONTRIBUTING "Compatibility paths").

## Interface (`tui/`)

- `textual` is imported only under `tui/` (`tui/teach.py` has none), and outside it only
  `commands/ui.py` and `commands/setup.py` (the wizard's options) import `tui/`, inside the
  function that opens the interface.
- Each action calls the same service as its headless command and adds no logic. Keys show only
  as set/not set. Destructive actions go through a dialog whose Cancel has the focus.
- The only provider call is a confirmed Try tab run ("Test call" and the wizard's test run
  against `smoke`'s stub); the Try tab never touches the clipboard.
- Every button names its headless command: `tui/teach.BUTTONS` (or `NO_COMMAND`);
  `tests/test_tui_teach.py` parses each against the Click tree. New code that shows a
  user-typed value in a command passes it through `redaction.looks_like_a_key()` and shows
  `teach.WITHHELD` instead of a match.
