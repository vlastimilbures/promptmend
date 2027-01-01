# Troubleshooting

This page lists what to do when a trigger does not fire, pastes a `[promptmend: …]` marker
instead of a rewrite, or the output looks wrong. Start with `promptmend doctor`, then find the
symptom under its area.

## Contents

- [Start with doctor](#start-with-doctor)
- [Triggers and Espanso](#triggers-and-espanso)
- [Windows](#windows)
- [Settings and keys](#settings-and-keys)
- [Provider errors](#provider-errors)
- [Gate and blocked calls](#gate-and-blocked-calls)
- [Output problems](#output-problems)
- [Local models](#local-models)
- [Usage history](#usage-history)

## Start with doctor

```bash
promptmend doctor            # install, settings, keys, Espanso, match files, history, folders
promptmend config validate   # the settings alone, as a trigger reads them
```

`doctor` exits 4 when it finds a problem and names it; its last line counts the problems and
says which to fix first, or that `promptmend setup` is next. Its output is safe to paste into an
issue: it never shows a key, your persona or clipboard text. The interface's Checks tab
shows the same checks.

`doctor` also asks pypi.org whether a newer release exists, at most once a day, and keeps the
answer in `update-check.json` in the data folder (see
[Files and folders](configuration.md#files-and-folders)); `PROMPT_UPDATE_CHECK=false` turns
that off. It asks a loopback Ollama or LM Studio whether it answers (and Ollama for its list of
models, in the same request), once per run (setup asks too), only when a deployed trigger uses it.

## Triggers and Espanso

| Symptom | Fix |
|---------|-----|
| Trigger does not expand right after a letter, digit, `-` or `=`, or in a field you emptied with the keyboard | Triggers only fire at the start of a word, judged by what you last typed. Type a space first, or click into the field. See [When a trigger fires](usage.md#when-a-trigger-fires) |
| Trigger does not expand | On macOS, allow Espanso under System Settings → Privacy & Security → Accessibility. Then run `espanso status`, then `promptmend espanso status`, then `promptmend espanso deploy` |
| `[Espanso]: An error occurred during rendering` | The CLI the matches call is gone or broken: the checkout of an editable install was moved or deleted, or the tool was uninstalled without `promptmend espanso detach`. Once a CLI runs again, `promptmend doctor` reports `launcher: the deployed matches call …, which is gone`. [Install](install.md) it again, then run `promptmend espanso deploy`, or `promptmend espanso detach` to remove the triggers. On Windows, match files from 0.20.0 or earlier, or a trigger of your own copied from one, fail this way on every trigger: see [Upgrading from older versions](install.md#from-before-0230-windows). `espanso log` shows the underlying error |
| `doctor` reports `launcher: the deployed matches call …, this install is …` | Launcher drift: the matches call another install of the CLI than the one you just ran (say, an old checkout after switching to a release). Run `promptmend espanso deploy` from the install you want the triggers to use |
| `doctor` reports ``path_shadow: `promptmend` on PATH is …, not the installed launcher …`` | Your shell runs another, usually older, CLI with other settings than the one Espanso calls. Follow the hint at the end: `deactivate` an active virtual environment, remove a checkout's `.venv` folder from PATH, or uninstall the old CLI (or put the installed launcher's folder earlier on PATH) |
| `doctor` reports a match file as `foreign` or `modified` | `foreign`: a file of that name that no PromptMend deploy wrote here (yours, or another tool's); `modified`: one PromptMend deployed that was edited since. `promptmend espanso status --diff` shows what a deploy would change, and `promptmend espanso deploy` keeps either unless you choose to replace it. A linked Espanso folder (say, `~/.config/espanso` linked from a dotfiles repository) is compared as the folder it points to, as a deploy records it |
| `doctor` reports `prompts-template.yml: stale` (or another match file) | The deployed match files are from an older version, so `-p-` and the `-if-` lists differ from the CLI. Run `promptmend espanso deploy` |
| Expansion is slow | Use a faster model or endpoint (see the [benchmark](benchmark.md)); Espanso waits for the CLI. Or switch to [clipboard output](usage.md#output-paste-or-clipboard) |
| The trigger stays and nothing happens: no rewrite, no marker | Espanso shows nothing while the CLI runs, up to the call's time limit, and a run still going blocks every later trigger. See [The trigger stays and nothing happens](#the-trigger-stays-and-nothing-happens) |
| `[promptmend: Clipboard unavailable: Pyperclip could not find a copy/paste mechanism …]` on Linux | Install `xclip` or `xsel` (X11) or `wl-clipboard` (Wayland) |
| `[promptmend: The clipboard has no text: copy your draft, then type the trigger again]` | The triggers rewrite what is on the clipboard, and it held no text (or only spaces, an image, or a `[promptmend: …]` message, which Espanso on Windows can leave there). Select the draft, copy it, then type the trigger. A call with `--source stdin` or `--source argument`, or with no `--source` and a stdin that is not a terminal, says `Input is empty` instead |
| `[promptmend: stdin was not closed within 30.0s, so nothing was sent: close stdin after the draft, or pass --source clipboard]` | `improve` ran with `--source stdin`, or with no `--source` and a stdin that is not a terminal, and its stdin was still open at the time limit: `improve` reads stdin to its end, so a draft written into a pipe that stays open is never sent either. A launcher or a match of your own should pass `--source clipboard`; a script should close stdin after writing the draft |
| `[promptmend: OpenRouter timed out after 30.0s: try again, or raise PROMPT_TIMEOUT_SECONDS]` | The provider did not answer within the call's time limit; a very long rewrite, such as a long pasted mail on `-ip-`, can take that long. Try again; if it keeps happening, raise the setting the marker names (`PROMPT_PRO_TIMEOUT_SECONDS` on the pro tier, `-ip-`), or use a faster model or endpoint. A call whose limit came from `--timeout` (the timeout picked in the [-if- form](usage.md#the--if--form)) ends `try again with a longer --timeout` instead. See [The time limit](commands.md#the-time-limit) |
| `[promptmend: OpenRouter: no connection within 10s: check the network, VPN or proxy, and that the server is on]` (another provider likewise) | The connection never opened, so nothing was sent, and no timeout setting changes this limit. Usual causes: a company proxy without the VPN, a firewall that drops the call, or an Ollama or LM Studio machine on the network that is asleep |
| `[promptmend: OpenRouter: the proxy settings cannot be used: HTTPS_PROXY, HTTP_PROXY, ALL_PROXY or the system proxy must be an http:// or https:// address (no SOCKS), and NO_PROXY a list of hosts]` (another provider likewise) | One of them, in capitals or small letters, holds a SOCKS address or one that cannot be read, such as a password with a `/`, `#` or `?` that is not percent-encoded (`%2F`, `%23`, `%3F`). Nothing was sent. The marker does not show the value, which can hold a password. See [Proxies](configuration.md#proxies) |

### The trigger stays and nothing happens

Espanso shows nothing while the CLI runs, up to the call's time limit:
`PROMPT_TIMEOUT_SECONDS`, `PROMPT_PRO_TIMEOUT_SECONDS` on the pro tier (`-ip-`),
or the timeout picked in the [-if- form](usage.md#the--if--form). A run still going blocks
every later trigger until it ends. Every run ends by its limit plus 2 s, plus Python's
start-up, with a rewrite or a marker (see [The time limit](commands.md#the-time-limit)); nothing at
all after that means the process never finished (still starting, say) or Espanso lost the
paste. To tell the cases apart:

- Find the run in `promptmend history last` (the newest runs first, in local time, with the
  outcome, the error kind and the latency in ms; `-n 30` for more, `--json` for
  `latency_ms` and `error_kind` by name, times in UTC).
  - `Outcome` `ok`, or any outcome but a timeout (`gate_blocked`, `validation_failed`,
    `clipboard_failed`, …), with its `ms`: the CLI printed its rewrite or marker and
    Espanso did not paste it.
  - `Outcome` `error_marker` with `ms` near the limit and `Error` `timeout` (or `-`, when it
    stalled before its request): the call stalled, and its timed-out marker was not pasted
    either.
  - No row usually means the process never finished. A row can also be lost (see
    [Usage history](#usage-history) and `promptmend doctor`'s `history` line), and with
    `PROMPT_HISTORY=false` nothing is recorded.
- Run the trigger's own call in a terminal to see the time and the marker without Espanso;
  for `-ip-`: `time promptmend improve --tier pro --source argument --text "…"`
  (in PowerShell: `Measure-Command { promptmend improve … | Out-Default }`). It adds a row of
  its own, as a direct call.
- `promptmend doctor --timing` measures the start-up alone (see
  [Timing start-up](commands.md#timing-start-up)).
- On a slow machine, `PROMPT_OUTPUT=clipboard` is the robust mode: the rewrite is on the
  clipboard even when the paste is lost (see [clipboard output](usage.md#output-paste-or-clipboard)).

## Windows

Each entry names the symptom, then the fix.

### doctor says espanso was not found

`doctor` reports `espanso was not found (PATH, …)`.

PromptMend looks for `espansod.exe` in the running Espanso, on PATH, in
`%LOCALAPPDATA%\Programs\Espanso` and in Espanso's uninstall entry. Not found there means
Espanso is not installed, or installed elsewhere and not running. Start it once from the Start
menu (accept its PATH and autostart offer), then run `promptmend doctor` again.

### A portable Espanso does not get the triggers

PromptMend uses a `.espanso` folder next to the running `espansod.exe` (a portable install)
before `%APPDATA%\espanso`. Start the portable Espanso before `promptmend espanso deploy`, so
it is the one found. See [Espanso on Windows](install.md#espanso-on-windows).

### Espanso uses another configuration folder

The deploy succeeds and no trigger expands: Espanso may have been started with an
`ESPANSO_CONFIG_DIR` (or `--config_dir`) that your terminal does not have, which PromptMend
cannot see. Name the folder yourself: `promptmend espanso deploy --espanso-dir <folder> --no-restart`
(`detach` likewise), then restart Espanso the way you usually start it. A restart by PromptMend
would start it without that folder. `promptmend espanso status` and `promptmend doctor` take
`--espanso-dir` too.

`ESPANSO_CONFIG_DIR does not name a folder` means that the variable is set in your terminal and
wrong: Espanso does not start with it either. Correct or remove it.

### Two Espanso instances run

Two Espanso instances run, or the triggers work only some of the time, after installing
Espanso next to a portable copy. Each starts from its own shortcut at sign-in and reads its
own configuration folder.

Keep one: delete the other's shortcut in `shell:startup`, then run `promptmend espanso status`
to see which folder PromptMend deploys to. See
[Espanso on Windows](install.md#espanso-on-windows).

### A new install's command is not recognized

`promptmend` or `espanso` is not recognized right after installing it. Windows Terminal gives
a new tab or window the environment it started with, so it misses the PATH an install just
changed.

- Close every Windows Terminal window (or sign out and in), then open a new one.
- For `espanso`, open Espanso once from the Start menu first and accept its PATH offer; see
  [Espanso on Windows](install.md#espanso-on-windows).

### uv fails with Access is denied in its cache

Installing with uv fails with
`Failed to persist temporary file to …\uv\cache\…: Access is denied`. Another process,
usually antivirus or endpoint protection scanning the file, holds a file in uv's cache while
uv renames it.

- Turn uv's cache off for the install: in PowerShell, run `$env:UV_NO_CACHE = "1"` and then
  the `irm … | iex` part of the [one-command install](install.md#one-command-with-uv) in that
  same window (`install_windows.ps1` from a checkout likewise), or add `--no-cache` to a
  manual `uv tool install`.
- The default exe channel of the one-command install does not install with uv, so it does not
  hit this.
- If it keeps happening, ask for an antivirus exclusion of uv's cache
  (`%LOCALAPPDATA%\uv\cache` by default; `uv cache dir` prints it). If you set `UV_TOOL_DIR`
  and `UV_PYTHON_INSTALL_DIR` to a [Dev Drive](https://learn.microsoft.com/windows/dev-drive/)
  (see [Slow start](#slow-start)), `UV_CACHE_DIR` can point uv's cache there too.

### An update stopped with Access is denied

An update of a uv install stopped with `failed to remove directory …\Scripts: Access is
denied`, and since then `promptmend` and every trigger fail with
`ModuleNotFoundError: No module named 'promptmend'`.

A `promptmend` was still running (usually the open interface) while uv replaced it: uv had
removed the old install already when it found `Scripts\python.exe` in use. Close the
interface and every running `promptmend`, then run the same update again (see
[Update](install.md#update)).

The one-command install with `PROMPTMEND_CHANNEL=uv` and `.\scripts\install_windows.ps1` now
stop before uv runs while one runs. The check is best effort and runs once, so a trigger
started during the update can still cause this.

### Slow start

The first run after an install takes several seconds, and every later command or trigger more
than a second. Windows antivirus and endpoint protection scan each Python file a process
opens, and a file without its compiled bytecode is compiled on first use.

- The fix that helps most is the exe: the one-command install puts it in place by default
  since 0.26.0 (`doctor` then reports the `installer` channel). It is one process with its
  Python modules in a single archive, which started about twice as fast on a scanned machine
  (see [The exe](install.md#the-exe); move a uv install over as
  [Switch from a uv install](install.md#switch-from-a-uv-install) says).
- With uv, the installers (`install.ps1`, `install_windows.ps1`) compile the bytecode at
  install since 0.23.0; after a manual install, run
  `uv tool install --force --compile-bytecode …` with the same arguments.
- If every start stays slow, ask for an antivirus exclusion of uv's folders, or put them on a
  [Dev Drive](https://learn.microsoft.com/windows/dev-drive/) (which scans less): set
  `UV_TOOL_DIR` and `UV_PYTHON_INSTALL_DIR` to folders there (by default under
  `%APPDATA%\uv`), then install again.
- To measure it, run `promptmend doctor --timing`: it times `--version`, `persona` and a stub
  `-i-` trigger through the launcher and through the interpreter, cold and warm, without
  calling a provider (see [Timing start-up](commands.md#timing-start-up)).

### The interface shows checks late

The interface shows its checks, the update check or the setup plan seconds late. On Windows
with Python 3.12, background threads get very little time while the interface runs (#348).
The interface works around it, but the fix is a newer Python:

- the exe (the one-command install's default) brings Python 3.14 from 0.27.0 on;
- a uv install picks its Python at install, so run
  `uv tool install --force --python ">=3.13" …` with the same arguments (see
  [uv on Windows](install.md#uv-on-windows)).

`promptmend doctor --json` shows the Python in use (`checks.version.data.python`).

## Settings and keys

| Symptom | Fix |
|---------|-----|
| ``[promptmend: OPENROUTER_API_KEY is not set: run `promptmend secrets set OPENROUTER_API_KEY` in a terminal]`` (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY` likewise) | Save the key with `promptmend secrets set OPENROUTER_API_KEY` in a terminal, then type the trigger again. `promptmend doctor` names the same command in its `keys` check |
| `[promptmend: OPENROUTER_API_KEY is set and empty in the environment and overrides the saved key: unset OPENROUTER_API_KEY there]` | An empty `OPENROUTER_API_KEY=` in the environment Espanso runs in outranks the saved key ([order of precedence](configuration.md#where-settings-live)), so saving it again does not help. Remove the variable from that environment, then restart Espanso. `promptmend config show` names where each value comes from |
| `[promptmend: OPENROUTER_API_KEY is not set: add it to the .env that PROMPTMEND_ENV names]` | `PROMPTMEND_ENV` is set, so that `.env` alone holds the settings and `secrets set` refuses. Add the key to it, and check that `PROMPTMEND_ENV` names the file you edit where Espanso sees it: no other `.env` is read ([Settings in a .env](configuration.md#settings-in-a-env)) |
| `[promptmend: the settings did not load within …s]`, `[promptmend: the settings took …s to load, …]` or `… timed out after …s, …s of it loading the settings: try again, …]` | Reading the settings files stalled or was slow: the config folder sits on a redirected, synced or network folder (a redirected `%APPDATA%` on a managed Windows laptop, say), or antivirus holds its files. Run `promptmend doctor` to see which config and data folders are used (its `folders` check), and ask IT to keep them on a local disk or exclude them from scanning. See [The time limit](commands.md#the-time-limit) |
| `[promptmend: starting up took …s, past the …s time limit; nothing was sent]` | Start-up alone used up the call's time limit, so no call was made. See [Slow start](#slow-start) under Windows, or raise `PROMPT_TIMEOUT_SECONDS` |
| `[promptmend: config.toml is not valid TOML (at line …)]` | Fix that line of `config.toml` in the config folder (`secrets.toml` likewise) |
| `[promptmend: config.toml is a link to a missing file: put the file back, or delete the link to start from the defaults]` or `[promptmend: the config folder is a link to a missing folder: put the folder back, or delete the link to start from the defaults]` | `config.toml`, the config folder or a folder above it is a symlink and what it points to is gone: the dotfiles folder was moved or is not mounted. Nothing is sent, since the settings in it (`PROMPT_LOCAL_ONLY`, say) cannot be read. Put it back or correct the link. Deleting the link, or saving a setting (which creates a missing file again and warns), lets the triggers run without the earlier settings: set `PROMPT_LOCAL_ONLY` again if you use it. A save never creates a missing folder: it fails with `the folder the link points to is missing` |
| `[promptmend: the drive or share that holds the config folder cannot be reached: connect it, then try again]` on Windows | The config folder (`%APPDATA%\promptmend`, say) is on a network drive or share, and it is offline. Nothing is sent, since the settings in it (`PROMPT_LOCAL_ONLY`, say) cannot be read. Connect the drive, the network or the VPN, then type the trigger again |
| `[promptmend: config.toml cannot be read (Permission denied): check the access to it and to the folders above it]` (`secrets.toml` likewise) | Your account may not read the file, or not open the config folder or one above it (`sudo` created it, say). Nothing is sent, since the settings in it (`PROMPT_LOCAL_ONLY`, say) cannot be read. `promptmend config validate` shows the path. On macOS and Linux `ls -ld` on each folder and the file shows its owner and mode: make yourself the owner (`sudo chown`), then `chmod 700` the config folder and `chmod 600` the file |
| `[promptmend: the settings file named by the environment variable PROMPTMEND_ENV is missing: put it back, or remove the variable to use the saved settings (or the defaults)]` or `… cannot be read (…): correct that, or remove the variable …` | `PROMPTMEND_ENV` is set where Espanso starts, and there is no file at that path (it was moved, its drive is not mounted, or the path has a typing mistake), or Espanso has no access to it, or the path is a folder. Nothing is sent, since the settings in it (`PROMPT_LOCAL_ONLY`, say) cannot be read. `promptmend config validate`, run where the variable is set, shows the path. Correct the file or the path. Or remove the variable where Espanso gets it and start Espanso again (the link says where to look): the triggers then use `config.toml` and `secrets.toml`, or the defaults where nothing is saved, so set `PROMPT_LOCAL_ONLY` again if you use it ([Settings in a .env](configuration.md#settings-in-a-env)) |
| doctor or `config validate`: `the secrets file can be read by other users` (macOS, Linux) or `the secrets file's access list or owner is not private to your account` (Windows), or `could not check the secrets file's …` | Something widened the permissions of `secrets.toml` after it was written, or they could not be read. On macOS and Linux run `chmod 600` on it; on Windows save a key again with `promptmend secrets set OPENROUTER_API_KEY`, which rewrites the file with an access list for your account alone. See [API keys](configuration.md#api-keys) |
| `error: secrets.toml changed while OPENROUTER_API_KEY was being saved (another save at the same moment?); nothing was written: run it again` (or `was being removed`) | Another key was saved at the same moment (the interface and `secrets set`, say). Nothing was written, so the other key is kept: run the same command, or press the same button, again |
| `[promptmend: …_API_KEY contains a non-ASCII or invisible character…]` | The key was pasted with a smart quote or an invisible character. Save it again as plain text |
| `[promptmend: … request failed: invalid header value (check the API key)]` | The key contains a line break or another character a key never has. Save it again |
| `[promptmend: OPENROUTER_REASONING_EFFORT must be empty or one of …]` | Fix the value with `promptmend config set` (`OPENROUTER_PRO_REASONING_EFFORT` likewise) |
| `[promptmend: OLLAMA_THINK must be true or false, got …]` (or `must be a number above 0`) | Fix that value. A long value, or one that looks like a key, is shown as `<redacted, N chars>` |
| `[promptmend: … in .env runs into the next line; add the missing newline]` | Two lines of the `.env` were saved as one. Split them |
| `[promptmend: … must be an https:// URL]` | A cloud `*_BASE_URL` uses `http`. Switch it to `https` |
| `[promptmend: Unknown profile: 'default-pro'. Choose from: default, general]` (or another name) | `PROMPT_PROFILE`, `PROMPT_PRO_PROFILE` or `PROMPT_LOCAL_PROFILE` names a profile that is neither built in nor one of [your own](profiles.md#your-own-profiles). `default-pro`, an alias of `default` until 0.28.0, is gone: remove the setting with `promptmend config unset PROMPT_PRO_PROFILE` (or `PROMPT_PROFILE`), or set it to a name the marker lists. `promptmend config validate` names it too |
| `config validate` shows `note: … ALLOW_CLOUD_OVERRIDE in config.toml is now PROMPT_GATE_OVERRIDE; the old name works until 0.30.0` (or `in .env`, `in the environment`; doctor's `config` check warns of a finding) | One of four [renamed settings](configuration.md#renamed-settings) is set under its old name. It still applies, so nothing breaks before 0.30.0. In `config.toml`, run `promptmend config set PROMPT_GATE_OVERRIDE <value>` (with the new name of the one it names): any save rewrites the old name. In a `.env` or your shell profile, rename the line yourself. When it says the old name `is ignored there`, the new name is set in the same place and wins: remove the old line |
| `config validate` reports `'PROMPT_UI_INTRO' in config.toml is not a setting; it was ignored` (doctor's `config` check warns of a finding) | The switch for the intro screen, which 0.25.0 removed; until 0.28.0 it was skipped without a word. The triggers ignore it. Remove it with `promptmend config unset PROMPT_UI_INTRO` |
| `config validate` reports ``OPENROUTER_API_KEY in config.toml is a secret; clear it with `promptmend config unset OPENROUTER_API_KEY` and save the key with `promptmend secrets set OPENROUTER_API_KEY` `` (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY` likewise), and every `config set` fails with the same text and `until then nothing is saved in config.toml` | The key was written into `config.toml` by hand. It is still used, but nothing more is saved in that file while it is there. Run `promptmend config unset OPENROUTER_API_KEY`, which removes the line without showing the key, then save the key with `promptmend secrets set OPENROUTER_API_KEY` |
| `error: 'ui' in …/config.toml is a section, not a setting; edit the file by hand` (another name likewise) | `config unset` removes a single value only, never a `[section]` and what is in it. config.toml holds no sections of its own: delete it in an editor |

## Provider errors

The text after each hint is the provider's own reason.

| Symptom | Fix |
|---------|-----|
| `[promptmend: OpenRouter returned HTTP 401: check the API key…]` | Wrong key. Replace it with `promptmend secrets set OPENROUTER_API_KEY` |
| `[promptmend: OpenRouter returned HTTP 402: out of credits…]` | Add credits to your OpenRouter account. With a low balance this can come although some credit is left: before a call, OpenRouter checks the cost of the draft plus the whole output cap, not of the reply you would get, and it allows only part of a low balance at once, recent calls included, so waiting a moment can help. A lower `OPENROUTER_MAX_TOKENS` (`OPENROUTER_PRO_MAX_TOKENS` for the pro tier alone) then lets the call through, but can cut off a long rewrite |
| `[promptmend: … returned HTTP 429: rate limited…]`, `… HTTP 5xx: provider unavailable…` or `… returned an error (code …)` | The provider is busy or down. A rate limit (unless it asks to wait more than 3 s), a 502/503/504/529 or a refused connection to another machine was already retried once within the time limit. Trigger again in a moment, or pick another endpoint in `-if-` |
| ``[promptmend: …: the server's certificate is not trusted by this computer (TLS verification failed: …); see `promptmend doctor`]`` | The endpoint's TLS certificate is not trusted, often because a company proxy inspects HTTPS with a root that is not in the store it is checked against. The reason after the colon is the operating system's or OpenSSL's, shortened. It is not retried. Run `promptmend doctor`: `tls` says what certificates are checked against. If `SSL_CERT_FILE` or `SSL_CERT_DIR` is set, the bundle it names lacks your company's CA (or is not there: `tls` warns): fix or unset it. Otherwise ask IT to install the company root in the system store, or point `SSL_CERT_FILE` at a CA bundle that includes it, set where Espanso sees it (see [Certificates](configuration.md#certificates)) |
| `[promptmend: …: SSL_CERT_FILE does not name a usable CA bundle: correct it or unset it]` | The file `SSL_CERT_FILE` names is missing, cannot be read or holds no certificate. Point it at a PEM file, or unset it where Espanso starts (see [Certificates](configuration.md#certificates)) |
| The same certificate error for every public site, with `tls` reporting `os_trust_store` | The trust store loads but cannot validate the chain: a Linux system without CA files at OpenSSL's default paths (install your distribution's `ca-certificates`), or a Windows machine whose store lacks the public root and cannot fetch it (a locked-down network). Point `SSL_CERT_FILE` at a CA bundle (such as certifi's `cacert.pem` plus your company's CA), set where Espanso sees it (see [Certificates](configuration.md#certificates)) |
| `[promptmend: … HTTP 400: bad request…]` or `… HTTP 404: not found…` | Check the model slug, the endpoint pin and the base URL. A 400 that names `temperature` means the model takes none: leave `ANTHROPIC_TEMPERATURE` or `OPENAI_TEMPERATURE` empty for those two, or set `PROMPT_TEMPERATURE=` (empty) for OpenRouter, Ollama and LM Studio. With `OPENROUTER_DATA_COLLECTION=deny`, a 404 can also mean no endpoint for that model meets the data policy (see [Data collection preference](privacy.md#data-collection-preference)) |
| `… the model stopped early (content_filter)]` at the end, or `… declined the request (refusal)` | A content filter or the model's safety policy stopped the rewrite. Rephrase the draft or use another model |

## Gate and blocked calls

| Symptom | Fix |
|---------|-----|
| `[promptmend: Blocked cloud call. Sensitive content detected: an email address. …]` | The [gate](privacy.md#the-data-protection-gate) matched; the message names what it found in plain words (see [What the gate finds](#what-the-gate-finds)). Remove the content or use a local trigger (with `PROMPT_GATE_LOCAL=true` the message offers none, since those are gated too). If the message offers `-iok-` and the content may leave your machine, use `-iok-` for this draft. `-iok-` runs the standard-tier OpenRouter model, so a blocked `-ip-` or `-if-` through OpenRouter says so. Anthropic, OpenAI and a remote Ollama or LM Studio have no one-off trigger, so their message offers none |
| `[promptmend: Blocked cloud call. Sensitive content detected: a payment card number. …]` on a draft with no card number in it | Something in the draft looks like a card to the [gate](privacy.md#what-it-blocks): 13 to 19 digits in groups (split by spaces, dots, dashes or one line break) that pass the card checksum, as at least one in ten does (a Unix time with a fraction such as `1732700000.123456` is such a group), or a long number without separators that has a card brand's prefix and length and passes the checksum. `-iok-` does not send it: a card number is a hard finding. Replace the number with a placeholder or shorten it, or use a local trigger |
| `[promptmend: Blocked call to the local server …]` | `PROMPT_GATE_LOCAL=true` and the gate matched a `-il-`/`-ilm-` draft. Remove the content, or set `PROMPT_GATE_LOCAL=false` if your `localhost` server runs the model itself (not a relay to a cloud API) |
| `-il-` or `-ilm-` says `Blocked cloud call` | `OLLAMA_BASE_URL` / `LMSTUDIO_BASE_URL` points at another machine, or the Ollama model is a cloud model, so the gate applies. Use a model on `localhost` for sensitive drafts |
| `[promptmend: sent despite: an email address, a confidentiality label]` at the top of a rewrite | You used `-iok-`; the draft was sent despite those findings. The line names only what kind of thing was found, never the text. Delete the line |
| `[promptmend: Input is too long …]` | The input (the clipboard, stdin or `--text`) holds more than 50,000 characters. Copy just the draft |

### What the gate finds

A marker names each finding in plain words; `doctor`, `config validate` and the
`PROMPT_PERSONA` checks use the stable name (the usage history records no finding). The gate is a heuristic: it misses some
secrets and flags some harmless text. "Soft" findings can be sent once with `-iok-`; the
others never leave this way (see [Overriding a block](privacy.md#overriding-a-block)).

| Stable name | The marker says | Known false positives | How to proceed |
|-------------|-----------------|-----------------------|----------------|
| `confidential_label` | a confidentiality label | The upper-case words (`CONFIDENTIAL`, `RESTRICTED`, `INTERNAL ONLY`, `DO NOT DISTRIBUTE`) anywhere, and phrases such as *internal only* or *do not distribute* in a sentence: "Summarise: the API is internal only for now" and "TODO: RESTRICTED mode should be configurable" are both flagged | Soft: `-iok-`, or reword it |
| `vietnam_id_12` | a 12-digit number shaped like a Vietnamese ID | Other 12-digit numbers, such as AWS account IDs outside an ARN: about 2.5% of random 12-digit numbers have a valid province and century code | Soft: `-iok-`. If you never handle Vietnamese IDs, turn the `vn` pack off with `PROMPT_GATE_PACKS` (see [Pattern packs](privacy.md#pattern-packs)) |
| `vietnam_id_9` | a Vietnamese ID or passport number | A 9-digit number next to *passport*, *ID card* or *national ID* | Soft: `-iok-`, or turn the `vn` pack off |
| `email` | an email address | Any address, including your own or a public one | Soft: `-iok-` |
| `iban` | a bank account number (IBAN) | Rare (the checksum must pass) | Soft: `-iok-` |
| `payment_card` | a payment card number | A number of 13 to 19 digits written in groups that passes the card checksum, as at least one in ten does (an order number, a Unix time with a fraction); a long number without separators only when it also has a card brand's prefix and length | Replace the number with a placeholder or shorten it, or use a local trigger. `-iok-` does not send it |
| `openrouter_key`, `anthropic_key`, `openai_key`, `stripe_key`, `google_api_key`, `xai_key` | an API key (OpenRouter), (Anthropic), (OpenAI), (Stripe), (Google), (xAI) | Example keys in documentation | Remove it, or use a local trigger |
| `github_token`, `gitlab_token`, `huggingface_token`, `slack_token`, `npm_token` | an access token (GitHub), (GitLab), (Hugging Face), (Slack), (npm) | Example tokens in documentation | Remove it, or use a local trigger |
| `service_token` | a service's token or webhook URL | Example tokens and webhook URLs in documentation (Atlassian, Google OAuth, Shopify, Slack, Discord and others; [the full list](privacy.md#what-it-blocks)) | Remove it, or use a local trigger |
| `aws_access_key`, `azure_key` | an access key (AWS), (Azure) | Example keys in documentation | Remove it, or use a local trigger |
| `jwt` | a JSON Web Token | Example tokens | Remove it, or use a local trigger |
| `pem_private_key` | a private key | A `-----BEGIN … PRIVATE KEY-----` line quoted in docs | Remove it, or use a local trigger |
| `bearer_token` | a bearer token | `Bearer` followed by a long placeholder | Remove it, or use a local trigger |
| `url_credentials` | a password in a URL | `scheme://user:placeholder@host` examples | Remove it, or use a local trigger |
| `secret_assignment` | a password or secret assigned to a name | `token: abc12345`-style placeholders with a digit (`${TOKEN_1}`, `$TOKEN_1` and `<your-token-1>` pass); `--password` or a `Password` table row followed by any word with a digit | Remove it, or use a local trigger |
| `password_value` | a password written out | "the password is …" or "password changed to …" followed by any word with a digit | Remove it, or use a local trigger |
| `basic_auth` | a Basic auth password | `Basic` followed by base64 that decodes to `user:password` | Remove it, or use a local trigger |
| `curl_user` | a password in a curl command | `curl -u user:placeholder` | Remove it, or use a local trigger |
| `credential_pair` | an email address with a password | An address followed by a word with letters and digits | Remove it, or use a local trigger |
| `bare_token` | a single password-like word | A one-word draft in mixed case with a digit (`getUser2FA`) | Copy the whole draft, not one word |
| `custom_1`, `custom_2`, … | your pattern 1, your pattern 2, … | Whatever your `PROMPT_EXTRA_PATTERNS` entry matches | Remove it, use a local trigger, or narrow the pattern (see [Your own patterns](privacy.md#your-own-patterns)) |

## Output problems

| Symptom | Fix |
|---------|-----|
| `… the reply hit the model's output limit and is cut off]` at the end, or `… used its whole output limit before writing any text; raise OPENROUTER_MAX_TOKENS]` (the setting that capped this call, or `--max-tokens` when the call passed it) | The model hit its output cap, often by spending it on reasoning. Raise `OPENROUTER_MAX_TOKENS` (`OPENROUTER_PRO_MAX_TOKENS` for the pro tier alone: `-ip-`, `-if-`, `--tier pro`; `ANTHROPIC_MAX_TOKENS` for Anthropic, or a lower `ANTHROPIC_REASONING_EFFORT`, `OPENAI_MAX_TOKENS` for OpenAI), or pick a larger max tokens (or lower effort) in `-if-`. For Ollama raise `OLLAMA_NUM_CTX`: without `--max-tokens` the reply ends when the context window is full. For LM Studio load the model with a larger context length. If a higher cap does not help with Anthropic, the context window is full: shorten the draft |
| `[promptmend: Anthropic filled the model's context window before writing any text; shorten the draft or use another model]` | The draft and the model's thinking took the whole context window, so a higher `ANTHROPIC_MAX_TOKENS` does not help. Shorten the draft, or set a model with a larger window |
| `[promptmend: the reply does not follow the template; check it before use]` at the end | The reply lacks a section tag of the profile's template: the model refused, answered the draft instead of rewriting it, or left a section out. The text before the note is the model's reply, unchanged. Type the trigger again with the draft on the clipboard, or use another model; a small local model does better with the [`general` profile](profiles.md#general), which has no template |
| Reasoning text appears in the output | A `<think>` block at the start of the reply is stripped (a later one is kept as answer text). With Ollama, keep `OLLAMA_THINK=false`, the default (`promptmend config show` says where a `true` comes from). For reasoning in another form, use another model, or [open an issue](https://github.com/vlastimilbures/promptmend/issues) that names the model and shows how its reply marks the reasoning |
| The rewrite landed in the wrong window | Espanso pastes wherever the focus is when the answer arrives. Do not switch windows while it runs, or use [clipboard output](usage.md#output-paste-or-clipboard) |

## Local models

| Symptom | Fix |
|---------|-----|
| `[promptmend: Ollama is not running on 127.0.0.1:11434: start it, then try again]` (`LM Studio` likewise) | Nothing answers at `OLLAMA_BASE_URL` / `LMSTUDIO_BASE_URL`. Start Ollama (the app, or `ollama serve`) and pull the model (`ollama pull qwen3:8b`); for LM Studio, load a model and enable its local server. The connection is not retried |
| `[promptmend: OpenRouter: no server is running on 127.0.0.1:8080: start it, then try again]` | A cloud provider's base URL points at this computer (a local proxy, say) and nothing answers there. Start that server, or set the `*_BASE_URL` back to the provider's own |
| ``[promptmend: Ollama does not have the model: `ollama pull qwen3:8b`]`` | Ollama runs on this computer without the model `OLLAMA_MODEL` names. Run the command shown, or set `OLLAMA_MODEL` to one that `ollama list` shows |
| `[promptmend: Ollama request failed: …]` | The connection broke off, or `OLLAMA_BASE_URL` names another machine that could not be reached (a refused connection there is retried once). Check that Ollama runs there and listens on the network, and that the model is pulled (`ollama pull qwen3:8b`) |
| On Windows, every `-il-` or `-ilm-` call takes about 2 s longer than the model needs, and `promptmend doctor` says `may wait about 2 s for ::1 at localhost` | `OLLAMA_BASE_URL` / `LMSTUDIO_BASE_URL` names `localhost`, which Windows tries as `::1` first, while the server listens on `127.0.0.1` only. Use `127.0.0.1` where doctor says the setting comes from: for a saved setting the command it prints, such as `promptmend config set OLLAMA_BASE_URL http://127.0.0.1:11434`; else the environment or your `PROMPTMEND_ENV` file (see [Ollama](configuration.md#ollama)) |
| `[promptmend: Ollama: the draft does not fit the model's context window; raise OLLAMA_NUM_CTX]` | The profile and the draft are longer than the model's context window. Raise it, such as `promptmend config set OLLAMA_NUM_CTX 16384`, or shorten the draft; see [Ollama context window](configuration.md#ollama-context-window) |
| Rewrites through Ollama or LM Studio ignore the template | An Ollama before 0.12.6, or LM Studio, may have shortened a long prompt without an error; see [Ollama context window](configuration.md#ollama-context-window) |

For fully local use, pull a model (`ollama pull qwen3:8b`) or load one in LM Studio and enable
its local server, then check it answers:

```bash
curl http://127.0.0.1:11434/api/tags      # Ollama
curl http://127.0.0.1:1234/v1/models      # LM Studio
```

## Usage history

| Symptom | Fix |
|---------|-----|
| doctor: `history: N write(s) lost` | The history write took longer than its time budget, often the first one (it creates the database) or on a machine whose antivirus or endpoint protection scans the data folder. Such a write now waits in a `history.spool.<id>.json` file and is stored by a later call. Earlier releases also dropped every run whose model name looked like a secret. The line is a warning until 30 days after the last loss, then only information. `promptmend history reset` clears the count, but also deletes every recorded run, so there is no need to run it for this. The losses are counted in empty `history.lost.<id>.<n>.drop` files in the data folder (at most 1,000 files, so the count can stop there); `promptmend history reset` deletes them. See [Usage history](privacy.md#usage-history) |
| doctor: `N record(s) waiting in history.spool.* files` | The database was locked or unusable when doctor tried to store them. Run `promptmend stats`, which stores them; if doctor says the database is corrupt, `promptmend history reset` starts a new one (and deletes the waiting records) |
| The model shows as `not-recorded` | The model's name looks like a password or token (`WizardLM2:8x22b`) or matches your `PROMPT_EXTRA_PATTERNS`, so the name is not stored; the rest of the run is. See [What is never stored](privacy.md#what-is-never-stored) |
| A call is missing from `promptmend stats` | Run `promptmend doctor` and check its `history` line. A call whose write took too long is stored by a later call or by `stats` itself |

## See also

- [Install](install.md#update): updating and redeploying the match files
- [Configuration](configuration.md): where each setting lives
- [Privacy](privacy.md): why the gate blocked a call
- [Install, "Upgrading from older versions"](install.md#upgrading-from-older-versions):
  leftovers from an older release
