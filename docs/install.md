# Install, update and uninstall

This page covers getting PromptMend running on macOS, Windows or Linux, keeping it up to date,
switching between install channels and removing it again. It also holds the notes for anyone
upgrading from an older release. The README's
[Install](../README.md#install) section has the short version.

## Contents

- [Requirements](#requirements)
- [Choose a channel](#choose-a-channel)
- [macOS](#macos)
- [Windows](#windows)
- [Linux](#linux)
- [Verify a download](#verify-a-download)
- [Set up](#set-up)
- [Update](#update)
- [Switch channel](#switch-channel)
- [Uninstall](#uninstall)
- [Upgrading from older versions](#upgrading-from-older-versions)
- [Install from a checkout](#install-from-a-checkout)

## Requirements

- [Espanso](https://espanso.org/install/), installed and running.
- macOS or Windows. Linux works too: the CLI is tested there, but the triggers are not used
  day to day, and the clipboard needs a helper tool (see [Linux](#linux)).
- For the default `-i-` trigger, an [OpenRouter API key](https://openrouter.ai/keys). For
  fully local use, [Ollama](https://ollama.com) or [LM Studio](https://lmstudio.ai) instead.
- For OpenRouter, an account with credits: without them a new account's first `-i-` fails
  (see [the benchmark](benchmark.md#at-a-glance) for what a rewrite costs).
- Python 3.12 or later. You do not install it yourself: Homebrew brings its own, and uv
  downloads one when needed.

## Choose a channel

Every channel installs the same release files that the release workflow built and tested:
the sdist or wheel, with the exact dependency versions from `uv.lock`, or on Windows the
frozen build made from them. Each installs the CLI only; [Set up](#set-up) then writes the
Espanso match files.

| Channel | macOS | Windows | Linux | Updates with |
|---------|-------|---------|-------|--------------|
| Homebrew tap | Recommended | — | Yes | `brew upgrade promptmend` |
| One-command install (`install.ps1`), the exe | — | Recommended | — | The same command again |
| One-command install with `PROMPTMEND_CHANNEL=uv` | — | Yes | — | The same command again |
| uv from PyPI | Yes | Yes | Recommended | `uv tool install --force …` |
| uv from a GitHub Release wheel | Yes | Yes | Yes | `uv tool install --force …` |

PyPI and the Homebrew tap carry releases from 0.19.0 on, the GitHub Release wheels from 0.16
on, and `install.ps1` from the release after 0.19.0 on; it installs the exe from 0.26.0
on (before, it always used uv). There is no Scoop or WinGet package yet: a WinGet
package of the same exe is being prepared (see [The exe](#the-exe)).
To run the code from a git checkout instead, see
[Install from a checkout](#install-from-a-checkout).

## macOS

Install Espanso first (`brew install espanso`, or the disk image from
[espanso.org](https://espanso.org/install/)), open it once and allow it under System Settings →
Privacy & Security → Accessibility. Without that permission no trigger expands.

### Homebrew (recommended)

```bash
brew tap vlastimilbures/tap
brew trust --formula vlastimilbures/tap/promptmend
brew install vlastimilbures/tap/promptmend
```

The formula lives in the project's own tap,
[vlastimilbures/homebrew-tap](https://github.com/vlastimilbures/homebrew-tap), not in
homebrew/core. It installs the sdist attached to the GitHub Release and every dependency from
PyPI, each pinned by SHA-256 to what the release's `uv.lock` records, into a virtual
environment on Homebrew's Python. When it is done, `brew install` reminds you of the next
steps: start Espanso, then run `promptmend setup` (see [Set up](#set-up)).

A tap is a third-party repository: Homebrew runs its formulas with your user's rights and
updates them on every `brew update`. Only add a tap you trust; `brew untap vlastimilbures/tap`
removes it.

Homebrew 6.0.0 and later also refuses to load a formula from a third-party tap until you trust
it (`Refusing to load formula … from untrusted tap`). `brew trust --formula` trusts this one
formula only, as installing it by its full name does; `brew trust vlastimilbures/tap` would
trust everything the tap adds later too. On an older Homebrew, skip that line. See
[Tap trust](https://docs.brew.sh/Tap-Trust).

### uv

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`
works), then:

```bash
uv tool install promptmend -c https://github.com/vlastimilbures/promptmend/releases/latest/download/constraints.txt
```

The package is [`promptmend` on PyPI](https://pypi.org/project/promptmend/), uploaded by the
release workflow through PyPI's trusted publishing (no stored token). The `-c` file is the
release's `constraints.txt`: the exact dependency versions from `uv.lock`. Without it, uv
would resolve the version ranges afresh and could pick a dependency version no release was
tested with.

To install one particular release, pin both the package and its constraints:

```bash
uv tool install promptmend==<version> \
  -c https://github.com/vlastimilbures/promptmend/releases/download/v<version>/constraints.txt
```

If a new terminal does not find `promptmend`, run `uv tool update-shell` once.

## Windows

### Espanso on Windows

Install Espanso before PromptMend, either from [espanso.org](https://espanso.org/install/) or
with `winget install -e --id Espanso.Espanso`. Either way, it is not ready yet:

1. Open Espanso once from the Start menu, unless its installer already did (winget does not),
   and accept its first-run wizard, which adds Espanso to PATH and starts it with Windows.
   Until then, `espanso` is not on PATH and Espanso is not running.
2. Close every Windows Terminal window, or sign out and in again. A new tab or window keeps
   the environment Windows Terminal started with, so it does not see a PATH that an install
   (Espanso, uv, or uv's `update-shell`) changed since. Do the same after installing
   PromptMend, before the first `promptmend` command.

A portable Espanso (the zip, unpacked to a folder of your choice) keeps its configuration in
the `.espanso` folder next to `espansod.exe`; an installed one uses `%USERPROFILE%\.espanso` or
`%USERPROFILE%\.config\espanso` if there is one, else `%APPDATA%\espanso`. The variable
`ESPANSO_CONFIG_DIR` goes before all of them.
PromptMend deploys to the portable folder while that Espanso is the one running, so start it
before `promptmend setup` or `promptmend espanso deploy`. `promptmend espanso status` names
the folder PromptMend uses; `.\espanso path config`, run from the portable folder, shows
Espanso's own answer.

Keep only one Espanso. A portable copy usually starts from its own `espanso.lnk` in your
Startup folder (`shell:startup`), and the installed one's wizard adds autostart of its own, so
two Espanso instances, each with its own configuration folder, can start at sign-in. Delete
one of the two shortcuts, or remove the portable folder once the installed Espanso works.

### One command (recommended)

Paste this into PowerShell or a Command Prompt. It needs no Python or uv:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://github.com/vlastimilbures/promptmend/releases/latest/download/install.ps1 | iex"
```

`install.ps1` is attached to each GitHub Release from the release after 0.19.0 on (0.19.0
does not have it), with that release's version and the SHA-256 of its Windows zip filled in,
and attested like the other release files. You can
[read it](https://github.com/vlastimilbures/promptmend/blob/main/scripts/install.ps1) first.
It prints each command before running it, and:

1. downloads `promptmend-<version>-windows-x64.zip` from that same Release ([the
   exe](#the-exe)) and refuses it, changing nothing, unless its SHA-256 is the one the
   release recorded in `install.ps1`. That catches a corrupted or swapped download; the hash
   ships in the same release, so to check where the files came from, verify them with
   `gh attestation verify` (see [Verify a download](#verify-a-download));
2. unpacks it into a new folder next to `%LOCALAPPDATA%\Programs\promptmend`, checks that
   every file arrived and runs the new `promptmend.exe --version` once, then swaps the
   folders: the old one is renamed away, the new one takes its name, and the old one is
   deleted (or renamed back if the swap fails; if it is interrupted, put back when possible,
   otherwise the next run keeps the `promptmend.old-…` folder and tells you). While a `promptmend.exe`
   from that folder runs (the interface, or a trigger), it stops and changes nothing;
3. adds `%LOCALAPPDATA%\Programs\promptmend` to your user PATH (once), so a new terminal
   finds `promptmend` (in Windows Terminal, only once every window was closed);
4. runs the new exe's `promptmend doctor --no-clipboard --json` and prints only its verdict
   line, which before the first [Set up](#set-up) names `promptmend setup` as the next step
   (run `promptmend doctor` for every check).

It never runs `promptmend setup` or `promptmend espanso deploy`: it only names them as the
next step. If a uv install of promptmend is still there, it warns that both are installed
and the triggers still call the uv one, and names the steps to switch to the exe by its full
path (see [Switch from a uv install](#switch-from-a-uv-install)). Rerunning the command on a
machine that has only a uv install therefore installs the exe beside it: set
`PROMPTMEND_CHANNEL=uv` (below) to keep updating the uv install instead.

The exe is not signed yet. Defender or another endpoint protection product may scan it,
which makes the first start slower, or block it. If your machine refuses it, use the uv
channel below.

To install another release, use that release's own `install.ps1`
(`…/releases/download/v<version>/install.ps1` in place of
`…/releases/latest/download/install.ps1`): the exe channel takes only the zip whose hash its
`install.ps1` holds. With `PROMPTMEND_CHANNEL=uv`, `PROMPTMEND_VERSION` picks the release
instead (0.19.0 is the oldest it accepts).

### One command with uv

Set the channel in PowerShell first and run the `irm … | iex` part in that same window:

```powershell
$env:PROMPTMEND_CHANNEL = "uv"
$env:PROMPTMEND_VERSION = "<version>"   # optional: another release than the newest
```

It then installs uv if it is missing (`winget install --id astral-sh.uv -e`, or uv's official
installer where there is no winget), installs the wheel attached to the same Release with its
`constraints.txt` and `--force` (PyPI is not used) on Python 3.13 or later (from 0.27.0 on; see
[uv on Windows](#uv-on-windows)), and runs `uv tool update-shell` and `promptmend doctor
--no-clipboard --json`, of which it prints the verdict line only. It says so when it replaces
an editable install from a checkout. While a `promptmend` from uv's tool folder runs (the
interface, or a trigger), or uv's `promptmend.exe` launcher, it stops before uv runs and
changes nothing (see [Update](#update)). A `PROMPTMEND_CHANNEL` other than `exe` or `uv` is
refused. If uv fails with `Failed to persist temporary file … Access is denied`, see
[Troubleshooting](troubleshooting.md#uv-fails-with-access-is-denied-in-its-cache)
(`$env:UV_NO_CACHE = "1"`).

### uv on Windows

```powershell
winget install --id astral-sh.uv -e
```

Close every Windows Terminal window and open a new one, so it finds `uv`, then:

```powershell
uv tool install --python ">=3.13" promptmend -c https://github.com/vlastimilbures/promptmend/releases/latest/download/constraints.txt
uv tool update-shell
```

Do the same once more, so it finds `promptmend` (see
[Espanso on Windows](#espanso-on-windows)). If uv fails with
`Failed to persist temporary file … Access is denied`, add `--no-cache` (see
[Troubleshooting](troubleshooting.md#uv-fails-with-access-is-denied-in-its-cache)).

`--python ">=3.13"` makes uv use Python 3.13 or later, one it finds or one it downloads (the
quotes keep PowerShell from reading `>` as a redirection). On Windows with Python 3.12 the
interface's background work (its checks, the update check, the setup plan) runs far slower
while it is open (#348); the interface works around it, but 3.13 does not have the problem.
uv picks the Python again on every `--force` install, so the update below passes it too, as
`install.ps1` and `install_windows.ps1` do. `promptmend doctor --json` shows the Python an
install uses (`checks.version.data.python`). From 0.27.0 on, the exe
brings its own Python 3.14, so this does not apply to it (0.26.0's exe has 3.12).

### The exe

From the release after 0.21.0 on, each GitHub Release also carries
`promptmend-<version>-windows-x64.zip`, attested like the other release files: the CLI built
with PyInstaller as a folder that brings its own Python, so it needs neither Python nor uv,
and a trigger starts one process instead of a launcher and an interpreter. On a machine whose
antivirus scans every file a process opens, it started about twice as fast as a uv install.
The one-command install above puts it in place; the coming WinGet package
(`vlastimilbures.PromptMend`) will install the same zip. It is not signed (see above).

To place it by hand instead:

1. Unzip it to `%LOCALAPPDATA%\Programs`, so the exe is
   `%LOCALAPPDATA%\Programs\promptmend\promptmend.exe`; it needs the `_internal` folder next
   to it. Deploy refuses an exe still in a temporary folder (opened straight from the zip) or
   in a folder named for its version (`promptmend-<version>-windows-x64`), since the next
   release would move it.
2. Run its `setup` from that folder (`.\promptmend.exe setup` in PowerShell), so the match
   files call that exe.

`doctor` reports an exe in `%LOCALAPPDATA%\Programs\promptmend` as the `installer` channel
and names the one-command install as its update; an exe anywhere else is the `script`
channel. Once the WinGet package is published, `winget upgrade vlastimilbures.PromptMend`
updates a WinGet install, and `doctor` names that command.

## Linux

Espanso has separate builds for X11 and Wayland (`echo $XDG_SESSION_TYPE` shows which session
you have) and calls its Wayland support experimental. Install the right one and start it as
[Espanso's Linux page](https://espanso.org/docs/install/linux/) says.

### uv (recommended)

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
uv tool install promptmend -c https://github.com/vlastimilbures/promptmend/releases/latest/download/constraints.txt
```

The clipboard needs `xclip` or `xsel` (X11) or `wl-clipboard` (Wayland). Without one, a
trigger pastes a `[promptmend: Clipboard unavailable: …]` marker instead of a rewrite.

### Homebrew

`brew install vlastimilbures/tap/promptmend` works on Linux too, as on [macOS](#macos).

## Verify a download

Each [GitHub Release](https://github.com/vlastimilbures/promptmend/releases) carries the
sdist, the wheel and `constraints.txt` (the wheel and constraints from 0.16 on),
`install.ps1` from the release after 0.19.0 and the
[Windows zip](#the-exe) from the release after 0.21.0, each with a build
provenance attestation. To check the files before installing them:

1. Download them: `gh release download v<version> -R vlastimilbures/promptmend`.
2. Verify each one: `gh attestation verify <file> -R vlastimilbures/promptmend`.
3. Install the local wheel with its constraints:

   ```bash
   uv tool install ./promptmend-<version>-py3-none-any.whl -c constraints.txt
   ```

The same wheel installs straight from the Release too:

```bash
uv tool install \
  https://github.com/vlastimilbures/promptmend/releases/download/v<version>/promptmend-<version>-py3-none-any.whl \
  -c https://github.com/vlastimilbures/promptmend/releases/download/v<version>/constraints.txt
```

## Set up

After any install, run one of these in a terminal:

- `promptmend setup` walks you through it one step at a time on a full screen
  ([Setup](interface.md#setup)): say whether you will use the cloud triggers (an OpenRouter
  key), the local ones (Ollama or LM Studio; this saves `PROMPT_LOCAL_ONLY=true`, so the
  cloud triggers refuse) or both, paste each API key those triggers need (hidden, saved in
  `secrets.toml`; the OpenRouter account needs credits), pick the default profile and paste
  or clipboard output (saved in `config.toml`), deploy the match files after seeing what
  changes (with a link to Espanso when it is not found), and run a smoke test of `improve`
  on your triggers' path against a stub on `127.0.0.1` (never a paid call, never your real
  key). It ends with what is left to do (Espanso missing or not running, or no local model
  after local, say) and how to try
  a trigger your answer leaves you (`-il-` after local, `-i-` otherwise). `promptmend setup
  --non-interactive` prints the same steps and asks nothing.
- `promptmend` opens the [full-screen interface](interface.md), which does the same through
  its tabs.

In a script, pass the key on stdin and nothing is asked:

```bash
promptmend setup --non-interactive --api-key-stdin --deploy < key.txt
promptmend setup --non-interactive --use local --output clipboard --deploy   # no key
```

PowerShell has no `<`: pipe the file instead, `Get-Content key.txt | promptmend setup
--non-interactive --api-key-stdin --deploy`.

`--use cloud|local|both` and `--output paste|clipboard` answer those steps; without them what
`config.toml` holds stays (a value set only in your shell is not written, and setup says
when one overrides it). The smoke test prints the stub's reply whatever the output, so it
never touches your clipboard. `--provider` is deprecated (0.30.0 removes it): it still saves
`PROMPT_PROVIDER`, which no trigger reads, and says so; use `--use` instead.

Without `--deploy`, the deploy stays a preview. Then copy a rough draft, type the trigger
setup names last (`-i-` for cloud or both, `-il-` for local) in any text field and wait
without typing or switching windows; with clipboard output, paste the rewrite yourself (see
[Usage](usage.md), and the [list of triggers](usage.md#triggers) for what each one does and
sends).

## Update

Update through the channel you installed with, then check the result with
`promptmend doctor`. `doctor` and the [interface](interface.md#home)'s About screen give the
command below for your channel when a newer release exists.

| Channel | Update command |
|---------|----------------|
| Homebrew | `brew update && brew upgrade promptmend` |
| One-command install (the exe, `installer` in `doctor`) | `powershell -ExecutionPolicy ByPass -c "irm https://github.com/vlastimilbures/promptmend/releases/latest/download/install.ps1 \| iex"` again; close the interface first |
| One-command install with uv | The same command again, with `PROMPTMEND_CHANNEL=uv` set and `PROMPTMEND_VERSION` unset; close the interface first. Without `PROMPTMEND_CHANNEL=uv` it now installs the exe beside the uv install (see [Switch from a uv install](#switch-from-a-uv-install)) |
| uv from PyPI | `uv tool install --force promptmend -c <latest constraints URL>` (below); on Windows `uv tool install --force --python ">=3.13" promptmend -c <latest constraints URL>` |
| uv from a Release wheel | The install command with the new version and `--force` |
| WinGet (once published) | `winget upgrade vlastimilbures.PromptMend` |
| The exe, unzipped by hand | Delete the old `%LOCALAPPDATA%\Programs\promptmend` folder and unzip the new release to the same place, or run the one-command install |
| A checkout ([below](#install-from-a-checkout)) | `git pull`, then rerun `./scripts/install_macos.sh` (`.\scripts\install_windows.ps1` on Windows) |

With uv, install the new release over the old one with its own `constraints.txt`; `--force`
makes uv replace the tool already there (`install.ps1` and the checkout install scripts pass it
too):

```bash
uv tool install --force promptmend -c https://github.com/vlastimilbures/promptmend/releases/latest/download/constraints.txt
promptmend doctor
```

On Windows, ask for Python 3.13 or later (see [uv on Windows](#uv-on-windows)):

```powershell
uv tool install --force --python ">=3.13" promptmend -c https://github.com/vlastimilbures/promptmend/releases/latest/download/constraints.txt
promptmend doctor
```

On Windows, close the interface and every running `promptmend` (a trigger still working, a
`promptmend` in another terminal) before you update a uv install, from PyPI, a Release wheel
or a checkout. uv uninstalls the old version first and only then deletes its folder, and a
running `promptmend` holds a file there (`Scripts\python.exe`), so the update stops with
`failed to remove directory …\Scripts: Access is denied` and leaves no working install:
the command and every trigger then fail with
`ModuleNotFoundError: No module named 'promptmend'`. To recover, close it and run the same
update again. The one-command install with `PROMPTMEND_CHANNEL=uv` and
`.\scripts\install_windows.ps1` check first: while a `promptmend` from uv's tool folder (or
uv's `promptmend.exe` launcher) runs, they stop and leave the install as it was, as the exe
channel does. The check is best effort and runs once, before uv starts: a trigger that starts
during the update can still break it the same way, so avoid using the triggers until it ends
(and run it again if one did). A manual `uv tool install --force` checks nothing. On Windows,
`doctor` and the About screen put "close the interface and any running promptmend, then"
before a uv or checkout update command.

The one-command install puts the newest release over the old one with the same launcher
(`%LOCALAPPDATA%\Programs\promptmend\promptmend.exe`, or uv's with `PROMPTMEND_CHANNEL=uv`),
so the match files keep working. `uv tool upgrade promptmend` does not move a uv install
made by it, since uv pins the wheel's URL: run the command again instead.

The tap's formula is updated by hand after each release, so Homebrew can trail the GitHub
Release and PyPI by a while: `doctor` may name a release that `brew upgrade` does not offer
yet.

Upgrading the CLI does not touch the match files Espanso holds. If `doctor` reports one as
`stale` (for example `prompts-template.yml: stale`), run `promptmend espanso deploy` to bring
it up to date.

On Windows, a deploy is needed after upgrading from 0.20.0 or earlier: those match files ran
the CLI through PowerShell, which fails on every trigger (#18).

## Switch channel

To move from one channel to another (say from uv to Homebrew):

1. Install through the new channel.
2. Run `promptmend espanso deploy` from the new install, so the match files call its launcher.
3. Uninstall the old one (step 4 of [Uninstall](#uninstall)).

Run from the new install, `doctor` warns while the matches still call the old launcher, or
while the old `promptmend` comes first on `PATH` (`path_shadow`).

### Switch from a uv install

A Windows install made with uv (`install.ps1` before the exe, or `uv tool install`) keeps
working next to the exe, and the triggers keep calling it until you deploy again. After the
one-command install (which prints these steps when it finds the uv install):

1. Run the exe's setup, so the match files call the exe (`promptmend.exe espanso deploy` only
   rewrites the match files):

   ```powershell
   & "$env:LOCALAPPDATA\Programs\promptmend\promptmend.exe" setup
   ```

2. `uv tool uninstall promptmend`. Until then the uv one may come first on `PATH`, which
   `doctor` reports as `path_shadow`.

Your settings, keys and usage history stay: both installs use the same folders. To keep the
uv install instead, delete `%LOCALAPPDATA%\Programs\promptmend` (and its PATH entry) and
update with `PROMPTMEND_CHANNEL=uv` set ([One command with uv](#one-command-with-uv)).

## Uninstall

Detach before you uninstall: once the CLI is gone, every trigger that calls it fails with
Espanso's rendering error.

1. `promptmend espanso detach` removes the matches that call the CLI (`prompts-llm.yml`,
   `prompts-template.yml`) and keeps `-risk-` as a static snippet (`--keep-static`, the
   default); `--remove-all` removes every file it deployed. The `.bak-…` backups are never
   deleted.
2. Check with `promptmend espanso status` that neither `prompts-llm.yml` nor
   `prompts-template.yml` is left (both should be `missing`). Detach removes only files on
   record and unedited, so:
   - if it said `Nothing to do` (the files came from an install script before 0.16, so there
     is no record), run `promptmend espanso deploy` first: it adopts unedited files any
     release wrote, after which `detach` removes them;
   - a file you edited (`modified` or `foreign`) is kept: delete it from Espanso's `match/`
     folder by hand, or remove its CLI-calling matches.

   Do not uninstall while one of these files is left.
3. Optionally, and only if you want them gone: `promptmend history reset` deletes the usage
   history, and `promptmend secrets remove OPENROUTER_API_KEY` (or `ANTHROPIC_API_KEY`,
   `OPENAI_API_KEY`) deletes a saved key. The config folder (`config.toml`, `profiles/`) and the
   data folder stay until you delete them (see
   [Files and folders](configuration.md#files-and-folders)).
4. Uninstall through the channel you installed with:
   - The Windows one-command install (the exe): close the interface, delete the
     `%LOCALAPPDATA%\Programs\promptmend` folder, and remove that folder from your user PATH
     (Settings, "Edit environment variables for your account").
   - uv, including the one-command install with `PROMPTMEND_CHANNEL=uv`: `uv tool uninstall
     promptmend`. uv stays; `winget uninstall --id astral-sh.uv -e` removes it if winget
     installed it.
   - WinGet (once published): `winget uninstall vlastimilbures.PromptMend`.
   - Homebrew: `brew uninstall promptmend`, and `brew untap vlastimilbures/tap` if nothing
     else from the tap is installed.

If the CLI is already broken or gone, install it again, then detach. Or clean up by hand:
`espanso-manifest.json` in the data folder lists each deployed file as `target` with its
`backups`. Delete the targets in Espanso's `match/` folder, restore a backup if you want your
earlier version back, and restart Espanso.

## Upgrading from older versions

### From 0.25 or earlier: settings in a .env

Releases up to 0.25.0 also read a `.env` in the config folder (and an editable install the
checkout's `.env`), and had `config migrate`, `config rollback`, `profiles migrate` and the
`prompt-workflow` alias. All of that is gone (#275): only the `.env` that `PROMPTMEND_ENV`
names is read.

Before you upgrade, while 0.25.0 is still installed:

1. Its `config migrate` moves the `.env` in use into `config.toml` and the secrets file,
   after a preview.
2. From a checkout install (one made with the install scripts), `profiles migrate --checkout
   PATH` copies the profiles you added or edited there into your profile folder.

Already upgraded? Your settings are not lost: the `.env` is still there, in the config folder or
the checkout, but it is ignored and nothing reports it. To take its settings over, see
[Settings in a .env](configuration.md#settings-in-a-env).
Copy a profile you edited in a checkout into the profile folder by hand
([Profiles](profiles.md)).

Leaving a checkout install for a release: run `promptmend espanso deploy` from the release, so
the triggers call it, and if `promptmend` on `PATH` is still the checkout's (`doctor` warns in
`path_shadow`), run `deactivate` (its `.venv` is active) or take it off `PATH`.

### From 0.25 or earlier: a linked Espanso folder

A linked Espanso folder (say, `~/.config/espanso` linked from a dotfiles repository) is now
compared as the folder it points to, as a deploy records it. Through such a link, 0.25.0 and
earlier called a file you edited after a deploy `foreign` instead of `modified`.

### From before 0.23.0: Windows

- Triggers stopped working after closing the interface or the terminal: releases before
  0.23.0 restarted Espanso inside the terminal, so closing it stopped Espanso. Start Espanso
  from the Start menu once; since 0.23.0 a restart from PromptMend runs in a hidden console
  of its own.
- Every trigger pastes `[Espanso]: An error occurred during rendering`: match files deployed
  by 0.20.0 or earlier (#18), or a trigger of your own copied from one, run the CLI through
  PowerShell, which fails on every trigger. Run `promptmend espanso deploy`, and give your
  own triggers the `type: script` shape (see [Your own triggers](usage.md#your-own-triggers)).

### From 0.18 or earlier: the rename

Up to 0.18.0 the package was `espanso-prompt-rewriter` and the command `prompt-workflow`; both
are now `promptmend`. Switch over once:

```bash
uv tool uninstall espanso-prompt-rewriter   # the triggers stop working until the deploy
uv tool install promptmend -c https://github.com/vlastimilbures/promptmend/releases/latest/download/constraints.txt
promptmend espanso deploy                   # the matches now call promptmend
promptmend doctor
```

The deploy counts the match files an earlier release wrote (stamped `# prompt-workflow …`) as
its own and `stale`, so it replaces them without asking. Other changes a script may notice:

- the error and note marker is `[promptmend: …]` (was `[prompt-workflow: …]`);
- the match labels in Espanso's search bar start with `PromptMend:`;
- the Python package is `promptmend`;
- OpenRouter sees the `X-Title: promptmend` header.

Those releases kept your settings in `~/.config/prompt-workflow/` and the usage history and
deploy manifest in `~/.local/share/prompt-workflow/` (`%APPDATA%\prompt-workflow\` and
`%LOCALAPPDATA%\prompt-workflow\` on Windows). Releases 0.19 to 0.25 renamed them to
`promptmend` on the first management command; this one no longer looks for them, so rename
them by hand if they are still there.

### From before 0.9: base.yml

Versions before 0.9 deployed `-p-` as `match/base.yml`, the file Espanso creates for your own
snippets.

- If Espanso's `match/base.yml` still holds the `-p-` template those versions installed
  there, delete it by hand (deploy no longer does), or `-p-` is defined twice.
- A `base.yml.bak-…` file in Espanso's `match` folder is the copy the installer backed up
  when it replaced it with `prompts-template.yml`. Older installers overwrote `base.yml`
  without a backup, so snippets you kept there before first installing can only come from
  your own backups.

## Install from a checkout

To run your own checkout from Espanso (for development), see
[CONTRIBUTING.md, "Set up"](../CONTRIBUTING.md#set-up). It installs the checkout as an
editable tool, so a `git pull` changes the triggers at once.

## See also

- [Usage](usage.md): the triggers and what they paste
- [Configuration](configuration.md): settings, keys and folders
- [Troubleshooting](troubleshooting.md): when `doctor` reports a problem
