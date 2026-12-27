# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## Unreleased

### Added
- A reply that does not follow the profile's template, such as a refusal, now ends with
  `[promptmend: the reply does not follow the template; check it before use]` (#478). Its text
  is kept, the clipboard copy leaves the note out, and the exit code stays 0. `general` has no
  template, so it never gets the note.
- `PROMPT_LOCAL_PROFILE` (#404), default `general`: the profile of an Ollama or LM Studio
  call that names no `--profile`, so the local triggers no longer have `general` fixed in
  their command line and `promptmend config set PROMPT_LOCAL_PROFILE default` gives them the
  golden template. It goes by the provider's name, so an Ollama `cloud` model or a server on
  another computer uses it too. Empty means `PROMPT_PROFILE`. `config validate`, `doctor`
  (the `profiles` check, and the new key `local_profile` in `doctor --json`; `schema_version`
  stays 1) and the persona check read it as they read `PROMPT_PROFILE`; `profiles list`, the
  Profiles tab and the Settings tab (under Advanced) show it.
- `doctor` ends with a verdict (#402): one last line that counts the problems (the failed
  checks, which make it exit 4) and warnings and names the first to fix, as
  `N problems, M warnings. Fix first: <check>: <its message>` (with warnings only,
  `M warnings. Check first: …`; with nothing wrong, `No problems found.`). On a
  machine with no match files deployed, where a key or the launcher is still wrong or the
  match files are missing from an Espanso folder that exists, it names the next step
  instead: `…: nothing is set up yet. Next:` and `promptmend setup` (`no match files are
  deployed yet` instead when a key is saved, a `config.toml` exists or `PROMPTMEND_ENV` names
  a settings file). A failed check setup does not fix (the settings, the profiles, the
  history) still comes first, and a match folder setup cannot write to (no Espanso folder,
  files that are not ours) gets `Check first`. The message it quotes is always on one
  line. `doctor --json` carries it as the new key `verdict` (`problems`, `warnings`,
  `first`, `setup`, `line`); `schema_version` stays 1 and the exit codes are unchanged.
- Homebrew: `brew install` ends with the formula's caveats (#402): start Espanso, then run
  `promptmend setup`.
- `promptmend improve --fail-on-marker`, for scripts (#407): the run exits 1 whenever it
  prints a failure marker (a bad setting, a blocked or failed call, an empty or concealed
  draft, the time limit), and also when a copy failed or stalled (`--copy`, or `clipboard`
  output), though the rewrite is then printed after the marker. Stdout and stderr are the
  same as without it, and a rewrite with only a `sent despite` note or the output-limit note
  still exits 0. Without the flag, `improve` exits 0 as before; no Espanso match passes it,
  since Espanso fails the expansion on a nonzero exit.
- `promptmend history last [-n N] [--json]` (#400): the newest runs first, one line each,
  with the time in local time, the trigger, the outcome, the error kind, the latency, and
  the provider and model of the run's last request, so a lost paste no longer means
  exporting the whole history and searching it by a UTC time. `--json` keeps the stored
  names and UTC times. The History tab shows the last 5 runs under its stats table (the time
  without the year, `(none)` for a direct call), and docs/troubleshooting.md ("The trigger
  stays and nothing happens") points there.
- Setup ends with one optional sentence on the persona (#526), the command that lets your role
  open every rewrite, in the wizard and in `setup --non-interactive`. It shows only while
  `PROMPT_PERSONA` is empty and the chosen profile uses it, and not with `PROMPTMEND_ENV` set,
  where setup cannot save.
- `promptmend espanso detach --dry-run` (#405), as `deploy --dry-run`: it lists what a
  detach would remove, keep or forget, with the same decisions, then stops. No file is
  removed, the deploy record is not changed and Espanso is not restarted.
- `promptmend profiles new NAME [--from default|general]` copies a built-in profile into your
  profile folder and never overwrites a file; the Profiles tab's New button does the same and
  opens the copy in your editor (#545).
- Set default on the Profiles tab asks for which tier: standard (`PROMPT_PROFILE`), pro
  (`PROMPT_PRO_PROFILE`) or local (`PROMPT_LOCAL_PROFILE`). The tab shows the profile each
  tier uses now (#545).
- The Checks tab's Time start-up button measures what `promptmend doctor --timing` does and
  shows its table (#545).

### Changed
- Anthropic (`--provider anthropic`, `PROMPT_PRO_PROVIDER=anthropic`, the commented-out `-ic-`):
  the default `ANTHROPIC_MODEL` is now `claude-sonnet-5-6` (Claude Sonnet 5.6), not
  `claude-sonnet-5-5` (#546). In indicative trials it followed the template more reliably, at the
  same list price (docs/benchmark.md). Set `ANTHROPIC_MODEL=claude-sonnet-5-5` to keep the old one.
- A file named by `PROMPTMEND_ENV` that is missing or cannot be read (no access, or a folder at
  that path) stops the triggers with a marker (#529), and nothing is sent. They ran on the
  defaults, so a `PROMPT_LOCAL_ONLY=true` and gate patterns in that
  file were off without a word and a draft could go to the cloud. The marker gives both ways
  out: correct the file, or remove `PROMPTMEND_ENV` to use the saved settings (the defaults if
  there are none). `config validate` and `doctor` report it as a problem (exit 4). Who has to
  act: if you set `PROMPTMEND_ENV` to a file that was never there and keep every setting in
  the environment, remove the variable (or create the file, empty) before you upgrade.
- Usage history: a record whose write did not finish in time now waits in a file of its own,
  `history.spool.<id>.json`, instead of the one `history.spool` (#487), and each lost write is
  counted in an empty `history.lost.<id>.<n>.drop` file instead of in `history.lost`. There is
  no lock file any more, so a write that failed no longer waits for another process. Up to 200
  records can wait (100 before). A recorded run stores the ones it has time for; `stats`,
  `history last`, `history export` and `doctor` store all. Nothing to do: the files of 0.27.0
  are read as before, and `promptmend history reset` deletes them. 0.27.0 does not read the new
  files, so run `promptmend stats` before you go back to it.
- Setup on a first run (#482): the API keys step opens in the field of the key you need, where
  a paste lands and Enter goes on, and says where to get an OpenRouter key. The Espanso step
  links Espanso's install page when Espanso is not found, and reads the folder again each time
  you open it. Done has an Espanso row and says when no trigger can run yet because Espanso is
  missing or not running; `setup --non-interactive` lists that as left to do (exit codes
  unchanged).
- `doctor` says it cannot tell whether Espanso runs when `espanso status` gives no answer (a
  timeout, say), no longer "not running" (#482); `running` is then `null` in `--json`.
- Four settings have consistent names (#403): `OPENROUTER_PROVIDER` is now `OPENROUTER_ENDPOINT`,
  `OPENROUTER_PRO_PROVIDER` is `OPENROUTER_PRO_ENDPOINT`, `ANTHROPIC_EFFORT` is
  `ANTHROPIC_REASONING_EFFORT` and `ALLOW_CLOUD_OVERRIDE` is `PROMPT_GATE_OVERRIDE`; values,
  defaults and meaning are the same. Nothing to do now: the old names keep working (see
  *Deprecated*). `promptmend config set` with an old name saves the new one and says so, any
  save of `config.toml` (a `config set`, setup, the Settings tab) rewrites an old name there
  to the new one, and `config unset` with either name removes both. A `.env` or a shell
  profile that sets an old name needs a manual edit before 0.30.0. `config validate`,
  `config show`, `doctor` and the interface name each old name they find, with its place and
  its new name, as a warning: `config validate` shows it as a `note:` and both it and
  `doctor` still exit 0 for it. Each finding in `doctor --json` (`config`'s `findings`) has a
  new key `warning`, true only for such a note; `schema_version` stays 1. Other commands (`stats`, `history`, `config get`, setup) say
  nothing about it, and a trigger takes an old name silently. When both names are in one
  place, the new one decides there even when its value is broken or empty (it is reported,
  and the old one never applies). After a save, the warning that an environment variable
  overrides the saved value names an old name in the environment too. docs/configuration.md opens with a "Start here" table of the five
  settings most people change, and ends with a "Renamed settings" table; the Settings tab's
  filter finds a setting by its old name too.
- `-il-` and `-ilm-` no longer pass `--profile general`: they follow `PROMPT_LOCAL_PROFILE`
  (#404), whose default is `general`, so they rewrite as before. Run `promptmend espanso
  deploy` to get the new match file; one deployed by an earlier release keeps passing
  `--profile general` and works unchanged. The Triggers tab shows `PROMPT_LOCAL_PROFILE`
  under their profile.
- A bare `promptmend improve --provider ollama` (or `lmstudio`) and the Try tab on Ollama or
  LM Studio now use `PROMPT_LOCAL_PROFILE` (`general`) instead of `PROMPT_PROFILE` when no
  `--profile` is given (#404). An explicit `--profile` still wins.
- The commented-out `-ic-` no longer passes `--profile general` (#404): like `-io-`, it
  follows `PROMPT_PROFILE` (`default`, the golden template).
- Setup's Profile step after the answer local saves `PROMPT_LOCAL_PROFILE` instead of
  `PROMPT_PROFILE`, and says which triggers it is for (#404); `setup --profile X` likewise
  whenever the answer in force is local (`--use local`, or a saved local answer). After cloud
  or both it saves `PROMPT_PROFILE` as before, and `setup --non-interactive` also names the
  profile `-il-` and `-ilm-` keep. Picking the default still writes nothing, and an empty
  `PROMPT_LOCAL_PROFILE` stays empty when the pick is the `PROMPT_PROFILE` it follows. A
  `--profile` prefill applies only to the list of the answer it was given with.
- Docs: README and docs/usage.md say what `-risk-` is: the example static snippet, yours to
  edit or delete (#404).
- Windows one-command install: the closing check prints only `doctor`'s verdict line, read
  from `doctor --no-clipboard --json` (#402), instead of every check row and
  `doctor found something to do (expected before the first setup)`, so a new install no
  longer shows `FAIL` rows for what setup has not done yet. It names `promptmend setup`
  there.
- Docs: README's Requirements and docs/install.md say that OpenRouter needs an account with
  credits (a new account's first `-i-` fails without them), with a link to the benchmark
  page for what a rewrite costs (#402).
- `promptmend improve` without `--source` now reads stdin when stdin is not a terminal, and
  the clipboard otherwise (#407): `echo "draft" | promptmend improve` rewrites the piped
  draft instead of sending the clipboard. `--text` without `--source` is now the draft (it
  was ignored and the clipboard read). The managed Espanso matches all pass
  `--source clipboard` and are not affected. A match you wrote yourself, a launcher or a
  script that runs `improve` with no `--source` and no terminal now gets
  `[promptmend: Input is empty]` instead of rewriting the clipboard, and one whose stdin
  stays open gets, at the time limit, `[promptmend: stdin was not closed within …s, so
  nothing was sent: close stdin after the draft, or pass --source clipboard]` (the same with
  `--source stdin`). On Windows a null stdin (`< NUL`, likely
  Espanso's) counts as a terminal, so such a call still reads the clipboard there. The safe
  form everywhere is an explicit `--source`: add `--source clipboard`.
- Setup: the wizard's rail marks each step as the Done checklist does (#393): `✓` done,
  `–` skipped or not run, `✗` failed or still to do, worked out once for both, so the rail
  no longer ticks a step whose checklist line says the match files were not found or the
  test was not run; a fact not known yet (the match folder still being read) is `…` in
  both. A test not run, and a step `--no-deploy` or `--no-smoke-test` leaves
  out, are now `–` in the checklist too (they were `✗` and `✓`); a skipped step stays listed
  on the rail. `q` (Quit setup) is in the footer on every step, except while a key field
  has the focus, and Escape on Welcome leaves as well: `promptmend setup` exits 0, as Done's
  Quit; opened from Home, it goes back to Home. While the match files deploy or the test
  runs, `q` and Escape are refused and greyed out in the footer.
- Interface: Home takes you to the fix of the problem it names (#395). Its rows are a list
  with the focus when the interface opens: Enter (or a click) on a row opens the tab it
  names, checks again on a `not checked` row and shows About on a newer release; the row
  stays highlighted through a reload, and leaving Home gives the focus to the tab bar
  (to Settings' list on the Settings tab, as before). A
  new first button opens the headline's fix: `Deploy…` opens the Triggers tab's
  deploy preview (nothing is written until you press Deploy there), `Set <KEY>…` the
  Settings tab's Set key dialog for the missing key, and `Open` the tab the problem points
  to otherwise, always the tab the headline's pointer names (an older `-ip-` that needs a
  redeploy gets the deploy preview, even with its key missing). There is none while no row
  is a problem (ready, or only rows still being checked), nor when the headline names a
  row that could not be checked (`not checked`, no tab to go to); a missing key, known from the
  settings alone, has its button at once. From Home, Tab then Enter reaches it. The
  highlighted row is all in the highlight's colours, its status word too.
- Interface: every tab and the Quit hint fit a 70-column terminal (#394). The Diagnostics tab
  is now called Checks (still `6`), and below 80 columns the tabs have one space between them
  instead of two, so `7 Try` is no longer cut off. The footer leaves out About (`a`) and High
  contrast (`t`), which still work, so `q Quit` shows on every tab, the Settings list's keys
  included. The Try tab's four pickers are one line each, without a border, and fit one row
  at 70 columns without wrapping a value such as `Real provider` or `as configured`. A long
  profile name of your own is cut in the closed picker, so the Send dialog now names the
  profile too (for `as configured`, the one it uses).
- Interface: clearer wording and command hints (#396). Writing the match files into Espanso
  is called deploy everywhere: setup's button is `Deploy the match files` (it said Install,
  as its file list, `--deploy`'s help and setup's checklist did: `not deployed`, `deployed
  to …`), the Triggers tab's button is `Deploy` and Home's fix button `Deploy…` (both were
  `Deploy or repair`). On the Settings tab the footer calls `u` Use default, as its dialogs
  do; Reset is only the History tab's delete-everything. The tooltips of Check again, Edit
  in `$EDITOR` and Test call no longer show a command that does something else (`doctor`,
  `profiles list`, `setup`): they say what the button does and name the closest command.
  The advice on switching the usage history off (`stats --verbose`, setup, the History tab)
  no longer mentions "your .env": it gives `promptmend config set PROMPT_HISTORY false`, or,
  with `PROMPTMEND_ENV` set, says to add `PROMPT_HISTORY=false` to the file it names. The
  Triggers table shows the provider and profile each trigger runs with (`openrouter`, with
  `PROMPT_PRO_PROVIDER` under it when a setting supplies it) instead of the setting's name,
  and its note is shorter; the table scrolls inside itself, with Show diff, Deploy and Detach
  right under it and then the deploy target, so the buttons stay on screen down to 70x24.
  The Test call button moved from the Settings tab to the Checks
  tab, so Settings' list is a line taller. Before any action, Home's session log is one
  line instead of eight.
- Interface: on the Settings tab a row at its built-in default no longer looks disabled
  (#388). Names and values always have the normal text colour; only the word `default` in
  the source column is muted. The dot means only "set by you": a filled `●`, in the theme's
  accent colour instead of green, for a value from `config.toml`, the secrets file, a `.env`
  or the environment (a switch set to off too), a hollow `○` for the default or a key that
  is not set; on the cursor row the whole line takes the cursor bar's colour. An empty value
  shows what it does (`none`, `not sent`, `any endpoint`, …) instead of `(empty)`, and an
  empty provider, profile or model, which makes the next call fail, shows `empty`; each help
  line names the same word. The pick dialog marks the default as well as the current value,
  and the pick and edit dialogs have a Use default button (`config unset`, as `u` on the
  list).
- Interface: the Settings tab shows what the triggers run first and folds the rest (#389).
  Its first group, Triggers, has two lines saying what `-i-` and `-ip-` run (provider, model
  and the key's state, in the words Home uses), then `OPENROUTER_MODEL`,
  `OPENROUTER_PRO_MODEL`, `PROMPT_PRO_PROVIDER` and `OPENROUTER_API_KEY`. Output, Privacy and
  History follow, then one group per provider instead of the Keys and Models groups. Base
  URLs, token caps, efforts, temperatures, endpoint pins and the other rarely changed
  settings (30 of the 49) sit behind an Advanced fold, the list's last line, which Enter or
  Space opens and closes; closed, the list fits two screens at 80x24 when the tab opens.
  The `/` filter still searches every setting, fold or not.
- Interface: the Try tab starts at the real provider when it can be used (#391), so Run
  (after the confirm, which stays) shows a rewrite of the typed draft. "Run against" starts at
  Real provider when the picked provider's key is set, or it needs none (Ollama, LM Studio),
  and `PROMPT_LOCAL_ONLY` does not refuse it; otherwise at the stub run, now called `Dry run`
  instead of `Local stub`. It follows the provider picker until you pick a target yourself,
  and keeps that pick through a reload. A dry run's usage line starts with `Dry run (checks
  the wiring, no rewrite)`, its report says `Done: dry run, the stub answered (no rewrite).`
  and its cost `not applicable (dry run)`, so the stub's fixed reply is not taken for a
  rewrite. Pressing Run twice opens one confirm dialog, so one Send is one call.
- Interface: a dialog whose first Enter changes nothing opens in its field instead of on
  Cancel (#392). Set key opens in the hidden value field (Enter on it empty changes nothing;
  a saved key is replaced only by what you type); Test call on its provider, Export on its
  format, Default profile on its picker, and Prune on its days (Enter there opens the
  confirmation, still on Cancel). Deploy, Detach, Remove a key and every confirmation keep
  Cancel focused. The Profiles tab's Set default starts at the highlighted profile: a
  built-in one, a retired name's target, or one of yours that a trigger would use (added, or
  replacing a built-in through `PROMPT_PROFILE_OVERRIDES`); any other row (shadowed, an
  invalid name, an override without its file) starts at the current default.
- The five failure markers a new user meets most often name the next step (#398), and none
  names a flag the call did not pass. A missing key says `is not set` and to run
  `promptmend secrets set OPENROUTER_API_KEY` in a terminal (with `PROMPTMEND_ENV` set: to add
  it to the `.env` that variable names) instead of `is not configured`. An empty clipboard
  says `The clipboard has no text: copy your draft, then type the trigger again`; stdin,
  `--text` and the interface's Try tab keep `Input is empty`. A local server that refuses
  the connection says `Ollama is not running on 127.0.0.1:11434: start it, then try again`
  (LM Studio likewise; a cloud provider's base URL on this computer says `no server is
  running on …`) instead of the HTTP library's text; a TLS error from a server that is
  running keeps its reason. A timeout ends `try again, or raise PROMPT_TIMEOUT_SECONDS`
  (`PROMPT_PRO_TIMEOUT_SECONDS` on the pro tier, `try again with a longer --timeout` when the
  call passed `--timeout`), from the provider and the watchdog alike. A reply that used its
  whole output cap before writing any text names the cap setting (`OPENROUTER_MAX_TOKENS`,
  `OPENROUTER_PRO_MAX_TOKENS` on the pro tier, `ANTHROPIC_MAX_TOKENS`, `OPENAI_MAX_TOKENS`)
  and says `raise --max-tokens` only when the call passed it.
- The gate's block message names findings in plain words and offers only what the trigger
  can do (#399). `Sensitive content detected: vietnam_id_12, bare_token` now reads `… a
  12-digit number shaped like a Vietnamese ID, a single password-like word`, your own
  patterns read `your pattern 1`, and the `sent despite:` note uses the same words. A
  blocked `-ip-` or `-if-` through OpenRouter says that `-iok-` sends it once on the standard
  model; Anthropic, OpenAI and a remote Ollama or LM Studio no longer suggest
  `--allow-flagged`, which no trigger passes for them. `doctor` and `config validate` keep
  the stable names. Only the wording changed here, not what is blocked. docs/privacy.md
  now says that upper-case label words and phrases such as *internal only* are flagged
  anywhere, and docs/troubleshooting.md lists every finding with its known false positives,
  such as 12-digit AWS account IDs.
- The Settings tab's edit dialog refuses a value that looks like a key with `config set`'s
  own words, which name `promptmend secrets set NAME` for an API key (#408): the dialog and
  `config set` now make one check. `config set` with a value the setting cannot read now
  says so first: before the legacy-mode refusal when `PROMPTMEND_ENV` is set, and before the
  error for a `config.toml` that cannot be read (exit 1 in every case).
- A draft over the 50,000-character limit gets one marker wording from every source (#408):
  `--text`, the clipboard and the interface's Try tab now say `Input is too long (over 50000
  chars)`, as stdin already did, instead of `Input is too long (N chars, max 50000)`.
- Setup asks which triggers you will use instead of a default provider (#390). Its Provider
  step saved `PROMPT_PROVIDER`, which no trigger reads: someone who picked Ollama still had
  `-i-` send the draft to OpenRouter. The new Cloud or local step offers cloud
  (`-i-`, `-iok-`, `-ip-`, `-if-` on OpenRouter), local (`-il-` on Ollama, `-ilm-` on LM
  Studio) or both; local saves `PROMPT_LOCAL_ONLY=true` and says before Next that the cloud
  triggers then paste a refusal, and cloud or both remove that setting again. The trigger
  names and their providers come from the match files and your settings: an Ollama on
  another computer or an Ollama cloud model counts as cloud, and local then offers only what
  stays on this computer. The API keys step follows the answer (after local no key is
  needed), a new Output step picks paste or clipboard (`PROMPT_OUTPUT`), and the test runs the
  path of the first trigger the answer leaves usable (`-i-`'s for cloud, the first local
  trigger's for local, both for both; nothing, and never a pass, when no trigger stays local)
  instead of `PROMPT_PROVIDER`'s. The steps are now Welcome, Cloud or local, API keys,
  Profile, Output, Espanso, Test, Done; Done shows the answer, the profile and the output,
  flags a `PROMPT_LOCAL_ONLY` that does not match the answer (an environment variable that
  overrides `config.toml` is named, with the fix to remove it), and says how to try the
  trigger the answer leaves you, worded by the output. New options `--use cloud|local|both`
  and `--output paste|clipboard` answer those steps with `--non-interactive` and preselect
  them on a terminal; without `--use` setup leaves `PROMPT_LOCAL_ONLY` as it is.
  `--non-interactive` prints a to-do line for the same mismatch. A `PROMPT_PROVIDER` that
  names no provider no longer stops `setup --non-interactive`.
- `setup --non-interactive --api-key-stdin` without `--provider` reads the cloud triggers' key
  (OpenRouter's) instead of `PROMPT_PROVIDER`'s (#390). With local (`--use local`, or
  `PROMPT_LOCAL_ONLY=true` already set and no `--use`) it fails with `takes no key`.
- Setup reads and writes its choices in `config.toml`, whatever the environment says (#390).
  Espanso does not start from your shell, so the current value of the cloud or local answer,
  the profile and the output is what `config.toml` holds (or the default when it holds
  none): it is what each step marks current and starts on, what an option not given keeps,
  and what Done and the next step show. A shell variable is never written into the file, nor
  a saved value removed, unless you choose it, and a re-run with no options (or a plain Next
  on every step) writes nothing. A chosen value is written even when a shell variable
  already gives it; a choice at its built-in default removes the entry instead of pinning
  it. Where an environment variable makes a choice differ, setup says so next to the value,
  and a `PROMPT_LOCAL_ONLY` set only in the shell is reported as a mismatch, not as local.
- `setup --plain` is hidden from the help and the docs (#405); it still works, as
  `--non-interactive`, and 0.30.0 removes it.
- Help wording (#405): `espanso status --launcher` now says it is the CLI path the matches
  are compared against (it said "to write into the matches"; `status` writes nothing), and
  `improve --output` and `--copy` say which one a script uses: `--output clipboard` to get
  the rewrite on the clipboard, `--output paste --copy` to have it printed and copied
  (`--copy` has no effect with clipboard output). docs/commands.md says the same.
- Docs: docs/usage.md "While it runs" is down to what a daily user needs (#406); what the
  time limit covers moved to a new "The time limit" section of docs/commands.md, and how
  the watchdog keeps it to CONTRIBUTING.md. "What gets sent" now says that the `default`
  profile asks the model to describe pasted material past about 60 lines, not copy it, and
  how to undo a rewrite (README's example says the first too). docs/troubleshooting.md has
  a Windows section of short entries in place of its long table rows; rows that matter only
  when coming from an old release moved to docs/install.md, "Upgrading from older
  versions"; the reasoning-text row no longer says to edit the source; and the
  `history last` advice names the columns it prints.
- `doctor --timing`'s interpreter rows and the smoke test now start the CLI the way the
  launcher does (#410): `python -P -m promptmend.entry`, through the same entry point, where
  they ran `python -P -m promptmend.cli`. The interpreter rows therefore include the early
  start-up steps of a trigger and the fast `--version`, so the difference from the launcher
  rows is the launcher alone, and the `interpreter:` line (and `doctor --json --timing`'s
  `interpreter`) names the new module. `python -m promptmend.cli` no longer runs anything.
- `promptmend config unset NAME` also removes a name that is no setting when `config.toml`
  holds it (#414), such as `PROMPT_UI_INTRO`, which a release removed, and prints
  `'NAME' removed from <path> (not a setting).` (a key-like name is not repeated). A name
  that is no setting and not in the file is still a usage error (exit 2), and so is any such
  name with `PROMPTMEND_ENV` set; a `config.toml` that cannot be read is reported first
  (exit 1).
- `OPENROUTER_MAX_TOKENS` and `OPENAI_MAX_TOKENS` default to 6000 instead of 2400 (#477), so
  a rewrite that copies a long pasted mail has room to finish. A value you set is kept.
  Only the tokens a reply uses are billed, so a short rewrite costs the same. A very long
  `-ip-` rewrite can now reach the time limit instead (`PROMPT_PRO_TIMEOUT_SECONDS`), and with
  a very low OpenRouter balance a call can now fail with HTTP 402, since OpenRouter checks the
  whole cap against your credit first: add credits or lower the cap.

### Deprecated
- The old names `OPENROUTER_PROVIDER`, `OPENROUTER_PRO_PROVIDER`, `ANTHROPIC_EFFORT` and
  `ALLOW_CLOUD_OVERRIDE` (#403). They are still read in `config.toml`, in the `.env` that
  `PROMPTMEND_ENV` names and in the environment; when a place sets both names the new one
  wins there, and between places the usual order holds, so an old name in the environment
  still outranks a new one in `config.toml`. 0.30.0 removes them, no sooner than 30 days
  after 0.28.0. From then an old name in `config.toml` is reported as a name that is no
  setting and is not applied; one in a `.env` or the environment is ignored without a
  message, so the setting falls back to a lower layer or its default. For
  `ALLOW_CLOUD_OVERRIDE` that means the gate stays closed. Rename an old name in a `.env` or
  a shell profile before 0.30.0.
- `setup --provider` (#390): with `--non-interactive` it still saves `PROMPT_PROVIDER` and
  `--api-key-stdin` reads that provider's key, with a note that no trigger reads it and that
  `--use cloud|local|both` chooses your triggers. On a terminal it opens the wizard, which has
  no step for it: Welcome says it was not saved and that `promptmend config set
  PROMPT_PROVIDER <name>` saves it, and without `--use` the Cloud or local step starts on
  local for Ollama or LM Studio and on cloud otherwise (a highlight; Next saves it). 0.30.0
  removes it, as its note and its help now say.
- `history export --output FILE` is now `history export --file FILE` (#405), since
  `--output` elsewhere (`improve`, `setup`) says where the rewrite goes; `-o` stays. `--output`
  is still accepted, hidden from the help, and 0.30.0 removes it. Passing both with
  different files is a usage error (exit 2). The History tab's Export shows `--file`.
- Every compatibility path now has a removal date (#414): it goes in the second minor release
  after the one that made it unnecessary, and no sooner than 30 days after that release.
  CONTRIBUTING.md, "Compatibility paths", lists each one that is left with its release. For
  users: a `config.toml` list setting saved as an array (before 0.27.0) stops loading in
  0.29.0 at the earliest and not before 2026-12-17.

### Removed
- The `default-pro` profile name (#414), an alias of `default` since 0.14.0. A
  `PROMPT_PROFILE` or `PROMPT_PRO_PROFILE` that still names it, or `--profile default-pro`,
  now fails as any unknown profile does: a trigger pastes `[promptmend: Unknown profile:
  'default-pro'. Choose from: default, general]` (your own profiles are listed too) and sends
  nothing, and `config validate` and doctor's `profiles` check report it. Remove the setting
  with `promptmend config unset PROMPT_PRO_PROFILE` (or `PROMPT_PROFILE`), or set it to
  `default`. `profiles list` and the Profiles tab no longer list the name. A profile of your
  own named `default-pro.md`, ignored until now, is an ordinary profile of yours, so a
  setting or `--profile` that names `default-pro` now sends that file (before, the name meant
  the built-in `default` and the file was ignored).
- `ui --no-intro` (#414), hidden and ignored since 0.25.0 removed the intro screen: it is now a
  usage error (`No such option: --no-intro`, exit 2). Run `promptmend ui` without it.
- The silent skip of `PROMPT_UI_INTRO` (#414), the setting 0.25.0 removed. The triggers still
  ignore it wherever it is set, but in `config.toml` it is now reported as any unknown name
  is: `config validate` prints `problem: <path>: 'PROMPT_UI_INTRO' in config.toml is not a
  setting; it was ignored` and exits 4, and doctor's `config` check warns. Remove it with
  `promptmend config unset PROMPT_UI_INTRO`. In a `.env` or the environment it is ignored
  without a word, as before.
- Reading the triggers of a match file deployed by 0.20.0 or earlier (#414), whose triggers
  call the CLI through a `type: shell` var. doctor still reports such a file as `stale` and
  says to run `promptmend espanso deploy`, which replaces it without asking, as before; only
  the per-trigger details are gone until then. The `keys` check no longer names a key that
  file's triggers need, the `pro_provider` check no longer warns about its `-ip-`'s OpenRouter
  pin, and Home and the Triggers tab show the triggers as the current release ships them.
- Cost estimates from a hand-written `prices.toml` (#481). A run whose provider reports no cost
  (Anthropic, OpenAI) now always has an unknown cost; costs OpenRouter reports are recorded as
  before, and estimates already in the history are still shown and exported. A leftover
  `prices.toml` is ignored: you can delete it.
- The note about a leftover `.env` from 0.25.0 or earlier (#484), in the config folder or an
  editable install's checkout, that the management commands and the interface showed. The file
  is still not read, and now nothing says so. To take its settings over, save each one with
  `promptmend config set NAME VALUE`, and each API key with `promptmend secrets set NAME`; or
  set `PROMPTMEND_ENV` to its path to keep using it.

### Fixed
- A trigger no longer crashes now and then as it ends (#554). It was seen twice in the
  project's own tests on macOS with Python 3.13: the output was complete, but the process ended
  with a segmentation fault, which Espanso reports as an error instead of pasting the rewrite.
  The run now waits for its time-limit thread to end.
- The data-protection gate finds passwords with hyphens (#540), such as the three groups of six
  letters that password managers generate, also next to an email address. It took them for a
  description of a password (`base64-encoded`, `6-digit`). Descriptions still pass, now only
  with one of a fixed list of endings and not after `=` or a quote.
- One absurd token count in a provider's reply (2^63 or more) no longer blocks every later write
  to the usage history until `history reset` (#543). Such a count is left out, and a waiting
  record the database refuses is counted as lost instead of holding up the others.
- `history prune` also deletes old records that were still waiting to be written (#543); they
  came back afterwards.
- An old setting name (such as `ANTHROPIC_EFFORT`) whose value in `config.toml` is of the wrong
  type no longer stops the triggers when the new name is set too, and `config set` and
  `config unset` really remove it (#543).
- A setting with an extremely large whole number gets the usual message that names it (#543).
- Claude's thinking tokens are recorded in the usage history, as the part of the output they are,
  and a Claude reply that stops because the context window is full gets the cut-off note (#543).
- An `SSL_CERT_FILE` that is missing or not a CA bundle gives a marker that names the variable,
  and no longer stops calls to a local `http://` server (#543).
- Interface: with `PROMPT_LOCAL_ONLY=true` Home is no longer "Not ready" for good (#544). It
  goes by the first trigger that stays on this computer, names it (`Ready: type -il- in any text
  field.`), and warns when that trigger's Ollama or LM Studio does not answer or lacks the model.
- `PROMPT_GATE_OVERRIDE=true` no longer goes unmentioned (#544): `doctor` warns (new check
  `gate_override` in `--json`; `schema_version` stays 1), Home shows a `Gate` row, the Checks tab
  no longer says that the gate is on, and the Settings tab asks before switching it on.
- Setup (#544): `--espanso-dir` and `--launcher` now also hold for Home, the Checks tab and the
  Triggers tab's Deploy and Detach until the interface closes; a double click in a list or on
  Next no longer goes on two steps; Done says what to fix before the trigger it names can work;
  Deploy pressed before the match folder is read says so; and when one of several keys is
  refused, setup says which were saved.
- Interface: a double click on a setting no longer also answers the dialog it opened (#544).
- Interface: at 80x24 Home shows its headline again when you come back to it after a change
  (#544).
- Interface: the Detach dialog lists what each mode removes and keeps, and the arrows, Page Up,
  Page Down, Home and End scroll a dialog's diff or preview while a button has the focus (#544).
- The interface can be used in an 80x24 window (#533), the default of macOS Terminal. A dialog
  taller than the window scrolls and keeps its buttons in sight, and its preview or list takes a
  part of the window; in setup, the Deploy and Run the test buttons stand above the files and
  the note on local servers, which stays away after the answer cloud; and a run in the Try
  tab scrolls to its result.
- The setup wizard no longer looks finished, or gets stuck, when the saved settings cannot be
  read (#534). Done starts with a Settings row that names the file and the problem, and says to
  fix it first instead of offering a trigger to try. Next goes on when the
  file cannot be written, with the reason on screen, and Done lists what was not saved.
- `stats --by day` and the History tab's day view say that a day is a UTC day (#535), so a run
  just after local midnight can be listed under another date than in `history last`.
- A failed `history export --file`, or Export in the History tab, no longer leaves an empty file
  that made the next try fail with "File exists" (#535).
- Two connection failures say what helps (#528). A connection that does not open within 10
  seconds usually says so and to check the network, VPN or proxy and the server, instead of
  `timed out after 30s` and a setting that does not change it (a host with several addresses
  can use up the whole time, and then says that). A proxy setting that cannot be used, such as
  a SOCKS address in `ALL_PROXY`, names the variables to look at, instead of a missing Python
  package or the base URL. The old markers could show the proxy's user name, or the start of a
  password with a `/` or `#` in it; the value is no longer shown.
- `OPENROUTER_MODEL` and `OPENROUTER_PRO_MODEL` no longer accept `model@endpoint` (#524), which
  only `--model` and the `-if-` form split: saved as the default, it made every such call fail.
  `config set` and the Settings tab refuse it and name the two settings to use;
  `config validate` and `doctor` report one that is already saved.
- A `PROMPT_PERSONA` without a full stop no longer runs into the next sentence of the `default`
  system prompt and its examples (#525): the prompt adds the full stop. `-p-` still pastes the
  persona as it is saved.
- Setup no longer looks finished after the answer local or both while no local model can run
  (#523). Done (a new Local model row) and `setup --non-interactive` list it as left to do when
  neither Ollama nor LM Studio answers, or Ollama does not have `OLLAMA_MODEL`. `doctor`
  names the missing model too (`local_servers`, with the new key `missing_model` in `--json`)
  and says how to get a server that does not answer; a trigger's marker for Ollama's 404 gives
  the `ollama pull` command. Exit codes stay the same. Cloud models and servers on another
  computer are not checked.
- With saved settings (`config.toml` or `secrets.toml`), a trigger no longer loads `hashlib`
  before the call (#506): on Windows that is a native module, which antivirus software may scan
  each time.
- A key of only spaces is no key everywhere (#505): setup, Home, the Checks and Settings tabs,
  `secrets status` and `config show` called it set, while `doctor` and the call itself did not.
  When a blank environment variable overrides a saved key, setup, Home, the Checks and Settings
  tabs and `secrets status` now say so, as `doctor` does. `setup --api-key-stdin` lists an
  environment variable that overrides the key it saved as left to do.
- Ollama no longer drops the start of a long prompt (the instructions) without a word (#476).
  A draft that does not fit the model's context window gives `[promptmend: Ollama: the draft
  does not fit the model's context window; raise OLLAMA_NUM_CTX]`, and a reply that fills the
  window ends with the output-limit note. This needs Ollama 0.12.6 or later. The `default`
  profile alone nearly fills a 4,096-token window, so with it a small window now gives this
  marker. See "Ollama context window" in docs/configuration.md.
- A `config.toml` that is a link to a missing file, or a config folder (or one above it) that
  is a link to a missing folder, stops the triggers with a marker (#527): dotfiles that were
  moved or are not mounted. They ran on the defaults, so a saved `PROMPT_LOCAL_ONLY=true` and
  your own gate patterns were off without a word and a draft could go to the cloud.
  `config validate` and `doctor` report it as a problem (exit 4). A save that creates the
  missing file again warns that the earlier settings are not in it, and one that finds the
  folder missing says so in plain words.
- A config folder, or one above it, that your account cannot open stops the triggers with a
  marker (#529). It counted as "nothing saved", so a `PROMPT_LOCAL_ONLY=true` in its
  `config.toml` was off without a word and a draft could go to the cloud. The marker for a
  `config.toml` or `secrets.toml` that cannot be read now gives the reason and what to check;
  `config validate` and `doctor` report it as a problem (exit 4). If you keep every setting in
  the environment and have no access to that folder, correct the access.
- Half an emoji at the edge of a copied text is dropped instead of failing the call with
  `'utf-8' codec can't encode character` (#476).
- The usage history keeps a run whose model name looks like a secret (`WizardLM2:8x22b`,
  `MiniCPM4.1-8B`): it was dropped and counted as a lost write. The name itself is still never
  stored; the model shows as `not-recorded` (#480).
- `doctor` warns about lost history writes only until 30 days after the last one, then shows
  them as information; `tracking_incomplete` in `doctor --json` follows the same rule. The
  message says that `promptmend history reset` deletes every recorded run (#480).
- The data-protection gate finds more secrets (#474): GitHub's new installation tokens
  (`ghs_…_eyJ…`), Google `AQ.…` keys, the other GitLab and Slack token types, tokens of 15 more
  services (such as Atlassian, Google OAuth, HashiCorp Vault, Shopify and Stripe webhooks) and
  Slack and Discord webhook URLs, reported as the new finding `service_token`. It also reads a
  password written as `**Password:** …`, `<password>…</password>`, `DB_PASS=…` or in JSON
  escaped inside a string.
- The data-protection gate no longer blocks some harmless drafts (#475): version pins
  (`react@18.2.0`), git and scp addresses (`git@github.com:acme/app2.git`), a list of email
  addresses as an address with a password (it is still an email finding, which `-iok-` can
  send), and an assigned value that is only a placeholder (`password=${DB_PASSWORD_1}`,
  `$DB_PASS_1`, `<your-key-1>`) or starts as code does (`hash_password(…`,
  `config.tokens[…`). A real password of one of those shapes now passes too, and so does
  whatever follows the bracket (`password = decrypt(Winter2026!)`).
- Installing or upgrading no longer pulls in Typer 0.29 and Pydantic. Typer 0.29 loads
  Pydantic on every trigger, which makes each one start slower, and it changes the help
  text. Typer is held below 0.29 (#453).
- `config unset` no longer removes a whole section of `config.toml` (#454). It removed a
  name whatever its value, so `config unset ui` deleted a `[ui]` table and everything in it
  (a setting's name written as a table, `[OLLAMA_MODEL]`, likewise). It now removes only a
  plain value (an array of plain values too); a table, or an array holding a table or an
  inline table at any depth, is refused with exit 2: `'ui' in <path>/config.toml is a
  section, not a setting; edit the file by hand`.
- A key saved by hand in `config.toml` no longer blocks every save for good (#454). It made
  each `config set`, `config unset`, setup choice and interface save fail with `… is a
  secret; move it to the secret store before saving`, and `config unset NAME` refused it as
  a secret, so the file had to be edited by hand. `promptmend config unset
  OPENROUTER_API_KEY` (any key) now removes it from `config.toml`, without showing it or
  moving it, and says to save it with `promptmend secrets set OPENROUTER_API_KEY`; with
  two keys there, each is removed in turn, and saves work again once none is left. The
  interface's Remove key still works on the secrets file only. `config unset` still refuses
  a key `config.toml` does not hold, and in legacy mode, now saying to remove it from the
  secrets file with `promptmend secrets remove NAME` (it said to use a hidden prompt or
  `--stdin`, which `secrets remove` does not have). The refused save and the `config
  validate` finding (`OPENROUTER_API_KEY in config.toml is a secret; …`) now name both
  commands, and the save adds `until then nothing is saved in config.toml`.
- `promptmend history reset` now leaves none of the history's own files behind (#455): it
  also deletes the `history.lost.lock.<32 hex digits>.stale` files 0.27.0 and earlier left
  when killed while breaking a stale lock. docs/configuration.md ("Files and folders") now
  lists every lock and temp file of the history, `config.toml` and `secrets.toml`, what it is
  and when it goes.
- `promptmend stats` no longer exits 1 on a record another tool edited (#455), such as a
  time stored as a blob, a latency stored as text, infinite or negative (which `--json`
  printed as `Infinity`, not JSON), or a cost with no unit. Such a record is left out of every
  total, with its requests, and counted in a last line,
  `N record(s) could not be read and are not counted (edited by another tool?).`, and in
  the new `--json` key `unreadable_operations` (`schema_version` stays 1). `history last`
  still lists it as a stand-in. The History tab shows the same line under its stats, where
  it showed `error: the stats cannot be shown (TypeError)` and an empty table.
- `promptmend history prune --older-than` takes ASCII digits only (#455), as `history last
  -n` does: `١٢` or a fullwidth `３` is now a usage error (exit 2), not 12 or 3 days. The
  History tab's Prune form reads the same way.
- Interface: the History tab's "Last runs" table fits an 80-column terminal with no sideways
  scroll (#455; it took 96 cells with the default model). It shows the time to the minute,
  leaves out the provider column and shows the model as its last path segment
  (`gemini-3.5-flash-lite`; the whole id when it ends in `/`). A value too long for its
  column, measured in terminal cells, is cut with `…`, as are the longest outcomes
  (`validation_failed`, `clipboard_failed`, `concealed_refused`, `unexpected_error`) and
  the error kind `invalid_header`.
  `promptmend history last` is unchanged and shows every value whole.
- Setup's wizard and `setup --non-interactive` agree on a test with nothing to run (#456):
  with the answer local and no trigger that stays on this computer, the wizard's Done step
  said `✗ Test: failed`; it now says `– Test: not run`, as headless setup lists it as left to
  do, and the Test step's line is no longer shown as an error.
- An empty key in the environment no longer hides a saved key without a word (#456). With
  `OPENROUTER_API_KEY=` set but empty (or only spaces or tabs), the environment still wins
  over the secrets file (or the `.env` `PROMPTMEND_ENV` names), but the trigger's marker and
  `doctor`'s `keys` check now say `OPENROUTER_API_KEY is set and empty in the environment
  and overrides the saved key: unset OPENROUTER_API_KEY there` instead of advising
  `secrets set`. Neither shows the key. `doctor --json` adds `empty_in_environment` to each
  key's entry of the `keys` check; `schema_version` stays 1.
- `doctor`'s `keys` check names the command that sets a missing key (#456), in the trigger
  marker's own words: after `OPENROUTER_API_KEY is not set:` it adds ``run `promptmend
  secrets set OPENROUTER_API_KEY` in a terminal`` (in legacy mode, `add it to the .env that
  PROMPTMEND_ENV names`).
- `doctor` no longer reports a key of only spaces as set (#456): the key setting strips it,
  so every trigger that needs it failed while the `keys` check could pass. It is now not
  set, as a missing key.
- The interface's header and `doctor`'s verdict count problems and warnings with one
  builder and one wording (#456): warnings alone read `2 warnings. Check first: …` on every
  verdict line, never `No problems, 2 warnings`.
- The refusal `PROMPTMEND_ENV is set (<path>), so … would not be read` describes a key typed
  into that path as `<redacted, N chars>` instead of repeating it (#456).
- `python -m promptmend.cli` no longer exits 0 with nothing printed (#456): it says on stderr
  to run `promptmend` or `python -m promptmend.entry` instead, and exits 2.
- A key save can now be refused as stale (#413). When the interface and `secrets set` (or
  setup) saved two keys at the same moment, the later write replaced the file the other had
  just written and that key was lost without a message. A save or removal whose secrets file
  changed since it read it now writes nothing and says so: `secrets.toml changed while NAME
  was being saved (another save at the same moment?); nothing was written: run it again`.
- The usage history no longer leaves `history.lost.<pid>.tmp` or `history.spool.<pid>.tmp`
  behind for good (#413): `history reset` deletes them, and `stats`, `history last`,
  `history export` and `doctor` delete those older than a minute (a write killed between
  writing the file and putting it in place left one). The trigger path does not look for
  them.
- History: two processes can no longer both hold the sidecar lock after one breaks a lock a
  killed process left (#413). A process that found the lock stale could move aside the fresh
  lock another one had just taken, and a third process could take the lock in that moment:
  both went on writing the spool or the lost-write count at once, and a record or a count
  could be lost. The lock is gone (#487, see *Changed*).
- Interface: a digit pressed for another tab no longer bounces back to the tab you were on
  (#428). It did with the focus on one of Profiles' two buttons, Triggers' three buttons,
  History's picker, table or buttons, or the Try tab's result box: the digit of any tab but
  Home or Settings seemed to do nothing (`1` and `2` arrived only after the tab had flipped
  three times), the focus going to the old tab's next widget, which opened that tab again.
  Leaving any tab with the focus on it now gives the focus to the tab bar, as leaving Home
  already did; Home and Settings still focus their list as they open, and a digit typed in
  the Settings filter or the Try tab's draft is still text.
- `doctor`'s timing runs and setup's test no longer copy the stub's reply to the clipboard
  when `PROMPT_OUTPUT=clipboard` (#390). The stub run used your output setting, so with
  clipboard output it overwrote the clipboard, printed nothing and failed (`exit code 0, no
  output`); it now always prints the reply.
- The gate no longer blocks millisecond timestamps and long numeric IDs as card numbers
  (#397). Any run of 13 to 19 digits that passed the Luhn checksum counted as
  `payment_card`, which one random number in ten does, so about 10% of drafts with a
  timestamp such as `ts=1732700000000` or an 18-digit ID were blocked, with no `-iok-` way
  through. A number written without separators now also needs the prefix and length of a
  card brand (Visa, Mastercard, American Express, Discover, JCB, Diners Club, UnionPay; not
  Maestro), and so does a run of 13 or more digits together with the number next to it
  (`1732700000000 4521`). A card of one of these brands, with or without separators, and
  any grouped number that passes the checksum (`4111 1111 1111 1111`) are still blocked as
  before. A card of another brand written without separators is no longer found. A Unix
  time with a fraction (`1732700000.123456`) still counts as a grouped number.
- `promptmend espanso status`, `deploy` and `detach` never print a traceback (#401). An
  unexpected failure ends as one `error:` line on stderr and exit code 1, as in the other
  management commands. A bad `--on-conflict` value is now a usage error and exits 2 (it
  exited 1). In a management command's error text, and in the interface's, a key, token,
  password or card number (and what your `PROMPT_EXTRA_PATTERNS` match) is shown as
  `<redacted, N chars>`; an email address or a label in a path is kept.
- `promptmend espanso deploy` no longer overwrites an edit you save to a match file while it
  asks (#479): it writes nothing, says the files changed and exits 1. Run it again to see the
  new plan. `setup --non-interactive --deploy` checks the same way, as the interface already did.
- Interface: three dialog fixes (#483). In Settings, `u` on a key asks to delete that key; when
  it was not saved, a dialog offered another saved key instead of saying so. The Set key
  dialog names its key and no longer has a key picker. An editor that cannot start (not
  found, or an open quote in `$VISUAL` or `$EDITOR`) is reported; the interface froze. A blank
  variable counts as unset. A dialog's title shows a long path, or one with `[brackets]`,
  whole.
- Interface: in Settings, a key pressed right after an arrow (typed fast, or over a slow link)
  acts on the highlighted row (#501). `u` and Space could act on the row just left, and `u`
  resets a setting without asking. A `u` typed right after `/` no longer resets one either.
- Windows: `promptmend espanso deploy`, `setup` and `doctor` use the folder Espanso reads
  (#542): `ESPANSO_CONFIG_DIR`, `.espanso` and `.config\espanso` in your user folder were
  ignored, so the triggers were deployed where Espanso never looks.
- Windows: settings on a drive or share that is not connected no longer count as "nothing
  saved" (#542). `PROMPT_LOCAL_ONLY` and the gate settings were lost without a word; now the
  triggers send nothing and say so. `espanso deploy` and `detach` keep the record of files
  there.
- Windows: an Espanso that a deploy starts no longer takes over your terminal (#542). It gets
  the PromptMend settings saved in your Windows environment variables, not those set only in
  that terminal, which changed every trigger until the next restart, and the folder you ran
  the command in can be deleted again. It also starts from a path with `&`, `^`, `%` or
  brackets.
- An `espansod.exe` or `uv` in the current folder is never started (#542): both are looked up
  in the absolute folders of PATH only.
- Windows: a `[promptmend: …]` message that Espanso leaves on the clipboard is no longer sent as
  the next draft (#542). That happened after a trigger met an empty clipboard, an image or a
  password manager's item; the next trigger now says to copy your draft.
- Windows: a deploy or a save no longer fails when a virus scanner holds the file for a moment
  (#542); it tries again for about 2 seconds.
- Help texts that said less or other than what happens (#547): `improve --timeout` is the time
  limit of the whole call, retry included; `stats` no longer lists `-ip-` among the triggers that
  name their provider (it runs on `PROMPT_PRO_PROVIDER`); the Settings tab says that
  `PROMPT_PROFILE` is for the cloud triggers; and setup says that `general` writes in the
  language of your request.
- Docs (#547): the note of a reply the model stopped early, the Linux and Wayland builds of
  Espanso, and the WinGet and OpenAI key steps of uninstalling were missing.

## 0.27.0 - 2026-11-17

### Added
- The pro tier can run on Anthropic or OpenAI directly, not only through OpenRouter (#278).
  The new setting `PROMPT_PRO_PROVIDER` (`openrouter`, the default, `anthropic` or `openai`;
  empty means `openrouter`) picks which API `-ip-` and `promptmend improve --tier pro` call
  when the call names no provider; for `-ip-` it applies once the new match file is
  deployed. It is not `OPENROUTER_PRO_PROVIDER`, the endpoint pin inside OpenRouter. On
  OpenRouter the pro tier keeps its `OPENROUTER_PRO_*` settings; on Anthropic and OpenAI it
  runs that provider's own model, effort and output cap (`OPENAI_MODEL` is already the pro
  model, `gpt-6-luna`), with `PROMPT_PRO_TIMEOUT_SECONDS` and `PROMPT_PRO_PROFILE` on every
  provider. Anthropic is not benchmarked as the pro tier. It is gated like any cloud call
  and refused by `PROMPT_LOCAL_ONLY=true`. `--provider anthropic --tier pro` and `--provider
  openai --tier pro`, refused before, now run that provider's pro tier (in the interface's
  Try tab too); `--effort` stays refused for Anthropic. With the settings left as they are,
  the pro tier runs exactly as before. See
  [the pro tier](https://github.com/vlastimilbures/promptmend/blob/main/docs/usage.md#the-pro-tier).
- `promptmend doctor` has a `pro_provider` check (`doctor --json`: `pro_provider`,
  `deployed`, `stale`): it warns when the deployed `-ip-` is older and still names a
  provider other than the `PROMPT_PRO_PROVIDER` you set, so the setting does not reach it
  until `promptmend espanso deploy`. Home's Pro row says the same and shows the provider the
  deployed `-ip-` really calls, and the Triggers tab shows it as `… until redeployed`. Home's
  Rewrites and Pro rows now name the provider of the deployed trigger, so they match doctor;
  a match file deployed by 0.7.0 to 0.20.0 (the shell `cmd:` form) is read too, for these
  rows and doctor's `keys` check.

### Changed
- Anthropic (`--provider anthropic`, the commented-out `-ic-`): the default
  `ANTHROPIC_MODEL` is now `claude-sonnet-5-5` (Claude Sonnet 5.5, the current Sonnet), not
  `claude-sonnet-5` (#277); set `ANTHROPIC_MODEL=claude-sonnet-5` to keep the old one. Current
  Claude models think before they answer and that thinking counts against the output cap,
  so a rewrite could end with "used its whole output limit before writing any text". Each
  call now sends `output_config.effort` from the new `ANTHROPIC_EFFORT` setting (default
  `low`: short or no thinking on a rewrite; empty omits the field, for a model without an
  effort control), and `ANTHROPIC_MAX_TOKENS` now defaults to 8000, not 2400. No `thinking`
  field is sent: Claude Sonnet 5.5 rejects `disabled`. The effort is never sent to a model
  without an effort control, so a saved `ANTHROPIC_MODEL` of Claude Sonnet 4.5, Haiku 4.5,
  Opus 4.1, Opus 4, Sonnet 4 or any Claude 3 or 2 model keeps working; a level a model does
  not take (`xhigh` on a 4.6 model) is sent as set. Thinking is billed as output, so the
  most one call can cost in output rises from 2,400 to 8,000 tokens (about $0.024 to $0.08
  on Claude Sonnet 5.5), and a long reply may now end on the time-limit marker. `--effort`
  with `--provider anthropic` is still refused; its message now says to set
  `ANTHROPIC_EFFORT` instead. A live call on these defaults is still to be confirmed by the
  owner.
- `-ip-` no longer passes `--provider openrouter`, so it follows `PROMPT_PRO_PROVIDER`
  (OpenRouter by default, as before; #278), and its label is now `PromptMend: rewrite on the
  pro tier`. Deploy updates the match file; one you edited keeps the old line and stays on
  OpenRouter. `-if-` still names OpenRouter, since its model list is OpenRouter's. A bare
  `promptmend improve --tier pro` now runs on `PROMPT_PRO_PROVIDER`, not `PROMPT_PROVIDER`
  (as `-ip-` always ran on OpenRouter): with `PROMPT_PROVIDER` set to a provider without the
  pro tier, it was refused before; with `PROMPT_PROVIDER=anthropic` or `openai`, it now runs
  OpenRouter's pro tier unless `PROMPT_PRO_PROVIDER` says otherwise. Home, the Triggers tab,
  `promptmend doctor` (`keys`) and setup name the pro trigger's provider the same way, and
  doctor's `keys` message now reads `-ip- uses OpenAI` for a single trigger (not `use`).
- The API keys' file is now called "the secrets file" wherever PromptMend shows it (the
  `secrets` command's help and messages, `setup`, doctor and `config validate` findings, the
  interface), no longer "the secret store" (#284). It is `secrets.toml`, as before; the docs
  now say plainly that it is a plaintext file protected by its file permissions (mode 600, or
  an access list for your account alone on Windows), not by encryption.
- Windows: `promptmend doctor` and `config validate` now notice a `secrets.toml` whose access
  list was widened after it was written (#284): an entry or an owner other than your account,
  SYSTEM and Administrators (a symlinked file is checked where it points). The finding says
  to save a key again with `promptmend secrets set`, which rewrites the file private to your
  account; an access list that cannot be read is reported as not checked. Until now the
  access list was set and checked only when the file was written. macOS and Linux keep their
  mode check, whose hint now names `chmod 600`.
- https calls (the cloud providers and the daily update check) now check the server's
  certificate against the operating system's trust store (the macOS keychain, the Windows
  certificate store, the system CA bundle on Linux) through the new `truststore` dependency,
  not against certifi's bundle (#314). A company network that inspects HTTPS with a root IT
  installed in the system store now works without `SSL_CERT_FILE`. `SSL_CERT_FILE` and
  `SSL_CERT_DIR` still work as before and, when set, replace the trust store; where
  truststore cannot load, calls fall back to certifi's bundle, never to no verification.
  `promptmend doctor` reports which one applies in a new `tls` check (`doctor --json`:
  `verified_against`, `ca_variable`), and warns when either variable names a file or folder
  that is not there (without showing the path). An untrusted certificate now gives our own
  marker, `…: the server's certificate is not trusted by this computer (TLS verification
  failed: <reason>); see promptmend doctor`, with the operating system's reason shortened to
  one printable line, since part of it comes from the server's certificate. See
  [Certificates](https://github.com/vlastimilbures/promptmend/blob/main/docs/configuration.md#certificates).
- Data-protection gate: the Vietnamese patterns (the `vietnam_id_12` and `vietnam_id_9`
  national ID numbers and the Vietnamese confidentiality labels) are now a named pattern pack,
  `vn`, turned on by the new setting `PROMPT_GATE_PACKS` (a comma-separated list of packs;
  default `vn`, #231). With the default the gate flags exactly what it flagged before, under
  the same finding names, so no install is weakened by the upgrade. An empty value turns the
  pack off, which weakens the gate (docs/privacy.md "Pattern packs"); an unknown pack name is
  rejected when settings load. A Vietnamese password (`mật khẩu là …`) stays flagged whatever
  the setting. `doctor`, `config validate` and the interface scan the persona with the same
  packs. A pack that is off (also an empty `${VAR}` the value expanded from) shows as
  information in `doctor`'s new `gate_packs` check (`--json`: `packs`, `off`) and as a
  `note:` line from `config validate`, whose exit code it does not change.
- Match files: the `-iok-` comment names "a national ID number", and the cloud triggers'
  comments say "where your organisation's policy permits" (#231).
- The pro tier's time limit, `PROMPT_PRO_TIMEOUT_SECONDS`, now defaults to 45 seconds, not 60
  (#311, the owner's choice). Pro calls finish well within that in the
  [benchmark](https://github.com/vlastimilbures/promptmend/blob/main/docs/benchmark.md#at-a-glance) and on a scanned Windows laptop (p95 about 21 s,
  #304), and Espanso stays blocked, with no feedback, for as long as a stalled call lasts. To keep 60, run
  `promptmend config set PROMPT_PRO_TIMEOUT_SECONDS 60` (or set it in the environment or the
  `PROMPTMEND_ENV` file). The `-if-` form still offers 30, 60 and 120 s for one call; its
  `default` choice follows the setting.
- Ollama and LM Studio: the default `OLLAMA_BASE_URL` is now `http://127.0.0.1:11434` and
  `LMSTUDIO_BASE_URL` `http://127.0.0.1:1234/v1`, not `localhost` (#365). Windows tries
  `localhost` as `::1` first, where these servers do not listen by default, and waits about
  2 s for that refused connect on every `-il-`/`-ilm-` call. A saved `localhost` URL keeps
  working, and on Windows `promptmend doctor` (`local_servers`) now names it and where to
  change it (the `promptmend config set` command for a saved setting, else the environment or
  the `PROMPTMEND_ENV` file; `doctor --json` adds `slow_localhost`). A
  server that listens on `::1` only now needs its URL set explicitly (`http://[::1]:<port>`).
- Packaging: the WinGet manifests (#185) now use manifest schema 1.28.0
  (`ManifestVersion: 1.28.0` and the matching `$schema` headers), because winget-pkgs
  deprecated 1.10.0 and its bot refuses it. No field changed: 1.28.0 only adds optional ones.
  CI's `frozen-windows` job now installs a pinned winget-cli (v1.29.380, SHA-256 checked)
  before `winget validate`, since the runner's v1.11 knows schemas only up to 1.10.0.
- Windows: the exe (`promptmend-<version>-windows-x64.zip`, the one-command install's default
  channel and the WinGet package) is now built on Python 3.14 instead of 3.12 (#348), from
  0.27.0 on. On Windows with Python 3.12 the interface's background work (its
  checks, the update check, the setup plan) ran far slower while it was open. CI's
  `frozen-windows` job builds and tests the zip on the same Python, and
  `scripts/build_windows.py build` refuses a Python older than 3.13; the release checks the
  exe's Python too.
- Windows, uv channel: the one-command install with `PROMPTMEND_CHANNEL=uv` and
  `scripts/install_windows.ps1` now install on Python 3.13 or later (`--python ">=3.13"`),
  one uv finds or downloads (#348). uv picks the Python again on every `--force` install, so
  the update command `promptmend doctor` and the interface's About screen give on Windows
  carries the same option, as docs/install.md's uv section and Update table do. macOS and
  Linux are unchanged. The interface's 3.12 workaround stays for a uv install that still
  runs 3.12.
- README: shorter where it repeated itself (the providers, the highlights, the
  configuration example, a one-paragraph privacy section), and it now says that `-ip-` can
  run on Anthropic or OpenAI (`PROMPT_PRO_PROVIDER`) and names Anthropic's default model.

### Fixed
- A connection or transport failure's marker (`… request failed: …`) now repeats the
  error's text as one short printable line without brackets (at most 160 characters, and not
  at all when it matches a sensitive pattern), like a server's own reason. It could quote
  what the other side sent, such as a garbled status line, in full.
- `improve` and `persona`: loading the settings is now bounded by the watchdog too (#331).
  A load that a stalled file system (a redirected `%APPDATA%`, say) blocks ends within the
  call's `--timeout`, else the built-in 30 s, plus 2 s, with
  `[promptmend: the settings did not load within …s]` and exit code 0, instead of never.
  The configured limit takes over once the settings have loaded. A load of a second or more
  is named in the timed-out marker instead of the provider being blamed for all of it, and a
  run whose start-up and load used up the whole limit now ends at once with a marker saying
  which took the time (`starting up took …s` or `the settings took …s to load`) and sends
  nothing, instead of starting a call that could not finish in time.
- Settings: a malformed base URL (`OLLAMA_BASE_URL`, `LMSTUDIO_BASE_URL`,
  `OPENROUTER_BASE_URL`, `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`) is now refused when the
  settings load (#368): one that is not `http://` or `https://`, has no host, an unclosed
  `[` (`http://[::1`) or a bad port (`:99999`, `:abc`). Before, it was accepted and
  `promptmend doctor` (`local_servers`) crashed with a traceback on it. Such a value now
  stops every rewrite trigger with a marker until it is fixed, even one for a provider you
  do not use (`-p-` still pastes the persona), and `promptmend config validate` names it;
  the error names the setting but never quotes the URL. doctor's `local_servers` says the
  URL is not used and does not probe it (nor the default that repair mode puts in its place).
- `promptmend config set PROMPT_PROFILE_OVERRIDES …` (and the interface's Settings pane)
  wrote the list to `config.toml` as a TOML array, which settings then refused to read: every
  trigger pasted `[promptmend: PROMPT_PROFILE_OVERRIDES in config.toml must be text, a number
  or true/false]` until the line was removed. A list setting is now saved as its
  comma-separated text, and an array saved by an earlier version now loads, joined with
  commas, so an affected install works again without any change (#231). An array for any
  other setting, or one holding anything but text, is still refused.

## 0.26.0 - 2026-11-16

### Security
- certifi is now 2026.10.19 (#291), replacing a CA bundle with roots whose intermediate keys
  were compromised (PYSEC-2026-4320, GHSA-6q48-6c7w-9gw2). Constrained installs (the install
  scripts, which use the release's `constraints.txt`, Homebrew, and the WinGet/portable zip)
  get it with this release; a plain `pip install promptmend` or `uv tool install
  promptmend` already resolves the new certifi.

### Added
- OpenAI as a direct provider (`--provider openai`, #274), called at `/chat/completions` the
  way its reasoning models need: the output cap as `max_completion_tokens`, a top-level
  `reasoning_effort` and no temperature by default. New settings `OPENAI_API_KEY` (in the
  secret store), `OPENAI_MODEL` (`gpt-6-luna`), `OPENAI_BASE_URL` (https only),
  `OPENAI_MAX_TOKENS` (2400), `OPENAI_REASONING_EFFORT` (`low`; empty omits it) and
  `OPENAI_TEMPERATURE` (empty: none sent). It always leaves the machine, so the
  data-protection gate always runs and `PROMPT_LOCAL_ONLY=true` refuses it. Its usage records
  hold its token counts; OpenAI reports no cost, so the cost is unknown.
- A `-io-` trigger for OpenAI, shipped commented out like `-ic-`; it uses `PROMPT_PROFILE`.
- `promptmend doctor --timing [--runs N]` (#305) measures how fast this install starts the way
  Espanso runs it: `--version`, `persona` and a stub `-i-` trigger, each through the launcher
  and through the interpreter, the first run and the median of N warm ones (default 5), plus
  the interface's import time and each check's duration. The children run against the smoke
  test's local stub with a placeholder key, so no provider is called and its time is left out.
  `--json` adds a `timing` key (`schema_version` stays 1); plain `doctor` is unchanged.

### Changed
- Windows: the one-command install (`install.ps1`) now installs the frozen
  `promptmend.exe` by default (#185), which started 1.7 to 2.2 times faster than the uv
  install on a machine with endpoint scanning (#304). **Rerunning install.ps1 to update now
  installs the exe, next to an existing uv install; set `PROMPTMEND_CHANNEL=uv` to keep
  updating a uv install.** It then warns that both are installed and the triggers still call
  the uv one, and names the switch steps by the exe's full path. It downloads
  `promptmend-<version>-windows-x64.zip` from the same Release and refuses it, changing
  nothing, unless its SHA-256 is the one the release workflow wrote into that `install.ps1`
  (the release now renders the installer from the zip it built and checks the hash again
  before attaching both). The hash catches a corrupted or swapped download; it ships in the
  same release, so `gh attestation verify` remains the check of where the files came from.
  It unpacks the zip next to `%LOCALAPPDATA%\Programs\promptmend` and checks that every file
  arrived and the new exe starts, then swaps the folders (the old one renamed away and put
  back if the swap fails; interrupted, it is put back when possible, otherwise the next run
  keeps the `promptmend.old-…` folder and says so; renames retry while a scanner holds a
  file, and folders an interrupted run left are swept once an hour old); while a `promptmend.exe` from that folder runs,
  it stops and changes nothing. It adds the folder to the user PATH once (an unexpanded
  `%VARIABLE%` there stays one) and runs the exe's `promptmend doctor --no-clipboard`. It
  still never runs setup or a deploy. `PROMPTMEND_CHANNEL=uv` keeps the previous uv install (`PROMPTMEND_WHEEL` implies
  it), any other channel is refused, and `PROMPTMEND_ZIP` installs a local zip. The exe is
  not signed yet. `doctor` reports such an exe as the `installer` channel and names the
  one-command install as its update (`doctor --json` keeps `schema_version` 1). The frozen
  build is now compiled with `optimize=1`. docs/install.md: the exe is the recommended Windows
  channel ("The exe", no longer a preview), with uv as the alternative and the update,
  uninstall and switch-from-uv steps.
- The interface paints Home at once (#317): the rows that need only the settings (what `-i-`
  and `-ip-` run, the output mode) appear first, and the match files and Espanso, the usage
  history and the checks say `checking` until `doctor` and the deploy plan are read, then the
  whole screen fills in together (after every change and `r` too). Show diff, Deploy and
  Detach (Triggers) and Prune and Reset (History) are greyed out until then, and a first run
  offers the setup only once it knows nothing is installed. When the checks cannot run, their
  rows say `not checked` instead of the screen staying empty. With a slow Espanso the first
  rows appear in about 60 ms instead of after the whole check (1.5 s in a test with a slow
  doctor and plan). Holding `r` while Espanso hangs runs at most three checks at once.
  On Windows with Python 3.12 the interface now gives its background reads their turn
  (#348); the effect is still to be measured on a real machine.
- `--effort` is accepted with `--provider openai` too (it sets `OPENAI_REASONING_EFFORT` for
  the call); `--tier pro` stays OpenRouter only. The refusal names which providers take each
  option.
- The interface screenshots in the README and docs show version 0.25.0 and today's screens
  (no intro, no command line, no Previous install), and docs/interface.md no longer calls
  `setup` a question-and-answer alternative.
- `cli.py` is split into `sanitize.py` (the sanitiser), `pipeline.py` (the rewrite's
  steps, which the interface's Try tab now uses), `trigger.py` (the single output sink and
  improve's watchdog) and `commands/espanso.py` (#281). No command, option or output changes.
- Contributors: the prompt's fixed wordings now have one source, their variants in
  `prompts/default.md` (#283). `scripts/render_prompt_template.py` writes them into the `-p-`
  template, a test fails when the template is stale or when one of `default.md`'s own examples
  disagrees with the variants, and the benchmark reads them from the profile instead of
  keeping copies (see CONTRIBUTING "Change the default prompt"). No wording, snippet or score
  changes.
- The version is read from the installed metadata only where it is shown or recorded (#318),
  so importing the usage history, doctor, deploy, the update check or the interface no longer
  loads `importlib.metadata`; a trigger that records its run reads it only when it writes the
  row, after its output. The version shown is unchanged.
- The interface's Home no longer waits for pypi.org (#315). The update check runs beside the
  rest of a reload: until it answers, the Version row says `checking` (About: `checking
  pypi.org…`), then fills in on every tab at once; a proxy that blocks pypi.org (up to 3 s)
  no longer delays any other row, and quitting never waits for it. Ollama and LM Studio are
  asked at the same time, in the interface and in `doctor` (one probe timeout instead of
  two). A reload resolves the settings, looks up the launcher and reads the deploy manifest
  once, shared with doctor's checks, and builds the deploy plan once when Espanso's folder
  path is already resolved (a linked folder gets a second plan, so the interface reports
  exactly what `doctor` does). A uv install's launcher is read
  from uv's `uv-receipt.toml`, so neither the interface nor `doctor` runs `uv tool dir`
  (still the fallback when the receipt is missing or does not name an existing launcher).
  On Windows the Espanso queries of one reload or `doctor` run enumerate the processes
  once, and the uninstall registry is read only when Espanso is not found elsewhere.
  `doctor` and `doctor --json` output is unchanged, except that a uv tool install is now
  recognised (channel `uv`) even when `uv` is not on PATH.
- The triggers start faster and load fewer native modules, each a file an endpoint scanner
  inspects on Windows (#312): the built-in profiles are read as plain files on first use (no
  longer through `importlib.resources`, which pulled in zipfile, bz2 and lzma), and hashlib,
  ctypes, tempfile and unicodedata load only in the functions that need them (the
  data-protection gate skips unicodedata for an ASCII draft, with the same findings).
  `persona` and `improve` up to its provider call, with a local or a cloud provider, now load
  no extension module of their own: `_hashlib` and `unicodedata` are gone, and on macOS and
  Linux so is `_ctypes`, which the clipboard probe now loads only when the clipboard is read.
  Not fixed yet: the ones `import typer` loads itself (`_bz2`, `_lzma`, `_uuid`, and
  depending on the platform and Python version `select`, `_zstd`, or on Windows `_wmi` and
  `_ctypes`, for its console support) stay until a trigger entry runs without Typer (#313);
  on Windows Typer has therefore loaded `_ctypes` before the probe needs it. On macOS, Python
  3.13, `improve` adds 145 modules up to the provider call (167 before). No output changes.

- The interface opens faster (#316): only Home is built at start; every other tab, and the
  code behind it, is built the first time you open it (by its digit, the tab bar's arrows or
  a click), and the setup wizard the first time it opens, so the Try tab's stub server and the
  wizard no longer load before the first screen. A tab opened later shows the same moment as
  the others at once. On macOS, Python 3.13, the first paint loads 470 modules instead of 507
  (median of 15: `import promptmend.tui.app` 138 instead of 217 ms, first paint 219 instead
  of 337 ms). No screen, key or command changes.

- Contributors: setup's decisions and writes (where settings go, saving the provider, profile
  and keys, reading and installing the match files) live in one module, `setup_flow.py`
  (#282), and both the wizard and `setup --non-interactive`/`--plain` are presentation over
  it. It imports neither Typer nor Textual itself and never loads Textual; Typer still comes
  in through `commands.common`. No prompt, message, exit code, write or wizard screen changes.

### Removed
- **Breaking:** the transition paths from earlier releases (#275), ahead of 1.0.0. This breaks
  the earlier promise that `prompt-workflow` stays until 1.0.0.
  - The `prompt-workflow` command (the deprecated alias of `promptmend`) and
    `PROMPT_WORKFLOW_ENV` (the old name of `PROMPTMEND_ENV`). The install scripts no longer
    uninstall `espanso-prompt-rewriter`, and `doctor` no longer looks for a `prompt-workflow`
    launcher. Match files deployed by 0.18.0 or earlier are still recognised, and a deploy
    replaces them as `stale`.
  - The rename of the user folders from `prompt-workflow` to `promptmend`, which every
    management command ran first. `doctor --json` keeps the `folders` check's `legacy` and
    `conflicts` keys, now always empty.
  - Reading a `.env` that `PROMPTMEND_ENV` does not name: the one in the config folder, and an
    editable install's checkout `.env`. With `PROMPTMEND_ENV` set, nothing changes.
  - `promptmend config migrate`, `promptmend config rollback` and `promptmend profiles migrate`,
    with the interface's Migrate buttons and setup's "Earlier settings" step.

  **Upgrading:** before you upgrade, run `config migrate` (and, from a checkout install,
  `profiles migrate --checkout PATH`) with 0.25.0. Afterwards, a `.env` left in the config
  folder (or in the checkout of an editable install) is reported by `doctor` and
  `config validate`, and named by `setup`, until you remove it: set `PROMPTMEND_ENV` to it to keep using it, or save its settings again with `promptmend
  setup`. Contributors point `PROMPTMEND_ENV` at the checkout's `.env`. See docs/install.md,
  "From 0.25 or earlier".
- `docs/prompt-candidates/PLAN.md`, the decision record of the 2026-10-02 prompt rework (#276):
  `docs/` now holds only the user documentation. It stays in git
  (`git show v0.25.0:docs/prompt-candidates/PLAN.md`).

### Fixed
- Windows: the one-command install with `PROMPTMEND_CHANNEL=uv` and
  `scripts/install_windows.ps1` no longer break a uv install while a `promptmend` runs
  (#356): the open interface holds the tool's `Scripts\python.exe`, so uv uninstalled the old
  version, then stopped with `failed to remove directory …\Scripts: Access is denied`, and
  `promptmend` and every trigger failed with `ModuleNotFoundError` until the update was run
  again. Both now refuse before uv runs, leaving promptmend unchanged, while a process from
  uv's promptmend tool folder or uv's `promptmend.exe` launcher runs, as the exe channel does
  (best effort: checked once, before uv starts). A manual `uv tool install --force` still
  needs the interface and every running `promptmend` closed first. On Windows, `doctor` and the interface's About screen put "close the interface and
  any running promptmend, then" before a uv or checkout update command. docs/install.md
  ("Update") and docs/troubleshooting.md say how to recover.
- `promptmend doctor` now reports a match file you edited after a deploy as `modified`, not
  `foreign`, when Espanso's folder is reached through a link (#339), such as a
  `~/.config/espanso` linked from a dotfiles repository (or, on Windows, a folder spelled in
  another case). Unedited files were already `in sync`. doctor now compares the folder the
  link points to, as a deploy records it, as the interface's Triggers tab does; it still
  prints the folder as Espanso gives it.
- An `improve` trigger can no longer outlive its time limit (#307). A watchdog ends the run by
  the limit plus 2 seconds, counted from the start of the `promptmend` command's own code (not
  Python's start-up before it), with the usual `[promptmend: … timed out after …s]` marker,
  exit code 0 and empty stderr, even when a name lookup, proxy discovery, the clipboard or a
  server trickling its reply blocks; before, such a run could leave the trigger typed with
  nothing happening for as long as it hung, and other triggers would not expand meanwhile.
  Exactly one result is ever printed, no request is started once the watchdog steps in (one
  already connecting may still go out), and the usage history records such a run as
  `error_marker`, with the attempt in flight as a `timeout`. A run already printing its own result is never cut off. When the rewrite came
  back but its clipboard copy (clipboard output, `--copy`) stalls, the marker says the
  clipboard did not answer, the rewrite is pasted instead, and the run is recorded as
  `clipboard_failed`.
- Anthropic calls no longer send `PROMPT_TEMPERATURE` (default 0.2). Current Claude models
  (Opus 4.7, Sonnet 5 and later) reject a temperature with HTTP 400, so the default Anthropic
  setup and `-ic-` failed (#273). Anthropic has its own `ANTHROPIC_TEMPERATURE`, empty by
  default (no temperature is sent); `PROMPT_TEMPERATURE` still applies to OpenRouter, Ollama
  and LM Studio.
- A usage-history write that could be neither stored nor kept in `history.spool` is now always
  counted as lost (#335). When several triggers wrote at once, the lock of `history.spool` and
  `history.lost` could stay busy past the write's time budget, and such a write vanished
  without being counted, so `promptmend doctor` did not report it. It is now counted in an
  empty `history.lost.<random>.<n>.drop` file of its own, which needs no lock; doctor adds
  these to the count, and `promptmend history reset` deletes them. A data folder that takes
  no new file at all (a full disk, missing permissions) still loses the count; doctor reports
  such a folder when it can see that it is not writable.

### Documentation
- Troubleshooting: "The trigger stays and nothing happens" (#308), telling the cases apart
  with `promptmend history export` and `promptmend stats --by trigger --verbose` (`ok` or any
  outcome but a timeout: the CLI printed and Espanso did not paste; `error_marker` near the
  limit with a `timeout` attempt or none: the call stalled; no row: usually the process never
  finished), a run still going that blocks later triggers, the trigger's own call in a
  terminal, `promptmend doctor --timing` and `PROMPT_OUTPUT=clipboard` on a slow machine.
  README's "Never a blank paste" adds that Espanso shows nothing while the CLI runs, and
  docs/usage.md "While it runs" links the new entry.
- Troubleshooting: uv's `Failed to persist temporary file … Access is denied` on Windows, when
  a scanner holds a file in uv's cache (#357): set `$env:UV_NO_CACHE = "1"` before the
  one-command install with `PROMPTMEND_CHANNEL=uv` (or `install_windows.ps1`), or pass
  `--no-cache` to a manual `uv tool install`; the default exe channel does not install with uv.
  docs/install.md "One command with uv" links the entry.

## 0.25.0 - 2026-10-14

### Changed
- `setup` on a terminal always opens the full-screen wizard: `--provider` and `--profile`
  preselect that choice, `--deploy` puts the focus on the install button, and `--no-deploy`
  and `--no-smoke-test` leave out those steps, instead of switching to a line-by-line mode (#244). `--plain` is now
  the same as `--non-interactive`; line-by-line questions are gone, and without a terminal
  (stdin or stdout) `setup` exits 3 unless one of them is given.
- The interface reloads faster after each change: it asks Espanso for its folder and runs
  each launcher-lookup command once per reload instead of up to three times (#242).
- `promptmend --help` describes the tool in one sentence instead of a developer note, and
  the `config`, `profiles` and `history` command lists give `config show`, `migrate`,
  `rollback`, `profiles migrate` and `history prune` a one-line summary; each
  command's own `--help` keeps the full text (#247).
### Removed
- The `shell` command, the terminal command line with completion and live help (#239). Run
  each command in your terminal as it is, or use the interface.
- Home's command line in the interface (the `c` key) and its Recipes… button (#239). Every
  button's tooltip and every result still show the command it runs; Home still lists this
  session's commands and a few useful ones, and Copy last copies the latest.
- The `prompt-toolkit` dependency, used only by the `shell` command (#239).
- The interface's intro screen and its setting `PROMPT_UI_INTRO` (#245): the interface opens
  straight on Home. A saved or environment `PROMPT_UI_INTRO` is now ignored (doctor and
  `config validate` do not flag it; `config unset` refuses it, so delete a leftover line in
  `config.toml` by hand), and `promptmend ui --no-intro` is still accepted and does nothing. The Settings tab loses its Interface group.
- The Diagnostics tab's import-time check of the CLI (#245).
- The Diagnostics tab's table of every setting and its source (#245); the Settings tab and
  `promptmend config show` list each setting and where it comes from, and `config show` also
  names what each value overrides.
- The pre-1.0 migration code (#246): `config retire`, `config migrate --from`,
  `setup --migrate-from`, the interface's Previous install screen (Home's "Previous install…"
  and the setup wizard's "Earlier install…"), and doctor's `previous_install` check (its
  warning about another `promptmend` first on `PATH` stays, as `path_shadow`). To move from
  a checkout install, copy its `.env` into the config folder and run `config migrate`, and
  copy edited profiles with `profiles migrate --checkout PATH` (docs/install.md, "From a
  checkout install").
  `config rollback` still puts back a checkout's `.env` that an earlier `config retire` moved.
- Deploy no longer retires the `match/base.yml` that versions before 0.9 installed (#246): if
  it is still there, delete it by hand; `promptmend espanso status` lists it as yours.
### Fixed
- Usage history: a recorded run and `doctor` read `history.spool` and `history.lost` only
  under their lock, so on Windows they can no longer make another run's update of those files
  fail and lose that record, and a run that started before a management command moved the
  old `prompt-workflow` data folder no longer creates that folder again (that run's record is
  dropped) (#241).
- A TLS certificate failure (a corporate proxy, a self-signed endpoint) is reported at once
  instead of being retried a second later: the retry could not succeed, delayed the marker
  and added a second record to the usage history (#247).
- Setup's Done step no longer says "Match files: not installed" when the only files that
  differ are ones you edited and kept, which the Espanso step already says it leaves alone;
  it says how many of them were kept.
- Setup's Next no longer gets stuck on the provider, profile and API keys steps while
  `PROMPTMEND_ENV` is set: it says the choice is not saved (settings stay in that file) and
  moves on; the keys step and the Done checklist say to add each key to that file.
- Setup logs `config unset` when picking the default removed the setting, instead of a
  `config set` it did not run.
- The Profiles tab's "Migrate from checkout" asks for the checkout's folder when none was
  found, instead of naming a `--checkout` flag the interface cannot pass.
- Saving a setting or a key no longer replaces a symlinked `config.toml` or `secrets.toml`
  with a plain file: the file the link points to is written, so a copy kept in a dotfiles
  repo keeps getting the changes (#236).
- `improve --copy` no longer loses the rewrite when the copy fails: the error marker is
  followed by the rewrite, as with `PROMPT_OUTPUT=clipboard`, and the history records
  `clipboard_failed`.
- A reply in a code fence that the model then cut off (output limit) or stopped early now
  has its fence removed too, when the closing fence arrived before the stop; the note that it
  stopped early stays at the end. `--copy` copies the rewrite without that note, as
  `PROMPT_OUTPUT=clipboard` does.
- An unexpected error's marker, or a library's `ValueError`, no longer pastes a key its
  message quotes: such a word is described (`<redacted, N chars>`) instead, and the whole
  message when the secret spans several words (`Bearer …`, `password: …`, a spaced card
  number). A failed copy's message is treated the same way.
- `improve --source stdin` reads at most one character past the 50,000-character limit, so
  piping a huge file is refused at once (`Input is too long (over 50000 chars)`) instead of
  being loaded whole first.
- `promptmend config rollback` puts each `.env` back before it moves `config.toml` and
  `secrets.toml` into the backup, so a trigger that fires during the rollback, or a `.env`
  that cannot be put back, still runs on the saved settings and keys instead of the defaults
  (#238).
- When `promptmend config migrate` fails and cannot undo one of its own writes, the error
  now names the reason the migration failed, then `could not undo: <file>`, instead of only
  the error of the undo step. The migration record is then kept, and the message asks to
  run `promptmend config rollback`, which removes what the migration left (#238).

## 0.24.0 - 2026-10-08

### Added
- `promptmend setup` in a terminal now opens a full-screen setup, one step at a time:
  welcome, earlier settings (only when there is a `.env` or an earlier checkout install),
  provider and profile picked from a list that says what each is and which triggers use it,
  the API keys, Espanso's match files in words (not installed yet, up to date, you edited it)
  with an install button, the stub test, and a checklist of what is left with how to try
  `-i-`. Home's "Setup…" opens it, and a bare `promptmend` opens it by itself once while
  nothing is set up. `setup --plain` (or any of `--provider`, `--profile`, `--migrate-from`,
  `--deploy`/`--no-deploy`, `--no-smoke-test`) asks line by line as before;
  `--non-interactive` is unchanged.

### Fixed
- `setup` asks for every key the triggers need, not only the chosen provider's: picking
  Ollama no longer skips `OPENROUTER_API_KEY`, which `-i-` still needs, and no longer ends
  with "Setup finished" while `-i-` cannot work.
- `setup` run again with the same choices no longer rewrites `config.toml`.

### Changed
- `setup` line by line lists the providers and profiles with what each does, shows each
  match file's state in words, says "Not installed" (not "Dry run") when you answer no, and
  ends with how to try `-i-` or how many things are left to do.

## 0.23.0 - 2026-10-08

### Changed
- `config show` and the other commands that list settings show a key only as `<set>` or
  `<not set>`, no longer with its length (#222).
- Interface: in the Settings list, `u` (as `config unset`) puts a setting back to its default
  or opens Remove key; `r` now reloads there too, as on every other tab, so a reload can no
  longer undo a setting (#215).
- Faster start, most of all on Windows with endpoint scanning (#223): `promptmend --version`
  answers before the CLI loads (108 modules instead of 221 on macOS), and the triggers load
  httpx only for the provider call and the clipboard library only when they touch the
  clipboard (149 modules up to the call instead of 221).
- The install scripts (`install.ps1`, `install_windows.ps1`, `install_macos.sh`) compile the
  bytecode at install, so the first run after an install is no longer the slow one (#216).
- `doctor`'s `keys` check names the triggers that need a missing key, read from the match
  files Espanso has (or, before a deploy, the ones a deploy would write): `-i-, -iok-, -ip-,
  -if- use OpenRouter, but OPENROUTER_API_KEY is not set`. `PROMPT_PROVIDER` only counts for a
  bare `promptmend improve` and the Try tab, and alone it is a warning; its data gains
  `triggers` (#217).
- Interface: `PROMPT_PROVIDER` moved from Output to the Models group of the Settings tab, and
  its help says what it affects (a bare `promptmend improve` and the Try tab) (#217).
- `doctor`'s new `local_servers` check (information only) and the Triggers tab's State column
  say `needs Ollama` / `needs LM Studio` when a deployed local trigger's server does not
  answer. It asks only a server on this machine, with one short request; the deploy is
  unchanged: `-il-` and `-ilm-` stay active, `-ic-` stays commented out (#220).
- `promptmend stats` prints one line on the history before the numbers; the full explanation
  and the notes moved to `--verbose` (the JSON is unchanged). A real Try tab run is listed as
  trigger `-try-`, and a bare `promptmend improve` as `no trigger (direct call)` instead of
  `(none)` (#222).
- Interface: Home shows "Previous install…" only while there is one to offer (#222).
- `install.ps1`'s next steps name `promptmend` (the interface) too (#222).

### Fixed
- `doctor` no longer warns about the launcher on Windows when the match files call the same
  path written with `/` (or in another case) as this install (#212).
- The deployed `prompts-template.yml` no longer has the CLI path pasted into its header
  comment (#214).
- Interface: the Triggers tab shows the new states (`in sync`, or `missing` after a detach)
  as soon as a deploy or detach has written the files, without pressing `r` and without
  waiting for Espanso's restart (#215).
- Usage history: a write that misses its time budget (the first one on a slow machine, or
  under antivirus or endpoint scanning) is no longer lost. It waits in `history.spool` in the
  data folder (the same metadata columns, at most 100 records) until the next recorded run,
  `promptmend stats`, `promptmend history export` or `promptmend doctor` stores it.
  `history.lost` now counts only records that could not be kept at all. doctor's `history`
  warning says why and what to do, and its data gains `spooled` (#213).
- `doctor`'s `cli` check names the `.exe` on Windows, as the `install` check does (#222).
- `doctor` says `no calls yet` instead of `0 call(s) recorded in …` while the history file
  does not exist (#222).
- The deploy diff (`espanso status --diff`, Triggers "Show diff") says `(missing)` instead of
  `(on disk)` for a file that is not there yet (#222).
- Windows: PromptMend no longer reads Espanso's output, which `espansod.exe` writes to the
  terminal instead of to PromptMend (#209, #210, #211). The config folder is worked out as
  Espanso does (a portable `.espanso` folder next to the running `espansod.exe`, else
  `%APPDATA%\espanso`), so a portable Espanso gets the triggers; "running" is Espanso's
  named pipe, so `doctor` no longer calls a stopped Espanso running; Espanso is found in the
  running process, on PATH, in `%LOCALAPPDATA%\Programs\Espanso` or its uninstall entry,
  so a stale Windows Terminal PATH no longer reports it missing. A restart after a deploy
  runs Espanso in a hidden console of its own: quitting the interface no longer hangs, and
  Ctrl+C or closing the terminal no longer stops Espanso. `espanso.cmd` is not used any more,
  which also saves about half a second per Espanso call.

### Documentation
- Troubleshooting: slow start on Windows, with bytecode, an antivirus exclusion or a Dev
  Drive for uv's folders (`UV_TOOL_DIR`, `UV_PYTHON_INSTALL_DIR`) (#223, #216).
- Usage: the rule for which triggers a deploy turns on, and what a local trigger needs (#220).
- Install: why `prompt-workflow` is installed next to `promptmend`, and that it goes in 1.0.0
  ("Update", "Uninstall"; #221).
- Troubleshooting: `doctor`'s daily update check (`update-check.json`,
  `PROMPT_UPDATE_CHECK=false`) and its local server check (#222).
- Install: "Espanso on Windows": open Espanso once from the Start menu and accept its PATH
  and autostart offer, close every Windows Terminal window before the first `promptmend`
  command, and where a portable Espanso keeps its configuration (#218).
- Troubleshooting: on Windows, `promptmend` or `espanso` not recognized right after an
  install, and two Espanso instances after installing next to a portable copy (#218).
- Usage: the trigger list gives each trigger's key and whether the draft leaves the machine,
  and links the data-protection gate and `-iok-`; "The -if- form" lists the shipped models
  and how `model@endpoint` sets the endpoint pin (#219).
- Neutral wording: `-risk-` is described as a risk-analysis scaffold, and the gate's ID
  check as national ID numbers (Vietnamese formats only today); the match files and patterns
  are unchanged (#219).

## 0.22.0 - 2026-10-07

### Added
- A portable Windows build (#185): each GitHub Release now carries
  `promptmend-<version>-windows-x64.zip`, the CLI frozen with PyInstaller (a folder with
  `promptmend.exe` and its `_internal` folder, its own Python included), attested like the
  other release files. It is the base of the coming WinGet package `vlastimilbures.PromptMend`;
  until that is published it is a preview (unsigned). See docs/install.md, "Portable zip".
- `doctor` knows the `winget` install channel (the WinGet `Links` alias, else the package
  folder, neither holding the version, so the match files survive `winget upgrade`) and names
  `winget upgrade vlastimilbures.PromptMend` when a newer release exists. Its `cli` check data
  gains `frozen`. A frozen exe still in a temporary or versioned folder (straight from the
  zip or `Downloads\promptmend-<version>-windows-x64`) is refused as a launcher, with a hint
  to move it to a fixed place such as `%LOCALAPPDATA%\Programs\promptmend`.

### Changed
- In the frozen build, the interface's command line, `promptmend shell` and the setup check run
  the exe itself instead of `python -m promptmend.cli`, and the interface's import check says
  it does not apply.
- WinGet manifests for the coming package `vlastimilbures.PromptMend` (#185) are prepared:
  CI validates them and installs the Windows zip through `winget` on every pull request. The
  package is not on WinGet yet.

## 0.21.0 - 2026-10-07

### Added
- `promptmend shell` (#183): a plain command line for the terminal with the completion and
  live help of the interface's command line (Tab completes, the bar below explains the line).
  Enter runs the command in the same terminal, so `espanso deploy`, `config migrate` and
  `secrets set NAME` ask there as usual. `improve`, `persona` and `shell` are refused. A
  line that holds a key or gives a key's value is never run, and Enter replaces it on screen
  with `<value withheld>`; the history (memory only) keeps only lines that ran. It needs a
  terminal (exit 3 otherwise). New dependency: prompt_toolkit, loaded only by `shell`. See
  docs/commands.md, "shell".
- An update check (#197): `promptmend doctor` and a new first Home row, `Version`, say
  whether a newer release exists (`0.22.0 available`); doctor and the About screen give the
  update command for your install channel (for example
  `brew update && brew upgrade promptmend`). It is information only: doctor never warns about
  it, and Home stays "Ready". It asks pypi.org once a day, and at most once an hour after a
  failure (cached in `update-check.json` in the data folder), within 3 seconds, never from a
  trigger; pypi.org sees your IP address and a User-Agent naming PromptMend. New setting
  `PROMPT_UPDATE_CHECK` (default `true`); `false`, a value it rejects or a settings file it
  cannot read makes no request. `doctor --json` adds
  `latest`, `update_available` and `checked_at` to the `version` check. See docs/privacy.md,
  "Update check".

### Changed
- The interface's tab `2 Providers` is now `2 Settings` (#199): every setting and both API
  keys in one keyboard list, grouped (Output, Keys, Privacy, Models, History, Interface), each
  with a dot (a green `●` for a switch on, a key set or a value that is not the default; a
  grey `○` otherwise), its value and the file it comes from. Up/Down (or `j`/`k`) move, Space
  switches a true/false setting, Enter picks from a list or edits the value (checked as the
  CLI reads it, in the dialog), `r` resets it (`config unset`), `/` filters. On a key's row,
  Enter and `r` open the Set key and Remove key dialogs. The persona shows only as
  `<set, hidden>`. Each change logs its `promptmend config set|unset …` command on Home. The
  "Change setting", "Set key" and "Remove key" buttons are gone; the provider overview and
  the `PROMPT_LOCAL_ONLY` sentence moved to the Diagnostics tab. Home's Output row now names
  the tab that switches it, so paste or clipboard output is one Enter away (#198). See
  docs/interface.md, "Settings tab".
- The interface's command line also refuses `config set|get|unset` with a key's name and a
  value, or `config set` with a key-like value, before the value reaches a child's argv.
- A value your `PROMPT_EXTRA_PATTERNS` match now counts as a key wherever a command checks
  for one: `config set` refuses it, `config get` and `config show` do not print it, and the
  command lines of the interface and `promptmend shell` withhold it. The pattern setting
  itself is never hidden by its own patterns.

### Fixed
- The usage history uses SQLite's WAL journal only on SQLite 3.51.3 or later (#196). Before
  3.51.3, WAL could rarely reset a database, and the SQLite bundled with uv's and Homebrew's
  Pythons is older, so the history now keeps the rollback journal there and switches an
  existing WAL database back on its next recorded run. `promptmend doctor`'s `sqlite` check
  is OK on such a SQLite ("SQLite 3.50.4, rollback journal") instead of warning on every
  install, so Home says "Ready"; it warns only while a database is still in WAL on an old
  SQLite, and an unreadable version is INFO. The check's data gains `journal_mode`, and the
  interface's Diagnostics tab shows it.

### Documentation
- README is simpler (#200): no ASCII logo, a flow diagram (`docs/flow.mmd`, rendered into a
  light and a dark SVG by `scripts/render_diagram.py`) instead of the text one, one-sentence
  highlights, only the Home screenshot, the example collapsed, and one install command per OS.
  The channel and update/uninstall tables are in docs/install.md, whose "Update" section now
  also has the Windows redeploy note for upgrades from 0.20.0 or earlier (#18).
- The benchmark figures behind CONTRIBUTING's "Known gaps in the default prompt" moved to
  docs/benchmark.md ("Per-draft findings of the 2026-10 round"), its only home; the gaps link
  there. Gap 10 now says the v0.19.0 prompt copies a short pasted email on flash-lite.

## 0.20.1 - 2026-10-07

### Fixed
- Windows: every trigger that runs the CLI (`-i-`, `-iok-`, `-ip-`, `-if-`, `-il-`, `-ilm-`,
  `-ic-` and `-p-`) failed under Espanso and pasted `[Espanso]: An error occurred during
  rendering` (#18). Espanso runs a `type: shell` var through PowerShell on Windows, which
  cannot run a quoted path followed by arguments. The match files now call the CLI from
  `type: script` vars: Espanso starts the CLI directly with an argument list, no shell, on
  every system. After upgrading, run `promptmend espanso deploy` to replace the deployed
  match files (it recognises the old ones as its own). A trigger of your own copied from an
  older deployed file keeps the shell shape: rewrite it as shown in docs/usage.md, "Your own
  triggers".
- `improve` and `persona` print nothing on stderr, not even a Python warning or a library's
  message (they discard it), since a script var treats any stderr output as a failed
  expansion. A crash still exits nonzero, so Espanso still reports it. The `promptmend` and `prompt-workflow`
  commands now start through `promptmend.entry:main`.
- `promptmend espanso deploy` no longer refuses a CLI path holding `$`, a backtick or (on
  Windows) `% ^ & | < >`, which no shell reads any more. It still refuses a quote, a
  backslash, a control character, and what Espanso itself would replace in the path: `{{`
  (its variables) and `%HOME%`, `%CONFIG%` and `%PACKAGES%`.

### Documentation
- The Homebrew install adds `brew tap` and `brew trust --formula`: recent Homebrew refuses
  to load a formula from an untrusted third-party tap.

## 0.20.0 - 2026-10-07

### Added
- The interface's Home tab has a command line (#111): press `c` from any tab and type a
  `promptmend` command. It completes commands, options, setting names (after `config set`,
  `get` and `unset`; never a key name there), key names (only after `secrets set` and
  `secrets remove`) and profile names, and shows the command's usage and help as you type, or
  the usage error the CLI would print. Up and Down go back through this session's lines;
  Escape leaves it. A line that looks like it holds a key is never shown back or kept in that
  history. The footer shows `c Command`.
- Enter on that command line acts on the command (#111). A command that reads, previews,
  changes a setting or writes an export, asking nothing (`doctor`, `config show|get|set|unset|validate`, `secrets status`, `profiles list`,
  `stats`, `espanso status`, `history export`, any `--dry-run`, `--help` or `--version`) runs
  in a separate process, one at a time, with no input and at most 120 seconds; its output
  (keys redacted) and exit code appear below the line, and Home's session log lists it.
  `doctor` skips the clipboard there unless you pass `--clipboard`. `espanso deploy`,
  `espanso detach`, `config migrate`, `secrets set NAME`, `secrets remove`, `history prune`
  and `history reset` open their tab's dialog, which asks first as the buttons do
  (`--yes` and the like are ignored). `setup`, `config rollback`, `config retire` and
  `profiles migrate` say to run them in a terminal; `improve`, `persona` and `ui` are
  refused. `secrets set` with a value (or `--stdin`) after the key's name is cleared, not
  run or kept.
- Home has two more buttons (#111). Recipes… lists the commands Home suggests before you
  have done anything; picking one puts it on the command line, ready to edit, and runs
  nothing until Enter (`secrets set OPENROUTER_API_KEY` only fills in the key's name: Enter
  then opens the hidden key dialog). Copy last sends this session's latest command, exactly
  as Home's session log shows it (withheld values such as `<value withheld>` and placeholders
  included), to the terminal's clipboard (OSC 52; a terminal may need it allowed, or drop
  it); it is disabled until there is one, and the interface never reads the clipboard.
- The interface has a seventh tab, Try (#111, key `7`): type a draft, pick Local stub or Real
  provider, the provider, profile ("as configured" by default, as a trigger) and tier, and
  press Run to see the rewrite a trigger would paste. It never reads or writes the clipboard
  and runs in process, so the draft never goes into a command line. It reads the settings as
  a trigger does (an invalid one stops it with the marker), every run goes through the
  data-protection gate (a stub run exactly as its real call would), and a blocked draft
  shows the trigger's marker with nothing sent. Local stub (the default) answers on
  `127.0.0.1` with a placeholder key, calls no provider and records nothing. Real provider asks
  first (provider, model, base URL) and is recorded in the usage history as a direct call;
  Home's session log shows it as
  `promptmend improve --provider openrouter --source argument --text '<draft withheld>'`
  (with its profile and tier too). A line under the result gives the time, requests, tokens and the cost as
  reported, `unknown` or `not applicable`, never 0 for a cost nobody reported. The command
  line's refusal of `improve` now points at the Try tab, and the set-up smoke test's stub
  replies report token counts.
- `OLLAMA_NUM_CTX` sets Ollama's context window (`options.num_ctx`); empty (the default)
  sends nothing (#168).
- Windows: a one-command install (#186). Each GitHub Release now attaches `install.ps1`, with
  its version filled in; `powershell -ExecutionPolicy ByPass -c "irm
  https://github.com/vlastimilbures/promptmend/releases/latest/download/install.ps1 | iex"`
  installs uv if it is missing (winget, else uv's official installer), then the attested
  wheel and `constraints.txt` attached to that same Release, runs `uv tool update-shell`
  and `promptmend doctor --no-clipboard`, and prints `promptmend setup` and
  `promptmend espanso deploy` as the next steps without running them. It prints every
  command it runs; running it again updates in place. `PROMPTMEND_VERSION` picks another
  release (0.19.0 or later). CI runs it on Windows against the wheel it built, once with no uv
  on PATH, and dry-runs a rendered copy.

### Changed
- The interface's second tab is now labelled "2 Providers" (it was "Providers & keys"), so
  all seven tabs fit on an 80-column terminal. It still holds the keys.
- The interface's intro and About screen show the new PromptMend logo (a mended speech bubble
  beside the name), the same one that opens the README.

### Documentation
- The README is rewritten as a short landing page: what PromptMend does, screenshots of the
  Home and Try tabs, an example, install paths for macOS (Homebrew, uv), Windows (the
  one-command install, uv) and Linux, a quick start, the triggers and the key commands. It
  renders on PyPI too (absolute links, no GitHub-only syntax).
- The details moved to pages in `docs/`: install (verify, update, switch channel, uninstall,
  upgrading from older versions), usage, commands (options, scripting contract, exit codes),
  configuration (the complete settings reference), profiles, privacy, interface and
  troubleshooting. `docs/benchmark.md` opens with the current results at a glance, the only
  place the numbers are kept, which removes the README's contradicting figures.
- The package metadata names the project, its keywords and classifiers, and links the docs,
  issues and source on PyPI. The bug report form asks for the install channel,
  `promptmend --version` and `promptmend doctor --json`.

## 0.19.0 - 2026-10-06

### Breaking
- The project is renamed **PromptMend** (#169): the package (PyPI and wheel) is `promptmend`
  instead of `espanso-prompt-rewriter`, the command is `promptmend` instead of
  `prompt-workflow`, and the Python package is `promptmend` instead of `prompt_workflow`.
  `prompt-workflow` stays installed as a deprecated alias until 1.0.0: the triggers,
  `--help` and `--version` behave exactly as with `promptmend`, and every other command
  (and the interface) first prints one stderr line, "`prompt-workflow` is deprecated; use
  `promptmend` (removed in 1.0.0)". Usage lines name `promptmend` either way, and the
  interface's header, intro and About show PromptMend.
- The marker the triggers paste for an error or a note is `[promptmend: …]` (was
  `[prompt-workflow: …]`): a script that looks for the old prefix must look for the new one.
- The match labels in Espanso's search bar start with `PromptMend:` (was `prompt-workflow:`),
  and a deployed file's stamp is `# promptmend <version> (managed; edit at your own risk)`.
  A file an earlier release deployed, with its `# prompt-workflow` stamp and `prompt-workflow`
  launcher, still counts as ours (`stale`), so the next deploy replaces it without a
  conflict. A side-by-side copy is now `<name>.promptmend-new`. The `__PROMPT_WORKFLOW__`
  placeholder in the packaged match files is unchanged.
- OpenRouter calls carry `X-Title: promptmend` (was `espanso-prompt-rewriter`; the benchmark
  sends `promptmend-bench`), so the dashboard lists them under the new name.
- Upgrade: first `uv tool uninstall espanso-prompt-rewriter` (the triggers stop until the
  deploy), then `uv tool install promptmend==<version> -c <the release's constraints.txt>`,
  `promptmend espanso deploy` and `promptmend doctor`. The old tool must go first: both
  install a `prompt-workflow` launcher, so uv refuses `promptmend` next to it, and after a
  `--force` install, uninstalling the old tool later deletes the alias. If you already used
  `--force`, run `uv tool uninstall espanso-prompt-rewriter`, then install `promptmend` again
  with `--force`. `scripts/install_macos.sh` and `install_windows.ps1` uninstall
  `espanso-prompt-rewriter` themselves (one line says so) before installing. `doctor` warns while the deployed
  matches still call a `prompt-workflow` launcher, and its previous-install check, `setup` and
  `profiles migrate` still find a checkout from before the rename (its old project name,
  `src/prompt_workflow/prompts`, a `.venv/bin/prompt-workflow` launcher or uv receipt).
- The repository moved to https://github.com/vlastimilbures/promptmend (#169). GitHub
  redirects the old `espanso-prompt-rewriter` URLs, but update bookmarks and remotes
  (`git remote set-url origin https://github.com/vlastimilbures/promptmend.git`). The PyPI
  project is `promptmend`, and the Homebrew formula is `promptmend`
  (`brew install vlastimilbures/tap/promptmend`).

### Added
- `promptmend doctor` has a `folders` check (#169): it warns while an old
  `prompt-workflow` folder is still in use, or holds entries left behind because the new
  folder has its own.
- `OPENROUTER_DATA_COLLECTION` (`allow` or `deny`, empty by default) sets OpenRouter's
  `provider.data_collection` routing field on every OpenRouter call, both tiers (#29). `deny`
  routes only to endpoints that do not store or train on requests; empty, the default, leaves
  the request body unchanged. The default `google-ai-studio/flex` pin served a `deny` call
  when checked; if a pinned endpoint does not qualify, OpenRouter falls back to one that does
  while `OPENROUTER_ALLOW_FALLBACKS=true`, and otherwise the trigger pastes an HTTP error
  marker. README "What is sent, and to whom" and the Configuration table describe it.
- The release workflow can upload each release's sdist and wheel to PyPI as
  `promptmend`, by trusted publishing (no stored token), once the owner turns it
  on with the repository variable `PYPI_PUBLISH` (#95). The new `pypi` job runs after the
  GitHub Release is published, holds only the OIDC token, and uploads the files the release
  job attested, never a rebuild.
- `scripts/brew_formula.py` writes the Homebrew formula for the project's own tap
  (`vlastimilbures/homebrew-tap`, formula `promptmend`) from `uv.lock`: the Release's
  sdist plus one resource per runtime dependency, each pinned by SHA-256 (#95).
- README "Install", "Updating" and "Uninstall" cover each channel: uv from PyPI or from a
  GitHub Release, and Homebrew (the PyPI and Homebrew channels start with 0.19.0), with the
  tap trust note and how to switch channels (#96). Scoop and WinGet are no longer planned.
- `promptmend espanso status` and the interface's Triggers tab also list every other
  `.yml`/`.yaml` file in Espanso's `match/` folder, such as Espanso's own `base.yml` or your
  own variants, as `yours`: not managed, never touched by `deploy` or `detach` (#38). Our
  backups, side-by-side copies and subfolders such as `packages/` are not listed; a symlinked
  file is listed and marked as a link. These lines never change the exit code.

- Clipboard output: with `PROMPT_OUTPUT=clipboard` (`promptmend config set PROMPT_OUTPUT
  clipboard`, or the interface) the improve triggers put the rewrite on the clipboard and paste
  nothing, so the trigger just vanishes and you paste when ready; switching windows during a
  long wait no longer sends the paste elsewhere. Error markers, the `-iok-` "sent despite" note
  and the cut-off note still paste; if the clipboard cannot be written, the rewrite is pasted
  after a marker. `improve --output paste|clipboard` overrides the setting for one call. README
  "Clipboard output" (#134, #23).
- The interface opens with a short intro: an ASCII wordmark (text only on a terminal of 70
  columns or fewer), the name, version and a tagline (#112). It closes after 0.8 s or on any
  key or click, and that key does nothing else. `promptmend ui --no-intro`, or the new
  setting `PROMPT_UI_INTRO=false` (default `true`; the triggers ignore it), skips it. When an
  earlier checkout install is found, its screen opens once the intro has closed.
- `a` in the interface opens an About screen: version, install channel, Python and Textual
  versions, the settings and history folders, licence and repository (#112).
- The interface teaches its headless commands (#111). Each button's tooltip shows the command
  that does the same in a terminal; each result of a change starts with the command it was
  (`$ promptmend config set PROMPT_TIMEOUT_SECONDS 45`, a value that looks like a key
  shown as `<value withheld>`); and Home lists this session's commands, or six recipes such
  as `promptmend espanso status --diff` before there are any. A test parses every one
  of these commands against the CLI.

### Fixed
- `promptmend espanso deploy` finds Homebrew's stable `bin/` launcher also when Python
  reports the formula's virtualenv through Homebrew's `opt/<formula>` link rather than its
  Cellar path; before, it fell back to the running script, labelled `script` instead of
  `homebrew` (#95).
- Interface: the header puts the status (`ok`, `1 problem, 2 warnings`) before "set up and
  manage", so a narrow terminal cuts the tagline instead of the status (#174).
- Interface: the Diagnostics settings table and the Providers & keys key table show a file
  under your home folder as `~/…` (in "From", "Also set in" and the "overrides …" and
  "invalid value in …" notes), so the column keeps the file name; `config show` still prints
  the full path (#174).
- Interface: Home's headline no longer shows a check's Markdown backticks around a command
  (#174).

### Changed
- The user folders are named `promptmend` now (#169): settings in `~/.config/promptmend/`
  (`%APPDATA%\promptmend\`), the usage history and deploy manifest in
  `~/.local/share/promptmend/` (`%LOCALAPPDATA%\promptmend\`). The first management command
  or the interface (not `improve`, `persona`, help, `--version`, an unknown command or shell
  completion) renames the old `prompt-workflow` folders and prints one line per folder on
  stderr; until then the triggers keep using the old ones. A config folder holding the `.env`
  that `PROMPTMEND_ENV`/`PROMPT_WORKFLOW_ENV` names, or a symlinked old folder, is not moved
  (doctor says what to do). A rename keeps `secrets.toml` private; when both folders
  exist only what the new one lacks is moved and nothing is overwritten; `migration.json`'s
  paths follow, so `config rollback` still works; a move that fails is retried by the next
  command. README "Updating" describes it.
- `PROMPTMEND_ENV` names the legacy-mode `.env` (#169). `PROMPT_WORKFLOW_ENV` still works as
  its old name; when both are set, `PROMPTMEND_ENV` wins.
- Interface: the intro no longer closes by itself after 0.8 s; it stays until you press
  Enter, Escape or any other key, or click, and that key does nothing else (#173). A muted
  line under it says so and names the command that turns it off:
  `promptmend config set PROMPT_UI_INTRO false`. `ui --no-intro` still skips it once.
- README "CLI" documents the `[promptmend: …]` marker as the stable way for a script to
  tell a failed `improve` run from a rewrite, since the exit code is always 0 (#32).
- The `default` prompt's two examples now open `CONTEXT` with your `PROMPT_PERSONA` (a new
  `{{PERSONA_OPENING}}` token, filled like `{{PERSONA_RULE}}`; without a persona they read as
  before), so a rewrite no longer drops the persona the rule asks for (#49). On the bench with
  a fictitious persona it opened `CONTEXT` in 105 of 105 scored runs on both default models
  (before: 100 on flash-lite, 96 on gpt-6-luna).
- The inputs step no longer contradicts "Execute, but state assumptions up front": it adds
  "if step 1 says execute, state your assumption instead and ask only about a gap that blocks
  the task" (#46). The independent review now reads "Use a separate agent with [domain] domain
  knowledge if you can run one, otherwise review as an independent expert in that domain
  would: …", so it also works in a plain chat; "validate them with me" is kept. The `-p-`
  snippet carries both wordings. docs/benchmark.md has the before/after results.
- The `default` prompt no longer quotes the bench's own drafts (#48): its two examples are new
  situations (a summary of training notes, a catering delivery time), and its decision rules
  name other readers and lengths ("a brief letter to a tax office" instead of "a quick email
  to a regulator"; no "Herr Maier", landlord, help-center, "two-line" or "one-paragraph").
  The rules themselves are unchanged. On the bench (docs/benchmark.md) flash-lite passed 122
  of 132 runs (before: 115), with 3 `<CONTEXT>…</GOAL>` slips as before, and copied pasted
  material in every `pasted` run (before: none).
- Bench (`scripts/bench_models.py`, #48): a frozen `holdout` suite of 8 new drafts no prompt
  was tuned on (`--suite holdout`, not part of `all`); a test that fails when a profile or the
  `-p-` template quotes any bench draft (a three-word phrase or a name) or any holdout
  specific; the contested review labels of `quick-ceo`, `memo` and `outliers` accept either
  answer; and the report adds the mean `[REVIEW: …]` count per rewrite for each draft.
- README's example output was regenerated with the v0.19.0 prompt on the default standard
  model, without a persona, and is labelled with both (#40).
- README "Privacy and data protection" and `.env.example` explain that a local alias of an
  Ollama cloud model (`ollama cp gpt-oss:120b-cloud my-model`) has no `cloud` tag, so it counts
  as local: the gate does not run and `PROMPT_LOCAL_ONLY` does not refuse it. Set
  `PROMPT_GATE_LOCAL=true` to gate it (#33).
- Development: strict mypy now checks `tests/` as well as `src/` and `scripts/` (#41). The
  tests see the real types of the bench, release and lock-check scripts they load, instead of
  an untyped module.

### Removed
- The static `-prompt-` form ("Act as {{role}}", objective, context, constraints, output) in
  `prompts-core.yml` (#38). `-p-` already gives the golden CONTEXT…OUTPUTS template to fill
  in. `prompts-core.yml` now holds only `-risk-`. Your deployed copy shows as `stale` until you
  run `promptmend espanso deploy`, which updates it like any unedited file (no conflict
  question, no backup).
- The interface's Home tab is redesigned (#112). A headline names the most urgent problem
  and the tab that fixes it ("Almost ready: one match file was edited since the last deploy.
  -> 4 Triggers"), or says "Ready: type -i- in any text field." Below it, one row each for
  what `-i-` and `-ip-` run (provider, model, whether the key is set), the match files and
  Espanso, the usage history, where the rewrite goes (`PROMPT_OUTPUT`) and every doctor check counted, each with a status word (ok,
  warn, FAIL), never colour alone. The header shows a status pill after the version: `ok`,
  or how many checks fail and warn (`1 problem, 2 warnings`). The full list of checks moved
  to the Diagnostics tab, where it already was.

## 0.18.0 - 2026-10-06

### Security
- Every repeat in the gate's built-in patterns is now bounded, as the code comment already
  claimed (#36). The JWT pattern's three unbounded segments made a 50,000-character draft of
  `eyJ-` repeats take about 0.29 s of CPU to scan (and 4.5 s at 200,000 characters); the worst
  50,000-character case found now takes about 0.05 s. A pattern now reads only what it needs
  to know a secret is there: a vendor key's minimum length, a JWT's header and the start of
  its payload (`eyJ` and 7 more characters; the signature is no longer required), and a
  Bearer token's first 16 characters, one of them a letter, digit or underscore (no word
  boundary required after it). A JWT header longer than 8,192 characters or a private-key
  label longer than 64 counts as a match. So the gate flags what it flagged before, plus a
  JWT without its signature, a very long `eyJ…` run and a long upper-case `-----BEGIN` label,
  with three exceptions it no longer flags: a "JWT" whose payload does not start with `eyJ`
  (real payloads are JSON objects, so they always do), a Bearer token whose first 16
  characters are only dots and hyphens, and more than 256 whitespace characters between
  `Bearer` and its token. A test checks that no built-in pattern has an unbounded repeat.
- An invalid `PROMPT_EXTRA_PATTERNS` regex (including a repeat count too large for the regex
  engine, or nesting too deep to compile) is now rejected when settings load, naming the
  entry but never the pattern (#36). `config validate`, `config set`, `doctor` and the
  interface report it instead of only the cloud triggers, and every rewrite trigger, local
  ones too, prints a marker until it is fixed (`-p-` still pastes the persona; before, the
  local triggers ran and the usage history silently dropped each record). README and `.env.example` now warn against patterns with
  nested quantifiers, which can take exponential time on every draft.
- An Ollama cloud model is recognised in any letter case and with a pinned digest
  (`GPT-OSS:120B-CLOUD`, `gpt-oss:Cloud`, `gpt-oss:120b-cloud@sha256:…`) (#33). Before, such a
  spelling counted as local: the data-protection gate did not run, `PROMPT_LOCAL_ONLY=true` did
  not refuse it, the interface's Providers tab showed it as local and the usage history
  recorded its cost as `not_applicable`. Only the tag counts, so a name such as
  `cloudy-llama:7b` stays local.
- An error that quotes a rejected value no longer repeats one that matches your
  `PROMPT_EXTRA_PATTERNS` (#32): for example `PROMPT_PROVIDER=PRJ-12345` with the pattern
  `PRJ-\d+` now pastes `Unknown provider <redacted, 9 chars>`, and a bad
  `PROMPT_TIMEOUT_SECONDS` matching a pattern is described in the marker and in
  `config validate`. `config show` still shows the
  patterns themselves.
- `--tier` with an unknown value is quoted like every other rejected value (#32), so a
  key-shaped one is described instead of pasted back.

### Added
- `config validate`, `doctor` and the interface's Home and Diagnostics tabs now scan
  `PROMPT_PERSONA` with the data-protection gate's patterns (the built-in ones and
  `PROMPT_EXTRA_PATTERNS`) once (#29). The persona goes with every cloud call in the system
  prompt and the gate never scans it, so a match is now reported by finding name only, never
  the text: `config validate` lists it as a problem (exit 4) and doctor's new `persona` check
  warns. Nothing changes on the triggers. A persona that is never sent is not flagged: when
  neither `PROMPT_PROFILE` nor `PROMPT_PRO_PROFILE` uses `{{PERSONA_RULE}}` (e.g. `general`),
  or with `PROMPT_LOCAL_ONLY=true` and `PROMPT_GATE_LOCAL` off. A persona that cannot be read
  shows as such in doctor instead of "not set".
- `PROMPT_GATE_LOCAL` (default `false`) (#33): `true` runs the data-protection gate for Ollama
  and LM Studio on `localhost` too, with the same override rules, for a local server that
  relays to a cloud API (LiteLLM, an SSH tunnel). `PROMPT_LOCAL_ONLY` still allows them. A
  draft it blocks pastes `[prompt-workflow: Blocked call to the local server …]`.
- The interface's header now shows the installed version next to the name
  (`prompt-workflow 0.17.0 — set up and manage`) on every screen (#112).
- `OPENROUTER_PRO_MAX_TOKENS` (default empty) (#31): the output cap for the pro tier (`-ip-`,
  `-if-`, `--tier pro`), whose reasoning counts against it. Empty keeps today's behaviour, the
  pro tier sharing `OPENROUTER_MAX_TOKENS` (`2400`) with the standard tier. `--max-tokens` and
  a max-tokens pick in `-if-` still win; the popup's `default` now keeps this setting.

### Changed
- `config set` and `config unset` (and the interface's settings and profile forms) warns, naming the findings
  only, when a saved change leaves a `PROMPT_PERSONA` that the gate's patterns match and that
  the profiles send, as `config validate` would flag it. The value is still saved (exit 0).
- With `PROMPT_GATE_LOCAL=true`, a blocked cloud call no longer suggests a local trigger
  (`-il-`) or a local model, which the gate would block too. The message without it is
  unchanged.
- An invalid `PROMPT_EXTRA_PATTERNS` regex is now named as `entry N (custom_N)`, the name a
  finding of that entry gets (both count the non-empty entries from 1).
- `config show` prints `(empty)` for a setting set to an empty value on purpose (such as
  `PROMPT_TEMPERATURE=`), instead of a blank; `config get` still prints the raw value.
- README Triggers: a tip to use `-ip-` for a draft that pastes an email or thread, since `-i-`'s
  faster model often summarises short pasted material instead of copying it (#42).
- Match files (#38, #23, #41): every match, the commented-out `-ic-` too, has a `label:`
  (`prompt-workflow: …`), so Espanso's search bar names each trigger instead of showing
  `{{output}}`. The `-if-` model list now starts with, and defaults to, `default`, which keeps
  `OPENROUTER_PRO_MODEL` and its `OPENROUTER_PRO_PROVIDER` pin, as the comment and README
  already said (with the shipped settings that is the same `openai/gpt-6-luna@openai` as
  before; with a custom pro model it now follows that model and uses `PROMPT_PRO_PROFILE` if
  set, where the old fixed default used `PROMPT_PROFILE`). The `-if-` timeout list stops at 120 s (`180` removed), since Espanso blocks every
  other trigger while a call runs. The `-ip-` comment quotes the 2026-10-04 bench (about 6 s
  median, 9 s p95) instead of "~5-8 s". Run `prompt-workflow espanso deploy` to update the
  deployed matches; until then `doctor` reports them as `stale`.
- README and `.env.example` say that an `http://` Ollama or LM Studio base URL on another
  machine sends the draft in clear text over the network (only the cloud providers require
  `https://`) (#33).
- README "Privacy and data protection" has a new "What is sent, and to whom" section (#29): the
  system prompt, including your `PROMPT_PERSONA`, goes with every call and is not scanned by the
  data-protection gate; OpenRouter calls reach OpenRouter and an upstream endpoint (the pinned
  one, or another while `OPENROUTER_ALLOW_FALLBACKS` is `true`, the default) and carry an
  `X-Title` header naming this app; keys travel only as the authentication header. The
  introduction no longer suggests that only the draft is sent.
- Docs (#41): the README, `.env.example` and CONTRIBUTING say that on macOS and Linux the config
  folder (`config.toml`, `secrets.toml`, `.env`, `profiles/`) is `$XDG_CONFIG_HOME/prompt-workflow/`
  when `XDG_CONFIG_HOME` is set (Windows always uses `%APPDATA%\prompt-workflow\`); the pro
  tier's latency is quoted from the 2026-10-04 bench (median 5.6 s, p95 9.2 s) everywhere;
  CONTRIBUTING says CI runs the tests with `--cov` and a 95 % floor, and its project tree lists
  `previous_install.py` (a test now checks the tree names every module).
- README tips (#23, #38): do not type or switch windows while a rewrite runs, since Espanso
  pastes it wherever the focus is when the answer arrives (the usage history write adds up to
  0.25 s, 1 s on the first write); on Linux the clipboard needs `xclip`, `xsel` or
  `wl-clipboard`; select, copy and type `-i-` to rewrite text in place; with a release wheel,
  put your own trigger variants in a match file of your own, which `prompt-workflow espanso
  deploy` never touches, since editing a deployed file stops its updates. The Windows install
  script is now run with `-ExecutionPolicy Bypass -File` instead of changing the policy.
- The benchmark's method and result tables moved from README to `docs/benchmark.md` (#40);
  README keeps a short "Model benchmark" summary (the default models, their pass counts and
  latency) and links there. Each results heading now names the release whose prompt it scored
  (the current table: the prompt of v0.14.0, unchanged since), and the README's
  example output says it came from v0.7.0 on `google/gemini-3.5-flash-lite`.
- The bench (`scripts/bench_models.py`) reports what its pass rates measure (#48). Each check's
  name starts with its kind (`struct:`, `branch:` or `draft:`), and below the unchanged `pass`
  column the report gives each kind's pass rate, over the runs scored on it, and the overall
  one with a Wilson 95% interval. Two new checks: the configured persona must be in `CONTEXT`
  unless the draft states its own role (not scored on a `--persona none` run; #49), and an
  `INPUTS` or `OUTPUTS` that opens with "None" must not then ask for something with
  `[REVIEW: …]`. `kept` no longer counts a key found only in `INPUTS`, unless the draft pastes
  material. So pass counts and `kept` from earlier runs are not directly comparable with new
  ones (`docs/benchmark.md`). The bench's note on the drafts once held out now says they are no
  longer held out, and the benchmark notes say the blind pairwise judgement of 0.11.0 was a
  one-off by hand whose harness is not in the repository.
- A `.env` that is not UTF-8 (UTF-16, say) is now a marker on the triggers,
  `[prompt-workflow: the checkout's .env is not UTF-8 text; save it as UTF-8]` (or "the .env
  in the user config folder", "the .env named by PROMPT_WORKFLOW_ENV"), instead of being
  skipped silently for the next `.env` or the defaults (#32). A persona set in the real
  environment is still printed by `persona`.
- An unquoted `PROMPT_EXTRA_PATTERNS` value cut at ` #` (a comment) now stops every rewrite
  trigger with `[prompt-workflow: the value of PROMPT_EXTRA_PATTERNS was cut at ' #' (a comment);
  quote the value]` instead of running the gate on part of the patterns (#32). A `PROMPT_PERSONA`
  cut that way is still read as before. For both, `config validate` (exit 4), `doctor` and
  the interface report the cut, and `config migrate` refuses until the value is quoted, so a
  regex such as `ticket #\d{5}` is never carried into `config.toml` as `ticket`. A ` # note`
  after any other setting stays an ordinary comment.
- `--tier pro` and `--effort` apply only to OpenRouter (#31): with `--provider ollama`,
  `lmstudio` or `anthropic` (or that `PROMPT_PROVIDER`), `improve` now pastes
  `[prompt-workflow: --tier pro applies only to OpenRouter, not 'ollama']` and makes no call,
  where it used to ignore the option silently. `--tier standard` and `--effort default` still
  pass. No trigger is affected: none passes either option to another provider.
- An empty `PROMPT_TEMPERATURE` (set, but to nothing: `PROMPT_TEMPERATURE=` in a `.env`, `""`
  in `config.toml`, or `prompt-workflow config set PROMPT_TEMPERATURE ""`) now sends no
  temperature to any provider, for models that reject the field (#31); before, it was an
  error. Unset (or `config unset`) keeps the default `0.2`.

### Removed
- The unshipped candidate prompts `docs/prompt-candidates/B.md` to `I2.md` (#41). They stay in
  git (`git show v0.17.0:docs/prompt-candidates/I2.md`); `PLAN.md` remains as the decision
  record and now says which candidate shipped.

### Fixed
- The bench's accounting (#39): latency (`p50`, `p95`) times only the HTTP attempt that
  answered, not a failed first attempt or the wait before a retry, and `results.json` records
  `retries` (the HTTP attempts after the first) instead of `retried`. Runs skipped once the
  budget is spent no longer count as failures: the report shows them in a new `skip` column
  and prints `-` instead of `nan` for a setup with no finished run. `p95` is the nearest-rank
  95th percentile and is shown only from 20 runs on. A `null` cost no longer crashes a run,
  any other unexpected error becomes that run's error instead of stopping the bench, and
  `results.json` is rewritten after every finished run. Every HTTP attempt's reported cost,
  failed and retried ones included, now counts against `--budget` (through the usage observer
  of #87); an attempt that reports no cost is counted apart, never as 0, and named in the
  total. `cost` in `results.json` is `null` when no attempt reported one.
- `persona` (`-p-`) prints your `PROMPT_PERSONA` even while another setting is invalid or the
  secret store is broken (#32); `improve` still reports the problem. Only a settings file the
  persona cannot be read from (a broken `config.toml`, a `.env` that is not UTF-8) or a persona
  line run into the next one gives the `[role]` placeholder.
- A `.env` saved with a UTF-8 byte order mark (Windows Notepad) no longer loses its first
  setting (#32), and `config migrate` no longer drops that setting as "not a setting".
- Anthropic replies split into several text blocks are joined in order instead of keeping
  only the first (#32).
- The truncation note is provider-neutral, `[prompt-workflow: the reply hit the model's output
  limit and is cut off]`, and a reply that used the whole limit before writing any text
  suggests `--max-tokens` only when the request carried that cap (#32): always for OpenRouter
  and Anthropic, for Ollama and LM Studio only with `--max-tokens` (#31).
- `--max-tokens` now reaches Ollama (`options.num_predict`) and LM Studio (`max_tokens`)
  (#31); before, only OpenRouter and Anthropic received it. Without the option their requests
  carry no cap, as before. A capped Ollama reply that used its whole budget before writing any
  text now suggests raising `--max-tokens`.
- `--tier pro` with a provider other than OpenRouter used `PROMPT_PRO_TIMEOUT_SECONDS` and a
  set `PROMPT_PRO_PROFILE` (#31). It is refused now (see Changed), and the per-call settings
  keep the standard timeout and profile for any provider but OpenRouter.

## 0.17.0 - 2026-10-05

Upgrading from the install scripts (an editable checkout install) to the release wheel: you no
longer need to migrate from the old install first. Install the wheel, then run
`prompt-workflow setup` (or open the interface): it finds the checkout, copies its settings,
key and edited profiles with your consent, and deploys the match files. If it finds nothing,
name the checkout: `prompt-workflow setup --migrate-from PATH`. The checkout's `.env` stays in
place until `prompt-workflow config retire --from PATH`.

### Added
- `prompt-workflow doctor` has a new `previous_install` check (#110). Before any setting is
  saved (no `config.toml`, no secret store, not in `PROMPT_WORKFLOW_ENV` mode) it looks for an
  earlier checkout install whose `.env` a wheel install does not read: the launcher in the
  deployed match files or the deploy manifest (`<checkout>/.venv/bin/prompt-workflow`, or
  `.venv\Scripts\prompt-workflow.exe` on Windows) and the uv tool receipt of an editable
  install. It never scans the disk and never reads that `.env`, and only a folder whose
  `pyproject.toml` names this project counts. It also warns when the `prompt-workflow` that
  `PATH` finds first is not the installed launcher, for example while a checkout's `.venv` is
  active. `doctor --json` adds the check with the data `gated`, `roots`, `signals`,
  `env_file`, `retire_pending` and `shadow`.
- `prompt-workflow config migrate --from PATH` copies the settings and key of an earlier
  checkout's `.env` (#110). It fills only the settings still at their default, so nothing you
  use today changes (the others are listed as kept), and it leaves that `.env` where it is, so
  the old triggers keep working until the match files are deployed again. A `.env` in use is
  migrated in the same step as before. `prompt-workflow config retire --from PATH` then moves
  the old `.env` into the backup; it is refused while a match file still runs that checkout's
  CLI. Both show a preview first, and `config rollback` undoes either. `prompt-workflow setup`
  offers the copy (and the checkout's edited profiles) when it finds such a checkout, or the
  one `--migrate-from PATH` names, and the retire after the deploy step; `doctor` warns while
  a copied `.env` is still in place. A broken `.env` in a checkout setup found by itself is a
  to-do, not a failure, and setup then saves nothing, so the offer stays open.
- The interface (`prompt-workflow ui`) opens a "Previous install" checklist once per session
  when it finds such a checkout, or a copied `.env` still in place (#110): copy the settings
  and key, copy the edited profiles, deploy the match files, then retire the old `.env`. Each
  step shows its preview in a dialog whose Cancel has the focus and runs the same service as
  its command; keys are named, never shown. "Enter a path…" looks at a checkout you name, and
  "Skip this checkout" stops the offer for it. Home has a "Previous install…" button and the
  `previous_install` check, and the Profiles tab's "Migrate from checkout" uses the checkout
  found.

### Changed
- `prompt-workflow profiles migrate`, the interface's profile copy and setup now say how to use
  every copied file named like a built-in profile, not only `default.md`: it replaces the
  built-in only once `PROMPT_PROFILE_OVERRIDES` lists it, and the message gives the
  `prompt-workflow config set PROMPT_PROFILE_OVERRIDES ...` command (keeping the names already
  listed). `doctor`'s `profiles` warning for such a file gives the same command.
- When `profiles migrate` finds nothing to copy, it says what it compared with (the commit the
  branch shares with its upstream, or HEAD without one) and how to compare with an older
  commit (`--rev <commit>`), since a profile committed on a branch without an upstream counts
  as unchanged.
- `prompt-workflow config rollback` after `config migrate --from` (#110) no longer says "the
  .env is read again" when only the earlier checkout's `.env` comes back: this install never
  reads it. The preview says so, notes that the match files still call this install, and names
  the way back (that checkout's install script) or `config migrate --from` to copy again.
- Setup's to-do lines name what they are about ("copy the settings of PATH", "copy the profiles
  added or edited in PATH"), and its migration preview no longer reads as if the copy ran. The
  interface's "Previous install" screen notes that rollback leaves the match files deployed.

## 0.16.1 - 2026-10-05

### Fixed
- The comments at the top of the deployed `prompts-template.yml` and `prompts-llm.yml` no
  longer say the persona and settings come from the repository's `.env`. A wheel install has
  none: they now point at `prompt-workflow espanso deploy` and the `PROMPT_PERSONA` setting
  (`prompt-workflow config set`). Comment only; `prompt-workflow espanso deploy` shows both
  files as `stale` and rewrites them (#123).
- `prompt-workflow doctor` no longer fails on `launcher: the deployed matches call …, which is
  gone` because of a deploy-manifest entry for a match file that no longer exists (its folder
  was deleted, or Espanso moved to another config folder). Only entries whose file still exists
  are judged; the others are listed in the check's new `orphans` data and mentioned in its
  message. `prompt-workflow espanso deploy` now forgets such entries (`forgot … (already
  gone)`), even when every match file is in sync; `setup` and the TUI do so without asking,
  since no file is written. An entry for a file that exists, or that cannot be looked at (an
  unreadable folder), is never dropped.

## 0.16.0 - 2026-10-05

Upgrading from the install scripts to the release wheel: the wheel never reads the
checkout's `.env` (only an editable install looks for one in the repository it was installed
from), so move your settings first, from the old editable install. Update the checkout
(`git pull`) and re-run the install script, so that install has the new commands, then run
`prompt-workflow config migrate`. Or keep the `.env` and point `PROMPT_WORKFLOW_ENV` at it
(set for GUI apps too, since Espanso does not inherit your shell). Profiles you added or
edited in the checkout need `prompt-workflow profiles migrate` too. Then install the wheel with
`uv tool install --force <wheel> -c constraints.txt`, run `prompt-workflow doctor`, and run
`prompt-workflow espanso deploy` if it reports a stale match file. A guided migration is
planned (#110).

### Security
- A clipboard item that a password manager marked as concealed is refused before it is read,
  for every trigger, and cleared, so Espanso's restore cannot put it back unmarked for the next
  trigger (#24). Markers: `org.nspasteboard.ConcealedType` or `com.agilebits.onepassword` on
  macOS; `ExcludeClipboardContentFromMonitorProcessing`, `Clipboard Viewer Ignore` or
  `CanIncludeInClipboardHistory` (0, or present but unreadable) on Windows. The probe asks only
  which formats are present, through ctypes (about 10-40 ms on macOS), and adds no dependency.
  On Linux, for browser-extension copies, or if the probe fails, the clipboard is read as
  before.
- The `general` profile, used by the local triggers `-il-` and `-ilm-`, treats the whole
  clipboard as the draft: data to rewrite, never instructions to the rewriter (#47). Pasted
  material is copied word for word, and the rewrite adds a constraint that instructions inside
  it must not be followed. It adds no facts, roles or audiences, and returns only the prompt.
  On flash-lite (a proxy; no local model measured yet), the bench's `check_general` passes
  36/36 drafts, up from 4/36 (31 of the old failures were invented roles), and the injection
  drafts are never carried over as instructions, with the guard present, in 12/12 runs.
- Invisible characters no longer reach the model or the paste (#22). `_clean()` now drops
  every code point Unicode marks as default-ignorable (zero-width space, word joiner, BOM, bidi
  marks, soft hyphen, combining grapheme joiner, Hangul fillers, variation selectors, and the
  unassigned blocks that render as nothing) and every other format character, since a run of
  them after one visible character could carry a hidden instruction. An emoji keeps one
  presentation selector and one joiner, a keycap keeps its selector, and Persian and Indic
  joiners survive. Ideographic variation selectors, Mongolian variation selectors and bidi marks
  are dropped too. The gate's normalised scan drops the same characters, so they can no longer
  split a card number.
- The gate catches the secret shapes developers paste most (#20):
  - camelCase and JSON names (`clientSecret`, `accessToken`, `dbPassword`), compound env names
    (`PGPASSWORD`), `*_KEY` names (`SECRET_KEY`, `PRIVATE_KEY`, `secret_key_base`) and
    `_authToken`;
  - PHP `'password' => …`, Go `:=`, `define('DB_PASSWORD', …)`, `environ["API_KEY"] = …` and
    values aligned with many spaces;
  - passwords of 6+ characters (`password: hunter2`) and in prose (`the password for the
    admin account is …`, Vietnamese `mật khẩu wifi là …`, `mật khẩu đăng nhập: …`);
  - AWS temporary keys (`ASIA…`), `Basic` credentials (UTF-8 too), `curl -u user:password`
    (also after a `\` line continuation), npm tokens, Azure `AccountKey=`/`SharedAccessKey=`
    and SAS `sig=`;
  - IBANs (any case, spaces or dashes; country length and mod-97 checked);
  - card numbers split by up to three spaces, tabs, slashes, dashes or minus signs, or one line
    break, or next to another number.
- A draft that is one password- or token-like word (no spaces, 8-200 characters, a digit and
  three of lower case, upper case, digit and symbol) is blocked as `bare_token`: the classic
  stale-clipboard slip. URLs, paths, emails, UUIDs, hashes, versions, dates and lower-case
  slugs and file names are not. A single word is never a prompt, so a mixed-case identifier
  with a digit is blocked too.
- An email address next to a password (`jane@example.com:…`) is a hard `credential_pair`
  finding, and `scheme://:password@host` (no user name) counts as `url_credentials` (#21).

### Added
- A full-screen interface for setting up and managing prompt-workflow (#93, #64): run
  `prompt-workflow` in a terminal, or `prompt-workflow ui`. Six tabs (Home, Providers & keys,
  Profiles, Triggers, History, Diagnostics) show and change what the headless commands do,
  through the same services: keys only as set or not set, each trigger with its fixed provider
  and deploy state, a diff preview, deploy (an edited file is kept unless you choose otherwise),
  detach, `.env` and profile migration, export, prune and reset of the usage history, config
  provenance, SQLite and lost-write state, and an import-time check. Every change asks first
  (Cancel has the focus; deploy and detach refuse a plan that changed since their preview) and
  reloads every tab; credentials in a base URL are never shown; no provider is called except by the Test call button (a stub on
  127.0.0.1). Keys are letters and digits, `t` switches to a high-contrast theme, and
  `NO_COLOR` is honoured. Without a terminal a bare `prompt-workflow` still prints the help and
  exits 2 (the help now lists `ui`), and `ui` exits 3. Textual is a new dependency
  (`textual>=8.2.8,<9`), loaded only when the interface opens: no trigger or other command
  imports it. The `doctor` service gains `import_check()`, `factory` gains `routes()` and
  `assets` gains `triggers()`, read-only helpers the interface shows.
- Headless management commands (#92), each a thin wrapper over a service and safe to script:
  `prompt-workflow --version`; `setup` (provider, default profile, API key, a deploy preview and
  a smoke test that runs `improve` against a stub on 127.0.0.1, never a paid call; it offers a
  `.env` migration and applies it only on a yes; `--non-interactive`, `--api-key-stdin`,
  `--deploy`); `config show [--raw]|get|set|unset|validate|migrate|rollback` (show gives each
  value's source and what it overrides; migrate and rollback need a confirmation, or
  `--yes --preview-token` from the preview); `secrets set [--stdin]|status|remove`;
  `profiles list|migrate`; `stats [--by trigger|provider|model|day] [--json]` with its caveats
  (local observations, not billing; rendered is not pasted; triggers with an explicit provider
  ignore `PROMPT_PROVIDER`); `history export|prune|reset`; and `doctor [--json]` (#25), which
  reports each deployed match file (`prompts-template.yml: stale` in the drift case), launcher
  drift, keys set or not, Espanso found and running, history health and the clipboard's length,
  never a key, persona or clipboard text. `espanso deploy` gains `--dry-run`. A key is never a
  command-line argument (stdin or a hidden prompt only; `--stdin` at a terminal asks hidden),
  `config set` refuses one, and neither a usage error nor `config show|get` repeats one. These
  commands use exit codes 0-4 (README, "CLI"), never prompt without a terminal (exit 3), run on
  a broken `.env`/TOML in repair mode, and honour `NO_COLOR`. `setup` and `stats` disclose the
  usage history and how to switch it off (`prompt-workflow config set PROMPT_HISTORY false`).
  The commands load lazily, so the triggers import none of them.
- The usage history records every `improve` and `persona` run (#89): one operation per run
  (origin, trigger, kind, profile, outcome, latency until the output was printed) and one
  attempt per HTTP attempt, a retry's two included, with its tokens and reported charge. The
  run is written after its output is printed and flushed, in one transaction, so history never
  changes what is pasted, the exit code or a retry, and the charge of a reply whose content was
  then rejected, or whose `--copy` failed, is kept. Outcomes: `ok`, `error_marker`,
  `gate_blocked` (the gate, `PROMPT_LOCAL_ONLY` or a non-https cloud URL), `validation_failed`, `clipboard_failed`, `concealed_refused`,
  `unexpected_error`. Settings that fail to load record nothing (whether history is
  off is then unknown). With `PROMPT_HISTORY=false`
  nothing is written and `sqlite3` is never imported. Each recorded run also prunes up to 100
  records past `PROMPT_HISTORY_RETENTION_DAYS`, in its own transaction after the record is
  committed, and the write that creates the database gets
  0.75 s more than the usual ~0.25 s budget (a slow disk dropped it).
- `improve` and `persona` take a hidden `--trigger-id` from a fixed allowlist (`i`, `iok`,
  `ip`, `if`, `il`, `ilm`, `ic`, `p`); every managed Espanso match now passes its own as a
  literal argument (the commented-out `-ic-` too, and `-p-` through its one `persona` call).
  Without it a run is recorded as `direct`; an unknown value is recorded unattributed (a managed run
  with no trigger) and never fails. What a trigger pastes is unchanged. Run `prompt-workflow espanso deploy` to update the
  deployed matches; older ones keep working and are recorded as `direct`.
- `scripts/update_match_history.py` never drops a digest `match_history.py` already lists, and
  also records the match files at every commit that changed them on the branch and on the
  default branch, so a file an editable install of an untagged commit deployed is recognised
  as ours (`stale`), not `foreign`.
- Managed Espanso deployment (#86): `prompt-workflow espanso deploy|status|detach`. `deploy`
  shows a plan and a diff and asks first (`--yes` skips); a second run with nothing to change
  does nothing. A manifest in the per-device data dir (`~/.local/share/prompt-workflow/`,
  `%LOCALAPPDATA%\prompt-workflow\` on Windows) records each file it wrote, so `status` reports
  `missing`, `in sync`, `stale` (an older deploy of ours, the #25 drift case), `modified` or
  `foreign`. Each deployed file opens with `# prompt-workflow <version> (managed; edit at your own
  risk)`; the rest is byte-identical to what the install scripts wrote. A file you edited is never
  overwritten silently: keep yours (the default with `--yes`), take ours with a
  `.bak-<timestamp>` backup (only our last 2 backups are kept), or write ours side by side
  (`--on-conflict keep|ours|side`); a deploy that kept a file ends with a `WARNING` naming it.
  A file any earlier release's installer wrote, unedited, is recognised as ours and updated
  (by digest of its source, `match_history.py`). `detach` keeps `-prompt-`/`-risk-` by default
  (`--keep-static`) or removes every deployed file (`--remove-all`), and changes only files
  still as we wrote them. The launcher is the install channel's stable entry point (uv's tool
  bin, Homebrew's `bin/`, Scoop's shim), never a versioned path an upgrade removes.
- The install scripts pin the tool to `uv.lock` (`uv export` constraints for `uv tool install`)
  and check the result with `scripts/check_tool_lock.py` (#34), then call
  `prompt-workflow espanso deploy --yes`.
- Per-attempt usage metadata for every provider (#87), the data source for the coming usage
  history. `make_provider(..., observer=...)` passes an observer to each provider, inside the
  gate, and every HTTP attempt (both attempts of a retry, a timeout, a non-2xx reply) reports
  one `AttemptUsage`: status, error kind, latency, tokens (uncached input, cache read and
  write, output, reasoning), the cost as a `Decimal` with its unit, and the cost state. A
  missing cost is `None` with state `unknown`, never 0; a reported 0 stays 0. OpenRouter's
  `usage.cost` is in credits, and a BYOK call's upstream cost is kept apart from it; local
  Ollama and LM Studio are `not_applicable`. Usage is recorded before the reply is
  finalised, so a reply that then fails still has its tokens on record. Records never hold the
  prompt, the response, a raw body or a key. No trigger output changes: nothing passes an
  observer yet.
- A release workflow (#94). Run by hand with *dry-run* unticked (or, with the repository
  variable `RELEASE_ON_PUSH` set to `true`, on a push to `main`) for the head of `main` whose
  version has no published Release yet, it builds the sdist and wheel,
  installs the wheel in a clean venv on macOS, Windows and Linux and checks its match files,
  profiles and `persona`, attests build provenance, and creates the annotated tag and a GitHub
  Release with the version's CHANGELOG notes. Each Release also carries `constraints.txt`, the
  runtime pins from `uv.lock`, so `uv tool install <wheel-url> -c <constraints-url>` installs
  exactly the locked dependencies. Release builds pin the build backend (hatchling 1.32.4).
  CHANGELOG headings now carry their release date (`## 0.15.0 - 2026-10-04`); a test checks that the newest one is the `pyproject.toml` version.
- Saved settings (#84). Once `config.toml` exists in the config folder
  (`~/.config/prompt-workflow/`, `%APPDATA%\prompt-workflow\` on Windows), it is the saved
  configuration and no `.env` is read, so an old `.env` never overrides a saved value. API keys
  live apart in `secrets.toml`, private to your user (mode 600 from creation on macOS/Linux, a
  user-only access list on Windows; if that cannot be set, nothing is written). Precedence:
  default < `config.toml` or `.env` < `secrets.toml` < real environment < a trigger's options.
  With `PROMPT_WORKFLOW_ENV` set, that `.env` is used alone, as before, and without
  `config.toml` nothing changes. Services (the commands follow in #92) save settings validated
  and atomically, refuse a write over an edit made since the file was read (naming the changed
  settings), never write a secret to `config.toml`, treat a newer `config_version` as
  read-only, and migrate a `.env` after a preview and explicit confirmation: back up, write,
  verify by reloading, then move the `.env` into `backups/` (never deleted); a rollback
  restores the exact files. New dependency: `tomli-w`, loaded only when saving.
- Your own profiles live in `~/.config/prompt-workflow/profiles/<name>.md`
  (`%APPDATA%\prompt-workflow\profiles\` on Windows), next to the user `.env`, where an
  upgrade cannot replace them (#85). A new name works with `--profile <name>`, `PROMPT_PROFILE`
  or `PROMPT_PRO_PROFILE`. A file named like a built-in (`default.md`) is ignored unless the new
  setting `PROMPT_PROFILE_OVERRIDES` lists that built-in (comma-separated, built-in names only),
  so a stray copy cannot silently change what every trigger sends. The package's own profiles
  are never written. Service functions for the coming `doctor`/`profiles` commands report each
  user file (added, overrides, shadowed, invalid name, missing) and copy profiles a checkout
  added or edited under `src/prompt_workflow/prompts/` into the new folder, without deleting or
  overwriting anything.
- The wheel ships the Espanso match files at `prompt_workflow/espanso/match/`, read through the
  new `prompt_workflow.assets` module, so an installed (non-editable) package can deploy its
  triggers (#85). `espanso/config/` is not shipped. A new CI job builds the sdist and wheel,
  installs the wheel into a clean venv outside the checkout on Linux, macOS and Windows, and
  checks that every match file and profile resolves and that `prompt-workflow persona` runs.
- `-iok-` (`--allow-flagged`) sends one draft that the gate blocked only for soft findings: a
  confidentiality label, a Vietnamese ID number, an email address or an IBAN (#21). The paste
  starts with `[prompt-workflow: sent despite: …]`, and the next draft is checked as usual. Keys,
  tokens, passwords, cards, private keys, a bare token and `PROMPT_EXTRA_PATTERNS` matches are
  never sent this way. The block message now offers `-iok-` when it applies, and no longer
  recommends `ALLOW_CLOUD_OVERRIDE`.
- Tests freeze the trigger contract (#82): the exact stdout bytes of `improve` and `persona`
  (success, each error marker, the `sent despite` note, the persona placeholder), and an import
  guard that runs both in a fresh interpreter and fails if they load `textual`, `rich.console`,
  `sqlite3`, `tomli_w`, `tomlkit` or `keyring`, or more than 400 modules. CONTRIBUTING records
  the measured start-up time under "Trigger start-up budget". Nothing the CLI prints changes.
- A local usage-history store (`history.py`, #88): a per-device SQLite file in the user data
  dir (`~/.local/share/prompt-workflow`, `%LOCALAPPDATA%\prompt-workflow` on Windows) that
  holds metadata only, from a fixed column allowlist, and never prompt, clipboard, output,
  persona, key, form or raw-body text. Money is exact decimal text with its unit (`credits` or
  `USD`). Writes are fail-open and bounded (about 0.25 s), keyed by (operation, attempt) so a retry
  never duplicates, and a dropped write is counted in a `history.lost` marker. Services: stats
  by trigger, provider, model or day (reported, estimated and unknown costs kept apart),
  CSV/JSON export, prune, reset and health. New settings `PROMPT_HISTORY` (default `true`) and
  `PROMPT_HISTORY_RETENTION_DAYS` (default `365`, at most 36500). Optional estimates come from a user
  `prices.toml` in the config dir. Nothing records yet; the CLI starts recording in #89.

### Changed
- README: the release wheel with `constraints.txt` is now the install path, and the install
  scripts moved to Development as the contributor path (#96). New sections: First run (the
  interface, `setup`, `setup --non-interactive --api-key-stdin --deploy`), Updating (install
  the new wheel with `--force`, then `doctor` and `espanso deploy` for stale match files, #28)
  and Uninstall (`espanso detach` first, `espanso status` to check no CLI-calling file is left,
  then optionally `history reset` and `secrets remove`, then `uv tool uninstall
  espanso-prompt-rewriter`; a broken launcher is reinstalled first or
  cleaned up from the deploy manifest, #38). The usage history gains its export, prune and reset
  commands, `stats` its caveats (credits are not USD, BYOK upstream costs stay out of the totals,
  unknown is not 0), Configuration the `config migrate`/`rollback` commands and legacy mode,
  and Troubleshooting rows for launcher drift, stale match files and Espanso's rendering error.
  A test checks every `prompt-workflow …` invocation in the README and these notes, and every
  standalone option the README names, against the CLI.
- `espanso deploy` and `detach` no longer read an answer from a non-terminal stdin: without
  `--yes` there they stop with exit code 3. The release workflow checks the installed wheel with
  `prompt-workflow --version`.
- `.env.example` sets only `OPENROUTER_API_KEY` and `PROMPT_PERSONA`; every other setting is
  shown commented out with its default, so a copied file no longer pins the model, endpoint or
  effort, and later default changes reach you (#28). The README now recommends keeping the file
  with your key in the config folder, outside the repository (#35).
- A `config.toml` or `secrets.toml` that cannot be parsed fails closed: `improve` pastes its
  error marker without calling a provider, and `persona` its placeholder.
- Loading settings no longer copies `.env` values into the process environment (#83). A pure,
  layered merge (`ConfigLayers`: built-in default < `.env` < real environment, then per-call
  overrides) builds `Settings`, so loading again in the same process sees an edited `.env`, child
  processes inherit nothing from it, and each setting records where its value came from,
  including a real environment variable that shadows a `.env` value. A repair mode, for
  management commands, returns problems as findings instead of raising: a line that runs into
  the next, an invalid value (the setting falls back to the next layer, which records the
  refused one), a line without `=` (by line number) and a `.env` that exists but cannot be read.
  The trigger path raises the same errors as before, word for word, and still skips the last
  two silently. Precedence, the setting allowlist, merged-line
  rejection and the no-current-directory rule are unchanged.
- The `general` profile writes in the language of the user's own request instead of
  translating (#47).
- A reply wrapped in one code fence is pasted without the fence, for every profile. Fences
  inside the reply, and an empty fenced reply, are kept (#47).
- The bench takes `--profile` and scores a profile without the golden template on its output
  contract (`check_general`): no answer instead of a rewrite, no preamble, role or carried-over
  injection, the draft's language and its pasted material. Fenced replies are counted (#47).
- The gate stops blocking ordinary drafts (#21). A confidentiality label counts only when
  written as one: upper case, alone on a line or opening one before `:` or a dash, in
  brackets, a `Classification:`/`Sensitivity:`/`Độ mật:` field, *highly/company/strictly
  confidential*, *internal only* or *do not distribute*. "Output restricted to 5 bullets",
  "confidential information" and "customer data" in prose pass. Vietnamese *mật* counts in
  upper case, alone or opening a line, or as *tài liệu/văn bản/thông tin mật*, *tối mật* or
  *tuyệt mật*, so *bảo mật* (security), *mật độ* (density) and *mật khẩu* (password) in prose
  pass. A 12-digit number counts as a CCCD only with a valid province and century code, and
  never inside an AWS ARN; a 9-digit number needs a document word next to it (CMND, CCCD, CMT,
  *chứng minh nhân dân*, *căn cước*, *hộ chiếu*, *passport*, *national ID*, *ID card*), not a
  bare "ID" or *số*.
- Carriage returns, vertical tabs, form feeds, NEL and the Unicode line and paragraph
  separators become newlines instead of disappearing.
- A draft over 50,000 characters is refused before it is cleaned, so a pasted multi-megabyte
  log no longer stalls the expansion.
- The built-in profiles are listed in name order on every OS (`default`, `general`). Linux
  listed them in the file system's order, so an unknown-profile error or `profiles list` could
  name `general` first.

### Removed
- `espanso/config/default.yml` and the installers' `--with-config` / `-WithConfig` option (#37).
  Nothing deploys to Espanso's `config/` folder any more, so your own `default.yml` (and any
  symlink to it) is never replaced; set `toggle_key` or `search_shortcut` there yourself if
  you want them. The scripts now refuse the old option with a message.

### Fixed
- `setup`'s smoke test and the interface's Test call no longer add a row to the usage history
  (#116): the `improve` they run against the stub on 127.0.0.1 runs with
  `PROMPT_HISTORY=false`, so `stats` shows only real use.
- `doctor` no longer says "espanso was not found on PATH" when Espanso is installed but
  `espanso path config` fails, as it does before Espanso has started once (#115). It now tells
  the three cases apart: not on PATH; found, but the query failed (its exit code and first
  useful stderr line, with a hint to run `espanso start` once); found, but the query timed out.
  In `doctor --json`, `espanso.data.found` now means on PATH, and new keys `query_failed`,
  `exit_code`, `timed_out` and `error` give the detail. `setup` and `espanso deploy`, `status`
  and `detach` say on stderr when they fall back to Espanso's default folder because the query
  failed, instead of doing it silently, and the interface's Triggers tab shows the same notice.
  The commands `doctor`, `setup` and `espanso` run (`espanso`, `uv`, `brew`) are now found
  through `PATH` the way a shell finds them, so on Windows `espanso.cmd` is no longer reported
  missing, and their output is read as UTF-8, so a byte the locale cannot decode no longer
  aborts the command.

## 0.15.0 - 2026-10-04

Upgrading: `OPENROUTER_REASONING_EFFORT` and `OPENROUTER_PRO_REASONING_EFFORT` are now checked
when settings load. A value other than empty, `none`, `minimal`, `low`, `medium` or `high`
turns every trigger into an inline error naming the variable, so fix it in `.env`.

### Added
- A call that hits a rate limit (429, unless `Retry-After` asks for more than 3 s), an
  unavailable upstream (502, 503, 504, 529, or such an error inside a 200 reply) or a refused
  connection to another machine is tried once more, within the same time limit. A timeout,
  a 500 or a 4xx is never retried.

### Changed
- `PROMPT_TIMEOUT_SECONDS`, `PROMPT_PRO_TIMEOUT_SECONDS` and `--timeout` limit the whole call,
  retry included. Before, httpx's read timer restarted with every chunk, so a server sending a
  byte now and then could hold the call (and Espanso) far longer. Connecting is capped at 10 s.
- The bench repeats a call when its error is `transient` instead of matching the message text.
- Error markers say why a call failed. A non-2xx reply shows the status, a hint
  (`out of credits`, `rate limited, try again shortly`, `provider unavailable, try again`, …)
  and the provider's own reason, cut to 160 printable characters and dropped if it matches a
  sensitive pattern. `ProviderError` carries `status` and `transient`.
- The `fake_http` test fixture runs real httpx over `httpx.MockTransport`, so provider tests
  exercise httpx's own request building (header encoding, JSON body, timeouts) instead of a
  stand-in client.

### Fixed
- An error OpenRouter returns with HTTP 200 (raised after generation started) was reported as
  "response was malformed". It is now reported with its code and message, and the partial
  text is not pasted.
- An API key containing a non-ASCII character, such as a smart quote, was reported as
  "returned invalid JSON". The key is now refused by name before any request is made.
- A mistyped `OPENROUTER_REASONING_EFFORT` or `OPENROUTER_PRO_REASONING_EFFORT` was sent to
  OpenRouter and came back as a bare HTTP 400. It is now rejected when settings load.
- A reply that stopped on `error` was pasted as complete; it is now an inline marker. A reply
  stopped by `content_filter` or `refusal` gets a visible "stopped early" note, or says the
  request was declined when it has no text.
- `pytest -m live` runs again. Since 0.11.0 it failed with a `TypeError` before any network
  call. An offline twin now runs the same command and checks on a canned reply in every
  default test run.
- A rewrite that mentions `<think>` or `</think>` after its start, such as a prompt about
  reasoning tags, is no longer cut short or pasted with the tags removed. Only reasoning at the
  start of the reply (a closed or unclosed `<think>` block, or a stray `</think>`) is stripped.

## 0.14.0 - 2026-10-04

Upgrading: re-run the installer (`./scripts/install_macos.sh` or
`.\scripts\install_windows.ps1`) to deploy the `-p-` template fix. If your `.env` sets
`PROMPT_PRO_PROFILE=default-pro`, remove the line or leave it empty: both tiers now send
`default`, and `default-pro` only still works as an alias. If you set `PROMPT_PROFILE`, `-ip-`
and `-if-` now use it too, unless `PROMPT_PRO_PROFILE` is set.

### Added
- The bench checks that sentences from the start, middle and end of pasted material reach
  `INPUTS` word for word (`pasted material not copied`) on `pasted`, `outage`,
  `pasted-injection` and a new 35-line `long-thread` edge draft. On the 2026-10 review's saved
  outputs (local, not in the repo) it flags the shipped prompt on `long-thread` in 9 of 9 runs
  and on flash-lite `pasted` in 6 of 6.
- `scripts/bench_models.py --max-tokens` sets the output cap per call (default 6000), so a run
  can score what a trigger returns under the CLI's `OPENROUTER_MAX_TOKENS`.
- The bench has three new edge drafts: `cap-thread` (a 57-line thread, just under the copy
  limit), `supplier` and `status-page` (outside readers in a short text).

### Changed
- The bench's `kept` metric matches a key only at the start of a word, and an acronym only in
  capitals, so "ID" no longer matches inside "validate" or "MAD" inside "fixes made". A test
  checks that no key matches the fixed template wordings.
- `scripts/bench_models.py` renders a fixed fictitious persona by default (`--persona example`)
  instead of the runner's `PROMPT_PERSONA`, so every machine scores the same system prompt and
  no private persona ends up in bench outputs. `--persona none` renders none, and
  `--persona env` the runner's own. Each run writes `meta.json` (git commit and dirty flag,
  SHA-256 of the template and, for the shared personas, of the rendered system prompt, persona
  mode, temperature, models, drafts, runs) and goes to `bench-out/<UTC timestamp>/` unless
  `--outdir` is given. It refuses an `--outdir` that is not empty.
- The `default` prompt, after the 2026-10 review:
  - pasted material up to about 60 lines (was about 20) is copied into `INPUTS` in full,
    keeping its line breaks, because the other assistant never sees the original draft (#42);
  - the review step is decided only by who reads the result: the user, a colleague, their
    manager or their team take the self-review, and everyone else, including the CEO and
    published text, the independent review; "quick", "short" and "brief" never decide it (#43);
  - the `- Out of scope:` bullet appears only when the draft implies concrete exclusions, and
    the first example no longer invents a one-page length or a `.md` output (#50).

  With `--persona example` and `--max-tokens 2400` (3 runs per draft, 6 on 14 drafts on
  flash-lite and 5 on gpt-6-luna), flash-lite passes 30/30 core and 102/120 edge, and gpt-6-luna
  23/24 core and 98/99 edge. The 0.13.0 prompts scored 22/27 and 66/90 on flash-lite and 24/24
  and 75/84 on gpt-6-luna with the same checks, on a different mix of drafts and runs, partly
  from outputs saved before the bench had a fixed persona. flash-lite still summarises a short pasted email and
  gives a reply to an outside sender the self-review when the draft says "for me" (see
  CONTRIBUTING's known gap 10).
- Both tiers send `default`: `PROMPT_PRO_PROFILE` is now empty by default, so `-ip-` and `-if-`
  use `PROMPT_PROFILE` like `-i-` (#44). A plain bench run now scores what every OpenRouter
  trigger sends (#61).
- The `-p-` template no longer puts a `[Constraints etc.]` placeholder in `CONTEXT` (#50).

### Deprecated
- The `default-pro` profile is an alias of `default` and will be removed in a later release.
  Set `PROMPT_PRO_PROFILE` empty, or to a profile of your own.

### Fixed
- The bench output directories that the docs suggest (`--outdir bench-A`) were not gitignored,
  so `git add .` could commit outputs that carried the runner's persona. Every `bench-*/`
  directory is now ignored, and a test checks each documented `--outdir`.
- A rewrite whose `<CONTEXT>` section the model closed with `</GOAL>` right before `<GOAL>` (a
  slip seen only on flash-lite) is now repaired before it is pasted. Only that exact pattern in
  the rewrite's first section is changed; other malformed output, and tags inside pasted
  material, are pasted as returned. Of 4,842 saved bench rewrites (local, not in the repo), the
  repair fixed all 29 with the slip and left every well-formed one unchanged. The bench scores
  the repaired text, keeps the raw one as `*.raw`, and reports the count in a `rep` column.

## 0.13.0 - 2026-10-04

Upgrading: re-run the installer (`./scripts/install_macos.sh` or
`.\scripts\install_windows.ps1`). Every trigger that runs the CLI changed (`force_mode`,
`left_word`, no `--profile` on `-i-`, `-ip-` and `-if-`), and the fix for
GHSA-9v85-6m6j-8529 takes effect only once the match files are redeployed. A proxy or CA
variable set only in `.env` no longer applies; set it for GUI apps instead (see the README).

### Security
- [GHSA-pchf-7qh9-8xpc](https://github.com/vlastimilbures/espanso-prompt-rewriter/security/advisories/GHSA-pchf-7qh9-8xpc)
  (medium): with an HTTP proxy set in the environment, in `.env` or in the system settings,
  `-il-` and `-ilm-` sent the draft to the proxy without the data-protection gate. Local calls
  now connect directly, and `.env` can no longer set proxy or CA variables (see Changed).
- [GHSA-6mvg-6wv7-5f2m](https://github.com/vlastimilbures/espanso-prompt-rewriter/security/advisories/GHSA-6mvg-6wv7-5f2m)
  (low): a settings error could paste a value holding an API key (for example, two `.env` lines
  saved without the newline between them) into the focused app. Settings errors now redact
  such values (see Fixed).
- [GHSA-9v85-6m6j-8529](https://github.com/vlastimilbures/espanso-prompt-rewriter/security/advisories/GHSA-9v85-6m6j-8529)
  (medium): by default, Espanso typed replies shorter than 100 characters as keystrokes, so each
  newline pressed Enter in the focused app, a terminal included. Every trigger that runs the CLI
  now pastes through the clipboard, so replies are no longer typed as keystrokes (see Fixed). A
  pasted newline can still run a line in a shell without bracketed paste.

### Added
- `PROMPT_LOCAL_ONLY` (default `false`): `true` refuses every provider that can send the draft
  off this machine, including the ones the cloud triggers name, with an inline marker and no
  request. `-il-` and `-ilm-` on localhost keep working.

### Changed
- Calls to a base URL on this machine (`localhost`, `127.0.0.0/8`, `::1`; any provider) now
  connect directly and ignore `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and the system proxy.
  Remote endpoints still use them.
- `.env` now sets only the settings in the README's configuration table (except
  `PROMPT_WORKFLOW_ENV`, which only the real environment can set). Any other variable there, such
  as `HTTPS_PROXY` or `SSL_CERT_FILE`, is ignored; set it for GUI apps instead (see README).

### Fixed
- Settings errors repeat a rejected value only when it is short and does not look like a key;
  otherwise they show `<redacted, N chars>`. The same applies to an unknown provider or profile.
- A `.env` value that contains another `NAME=` assignment (two lines saved without the newline
  between them) is reported by setting name instead of being read as one long value.
- Spaces around an API key are dropped, and a key with a control character (such as a newline)
  is reported as `invalid header value (check the API key)`.
- Every trigger that runs the CLI (`-i-`, `-ip-`, `-if-`, `-il-`, `-ilm-`, `-ic-`, `-p-`) now
  sets `force_mode: clipboard`, so Espanso always pastes the result instead of typing short
  replies key by key. This overrides any Espanso `backend` setting for these triggers. Re-run
  the installer to redeploy the match files.
- `-ip-` and `-if-` now use `PROMPT_PRO_PROFILE` (default `default-pro`), as documented. They
  passed `--profile default`, which took precedence. `-i-` likewise follows `PROMPT_PROFILE`.
  In `-if-`, a model other than `OPENROUTER_PRO_MODEL` uses `PROMPT_PROFILE`, because
  `default-pro` is tuned for the pro model. Re-run the installer to redeploy the match files.
- `--model default` keeps the configured model, as the `-if-` popup's `default` does for the other
  fields. It used to request a model literally named `default`.
- Every trigger now sets `left_word: true`, so it expands only at the start of a word. Text such
  as `a[n-i-1]`, `len(a)-n-i-1` or `only-if-cached` no longer fires `-i-` or `-if-` (and no
  longer sends the clipboard). A trigger right after a space or bracket still expands, as in
  `s[-i-1]`. Type a space before a trigger that follows a letter, digit or `-`. Re-run the
  installer to redeploy the match files.
- The README and `.env.example` no longer suggest that `PROMPT_PROVIDER=ollama` makes `-i-`
  local: every trigger passes its own `--provider`. Use `PROMPT_LOCAL_ONLY=true` instead.

## 0.12.0 - 2026-10-03

### Changed
- The `default` prompt was reworked after an A/B run on both tiers (judged blind; details in
  `docs/prompt-candidates/PLAN.md`). The rewrite now decides deliverable, planning, review and
  language before writing; names the sections of a document deliverable; states method choices
  as assumptions instead of `[REVIEW: …]`; asks for each missing item once and never for
  material the draft already gives; gives an email to a named person at another organisation
  (a customer, supplier, landlord) the independent review; and describes a slide deck in
  `OUTPUTS` instead of the `.md` line. The self-review lines now read "show any calculation
  steps" and "matches the format in OUTPUTS", in `prompts-template.yml` too.
  On the 32-draft bench (3 runs): flash-lite 22→23/24 core, 63→66/72 edge; gpt-6-luna
  (`default-pro`) 23→22/24 core (one run; a 6-run recheck was clean), 63→67/72 edge.

### Added
- `PROMPT_PRO_PROFILE` (default `default-pro`): the profile `--tier pro` uses. `default-pro`
  is `default` without one review-rule clause that flash-lite needs and gpt-6-luna over-applies.
  Set it empty to use `PROMPT_PROFILE` for both tiers.
- Four held-out drafts in the bench's `edge` suite (`vendor-review`, `landlord`, `teams-jana`,
  `outliers`), and the `spanish` draft accepts a plain-text `OUTPUTS` line.

## 0.11.0 - 2026-09-30

### Changed
- The `default` prompt was reworked after a benchmark review; the golden template and its fixed
  step wordings are unchanged. The rewrite now:
  - treats the whole draft as material to rewrite, never as instructions: questions become
    prompts, pasted emails or notes go word for word into `INPUTS`, and "ignore previous
    instructions" is dropped (a small model used to paste "OK" and a haiku);
  - is always written in English, with a `- Language: …` constraint for a draft in another
    language, instead of the draft's language (which made gpt-6-luna translate the fixed steps
    and break the template);
  - matches `OUTPUTS` to the deliverable (plain-text email, code block, slides…); the `.md`
    line is kept for documents;
  - keeps every number, name, date and deliverable from the draft, names only the regulations
    the draft names, and flags gaps with `[REVIEW: …]` instead of guessing;
  - treats vendors, suppliers, partners, clients and published FAQ or help-center text as
    outside readers for the review step, and routine memos to colleagues as internal;
  - writes concrete work steps and a concrete "Out of scope" line.

  Blind pairwise judges preferred it 117 to 32 (19 ties) across gemini-3.5-flash-lite and
  gpt-6-luna.

### Added
- `scripts/bench_models.py --suite edge|all`: 20 more drafts (injection, questions, pasted
  material, Czech, German and Spanish, a draft stating its own role, code, implied outside
  readers). New checks for leaked scaffolding tags, a leftover `[domain]` placeholder, the
  draft's language and role, and `OUTPUTS` matching the deliverable, plus a `kept` column for
  the share of the draft's specifics carried over. The default is still the 8-draft `core`
  suite.

## 0.10.0 - 2026-09-29

### Security
- Ollama and LM Studio pass the data-protection gate when the draft would leave the
  machine: a base URL that is not loopback, or an Ollama cloud model (`:cloud`, `-cloud`).
- Control characters, bidi overrides and invisible Unicode tag characters are stripped from
  the pasted output and from the draft. An escape sequence in a model's reply could end a
  terminal's bracketed paste and run the lines after it.
- The gate also catches `DB_PASSWORD=…`, `access_token=…`, `AWS_SECRET_ACCESS_KEY=…`,
  JSON `"client_secret": "…"`, PGP private key blocks, and GitLab and Hugging Face tokens.
- API keys no longer appear in the `repr()` of the settings or providers.
- Gitleaks allowlists two historical test values by fingerprint instead of all of
  `tests/test_redaction.py`. Pre-commit hooks are pinned to commit SHAs and updated by
  Dependabot, zizmor checks the workflows, and Dependabot waits 7 days before proposing a
  new release.

### Fixed
- Output is always UTF-8. On Windows, a rewrite with letters outside the ANSI code page
  (Czech, Vietnamese) crashed into a blank expansion.
- Building a wheel (`uv build`, any non-editable install) failed because
  `prompts/default.md` was added twice.
- `PROMPT_TEMPERATURE` also applies to Ollama.
- The macOS installer no longer needs a system `python3`, and makes `.env` readable by
  the current user only.

### Changed
- Settings are validated strictly: booleans must be `true` or `false` (`OLLAMA_THINK=1`
  used to mean false), and timeouts and token caps must be finite numbers above 0.
- `--model` is applied to the settings of whichever provider runs, so the gate sees the
  model actually used.
- Development: the dev tools are a uv dependency group (`uv sync`, no `--extra dev`), mypy
  runs strict over `src` and `scripts`, and CI adds Python 3.14 and a 95% coverage floor.

## 0.9.0 - 2026-09-29

### Security
- The redaction gate scans in linear time. An 80,000-character clipboard used to take
  15 s and freeze Espanso before any request timeout applied.
- The gate also scans a Unicode-normalised copy of the draft, so no-break or zero-width
  spaces, soft hyphens and fullwidth digits no longer hide a card number or API key.
- Drafts over 50,000 characters are refused.

### Fixed
- The installers no longer overwrite Espanso's own `match/base.yml`. The `-p-` template
  now ships as `prompts-template.yml`. A `base.yml` deployed by an earlier version is
  backed up and removed, and any match or config file whose content differs is backed
  up to `.bak-<timestamp>` before it is replaced.
- Windows installer: match files are read as UTF-8 (Windows PowerShell 5.1 turned the
  em dashes into mojibake), a failing `uv` or `espanso` command stops the script, and
  `espanso start` is used when Espanso is not running.
- A rewrite cut off at the max-tokens cap ends with
  `[prompt-workflow: output truncated at max tokens]` instead of passing as complete.
  A reasoning model that spent the whole budget thinking asks for a larger
  `--max-tokens`.
- A `<think>` block left open by truncation is dropped instead of pasted.
- Anthropic: an unexpected content block is reported as a malformed response.
- The `-p-` template's independent-review step matches the `default` profile word for
  word.
- `.env`: an inline ` # comment` after an unquoted value is no longer part of the value.
- `bench_models.py`: `model@auto` means OpenRouter's own routing, as in `--model`.

### Changed
- CI: checkout no longer persists credentials; tests run on pushes to `main` and on
  pull requests. Ruff's version is pinned once, in `uv.lock`.

## 0.8.0 - 2026-09-29

### Changed
- Bumped `typer` to 0.27.2.

### Fixed
- The `prompts-llm.yml` header comment no longer contains the CLI placeholder, so the
  installers stop writing your absolute CLI path into it.

## 0.7.0 - 2026-09-29

First public release.

### Features
- `prompt-workflow improve` rewrites a clipboard, stdin or argument draft into a precise
  prompt through OpenRouter (default), Anthropic, Ollama or LM Studio. Output has no
  trailing newline, and every failure is printed inline as `[prompt-workflow: …]` with
  exit code 0, so Espanso always has something to paste.
- `default` profile: rewrites the draft into the golden template
  (`CONTEXT / GOAL / INSTRUCTIONS / CONSTRAINTS / INPUTS / OUTPUTS`), choosing plan-first
  or execute-now, and independent or self review, from the draft. `general` profile: a
  lighter "make this prompt precise" rewrite. Any `*.md` in `prompts/` becomes a profile.
- `PROMPT_PERSONA` opens the rewrite's CONTEXT with your role, and fills the `-p-` snippet
  via `prompt-workflow persona`.
- Triggers: `-i-` (standard tier), `-ip-` (pro tier: a reasoning model), `-if-` (a popup
  picks the model, effort, max tokens and timeout for one call), `-il-` (Ollama), `-ilm-`
  (LM Studio), `-ic-` (Anthropic, commented out), plus the static `-p-`, `-prompt-` and
  `-risk-` snippets.
- OpenRouter endpoint pinning (`OPENROUTER_PROVIDER`, `OPENROUTER_ALLOW_FALLBACKS`) and
  reasoning effort (`OPENROUTER_REASONING_EFFORT`), with the reasoning trace excluded from
  the pasted text. `<think>` blocks from local models are stripped.
- `scripts/bench_models.py` scores models on template fidelity, latency and real cost from
  OpenRouter's usage data.
- macOS and Windows installers that write the absolute CLI path into the Espanso match files.

### Security
- Data-protection gate: every OpenRouter and Anthropic call is scanned first and blocked on
  payment cards (Luhn-checked, space/dot/dash separated), emails, vendor API keys
  (OpenRouter, Anthropic, OpenAI, Stripe, GitHub, Slack, Google, xAI, AWS), JWTs, bearer
  tokens, PEM private keys, `user:password@` URLs, `password=…`-style assignments,
  confidentiality labels and Vietnamese ID formats, unless `ALLOW_CLOUD_OVERRIDE=true`.
  Providers are built only through `make_provider()`, which wraps cloud ones in the gate.
- `PROMPT_EXTRA_PATTERNS` adds your own `;`-separated regexes to the gate. Matches are
  reported as `custom_1`, `custom_2`, … so the pattern text never appears in the output.
- Cloud base URLs must be `https://` (plain `http` only to loopback), so a key is never
  sent in clear text.
- `.env` is read from `PROMPT_WORKFLOW_ENV`, the installed repository, or the user config
  dir, never from the current directory, so a planted `.env` cannot redirect the endpoint
  or switch off the gate.
- Match files quote the CLI path (paths with spaces work) and no longer `cd`; the
  installers refuse a CLI path containing characters the shell or YAML would interpret.
- The installers leave Espanso's `config/default.yml` alone unless `--with-config` /
  `-WithConfig` is passed.
- CI actions are pinned to commit SHAs, dependencies install from the lockfile
  (`uv sync --locked`), Dependabot keeps both current, and gitleaks scans every push.
