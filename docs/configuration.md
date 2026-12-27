# Configuration

This page covers where PromptMend keeps its settings, keys and data, how to change them, and
what every setting does. You need it to change a model or provider, set your persona, switch
to clipboard output or local-only mode, or find a file. The settings reference at the end is
the one complete list.

## Start here

Most people change only these. Everything else has a working default.

| What | How | Does |
|------|-----|------|
| An API key | `promptmend secrets set OPENROUTER_API_KEY` | The key the cloud triggers need, kept in `secrets.toml` ([API keys](#api-keys), [OpenRouter](#openrouter)) |
| Your persona | `promptmend config set PROMPT_PERSONA "I am …"` | Your role, which the `default` profile's rewrite opens with unless the draft names another ([Persona](profiles.md#persona)) |
| Paste or clipboard | `promptmend config set PROMPT_OUTPUT clipboard` | Puts the rewrite on the clipboard instead of pasting it ([General](#general)) |
| Local only | `promptmend config set PROMPT_LOCAL_ONLY true` | Refuses every provider that can send the draft off this machine ([Privacy and gate](#privacy-and-gate)) |
| The model | `promptmend config set OPENROUTER_MODEL <slug>` | The model `-i-` runs on OpenRouter ([OpenRouter](#openrouter)) |

## Contents

- [Start here](#start-here)
- [Where settings live](#where-settings-live)
- [Files and folders](#files-and-folders)
- [Change a setting](#change-a-setting)
- [API keys](#api-keys)
- [Settings in a .env](#settings-in-a-env)
- [Value syntax](#value-syntax)
- [Proxies](#proxies)
- [Certificates](#certificates)
- [Settings reference](#settings-reference)
- [Ollama context window](#ollama-context-window)
- [Renamed settings](#renamed-settings)

## Where settings live

Every setting is named like an environment variable (`OPENROUTER_MODEL`, `PROMPT_PERSONA`).
Espanso starts the CLI without your shell's environment, so the CLI reads its settings from
files:

- `config.toml` in the [config folder](#files-and-folders), and the API keys in
  `secrets.toml` next to it.
- Or, when `PROMPTMEND_ENV` names a `.env`, that file alone: no `config.toml` or
  `secrets.toml` (legacy mode, see [Settings in a .env](#settings-in-a-env)).

No other `.env` is read: not one in the config folder, and not a checkout's.

Order of precedence, lowest first: built-in default < `config.toml` (or the `PROMPTMEND_ENV`
file) < `secrets.toml` < real environment variable < a trigger's own options.

A variable set but empty in the environment counts as set: `OPENROUTER_API_KEY=` there wins
over the key in `secrets.toml`, so no key is sent. A key of only spaces counts as empty. The
trigger's marker, `promptmend doctor`, `promptmend secrets status`, setup and the interface
then say that the variable is empty and overrides the saved key; unset it where Espanso starts.

On Windows a variable reaches the triggers when it is saved in your user or system environment
variables. One set only in a terminal does not, even when PromptMend restarts Espanso from
that terminal, unless you start Espanso from that terminal yourself.

The CLI never reads a settings file from the current directory, so running it inside some
other project cannot change its endpoint or switch off the gate. Only the settings in the
[reference](#settings-reference) are read; anything else in a file (such as `HTTPS_PROXY` or
`SSL_CERT_FILE`) is ignored.

## Files and folders

| What | macOS and Linux | Windows |
|------|-----------------|---------|
| Config folder | `~/.config/promptmend/` (`$XDG_CONFIG_HOME/promptmend/` when set) | `%APPDATA%\promptmend\` |
| Data folder | `~/.local/share/promptmend/` (`$XDG_DATA_HOME/promptmend/` when set) | `%LOCALAPPDATA%\promptmend\` |
| `config.toml` | config folder | config folder |
| `secrets.toml` | config folder, mode 600 | config folder, readable by your account alone |
| `profiles/<name>.md` | config folder | config folder |
| `history.sqlite3`, `history.spool.<id>.json`, `history.lost.<id>.<n>.drop` | data folder | data folder |
| `espanso-manifest.json` | data folder | data folder |
| `update-check.json` | data folder (the [update check](privacy.md#update-check)'s last answer) | data folder |

You may also find these files, which a killed process or an earlier release can leave behind.
Each is safe to leave:

| File | Folder | What it is, and when it goes |
|------|--------|------------------------------|
| `history.spool.<id>.tmp` | data | A history write killed before it put the file in place. `stats`, `history last`, `history export`, `history prune` and `doctor` delete one older than a minute, `promptmend history reset` every one. The `history.lost.<pid>.tmp` and `history.spool.<pid>.tmp` of 0.27.0 and earlier go the same way. |
| `history.spool` | data | The waiting records of 0.27.0 and earlier, all in one file. The next recorded run stores them and deletes it. |
| `history.lost` | data | The lost writes 0.27.0 and earlier counted. doctor still adds them to its count; `promptmend history reset` deletes the file. |
| `history.lost.lock`, `history.lost.lock.<32 hex digits>.stale` | data | Locks 0.27.0 or earlier left when it was killed. Nothing uses them now; `promptmend history reset` deletes them. |
| `.config.toml.<random>.tmp`, `.secrets.toml.<random>.tmp` | config | A save killed before it put the file in place, at least as private as the file it was to replace. Nothing deletes it: the `secrets.toml` one can hold your keys, so delete it yourself. |

`secrets.toml` has no lock file: a save checks that the file has not changed since it read it
and otherwise writes nothing.

On Windows `XDG_CONFIG_HOME` and `XDG_DATA_HOME` are ignored. `config.toml` holds plain TOML
with the same names (`OPENROUTER_MODEL = "…"`, `OLLAMA_THINK = true`) and a `config_version`;
it never holds a key. A `config.toml` kept as a symlink (into a dotfiles repo, say) stays one:
saving writes the file it points to, and so does a symlinked `secrets.toml`. While the file a
`config.toml` link points to is missing, or the folder when the config folder or one above it
is the link (the dotfiles folder was moved or is not mounted), the triggers send nothing and
say so, since your `PROMPT_LOCAL_ONLY` and gate patterns cannot be read. Saving a setting
creates a missing file again, with that setting alone, and warns that the earlier ones are not
in it. The triggers also stop when your account has no access to the config folder or to one
above it, even if nothing is saved there. A `secrets.toml` link without its file only means
that no key is saved. Keep `secrets.toml` out of any repo you push.

## Change a setting

Use the commands, or the [Settings tab](interface.md#settings-tab) of the interface, a list
to switch, pick and edit each setting, or put it back to its default:

```bash
promptmend config show                       # every setting, its value and its source
promptmend config get OPENROUTER_MODEL       # one value
promptmend config set OPENROUTER_MODEL google/gemini-3.5-flash-lite
promptmend config unset OPENROUTER_MODEL     # back to the default
promptmend config validate                   # check everything as a trigger reads it
```

`config set` checks the value as the CLI reads it before saving it in `config.toml`, and
refuses a key name or a value that looks like a key. A change applies to the next trigger,
with no redeploy.

In legacy mode, with `PROMPTMEND_ENV` set, that `.env` stays the only settings file:
`config set`, `config unset` and `secrets set|remove` refuse to write. Edit the file itself.

## API keys

Keys (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) live in `secrets.toml`,
never in `config.toml`. They are never an argument on the command line:

```bash
promptmend secrets set OPENROUTER_API_KEY            # hidden prompt
promptmend secrets set OPENROUTER_API_KEY --stdin < key.txt
promptmend secrets status                            # set or not set, and where from
promptmend secrets remove OPENROUTER_API_KEY
```

In PowerShell, which has no `<`: `Get-Content key.txt | promptmend secrets set
OPENROUTER_API_KEY --stdin`.

A key saved by hand in `config.toml` still works, but `config validate` and `doctor` report
it and nothing more is saved there until it is gone: remove it with
`promptmend config unset OPENROUTER_API_KEY` (it is not shown or moved) and save it again
with `promptmend secrets set OPENROUTER_API_KEY`.

A save or removal refuses to write when the secrets file changed between its read and its
write, as when the interface and `secrets set` save two keys at the same moment: it says that
nothing was written, and the key the other save wrote stays. Run it again.

`secrets.toml`, the secrets file, is a private plaintext file: the keys in it are not
encrypted. What keeps other accounts out is its file permissions: mode 600 on macOS and Linux,
and on Windows an access list that grants your account alone (no SYSTEM, no Administrators,
nothing inherited). Anyone who can read the file as you, an administrator or root, or a
backup of it, can read the keys.
A keychain or Windows Credential Manager is not supported. Keys are never logged, never shown
in a traceback, and sent only as the authentication header of their own provider.

`promptmend doctor` and `config validate` warn when the file has been opened up since it was
written: on macOS and Linux a mode that lets the group or others read or write it (fix with
`chmod 600`), on Windows an access-list entry or an owner other than your account, SYSTEM and
Administrators (those two may hold access, as they do across your profile folder). On Windows,
save a key again with `promptmend secrets set OPENROUTER_API_KEY` (any key): every save rewrites
the whole file with an access list for your account alone.

## Settings in a .env

A `.env` is read only when `PROMPTMEND_ENV` names it (for GUI apps, set it in Espanso's
environment, since Espanso does not inherit your shell). Earlier releases also read a `.env`
in the config folder, and an editable install the checkout's; those are ignored without a
message (#275). If you still have one:

- Save its settings again with `promptmend config set NAME VALUE` for each one and
  `promptmend secrets set NAME` for each API key, then remove the file.
- Or keep using it as it is: set `PROMPTMEND_ENV` to its path.

While the file `PROMPTMEND_ENV` names is missing (moved, on a drive that is not mounted, a typing
mistake in the path) or cannot be read (no access, or the path is a folder), the triggers send
nothing and say so, since your `PROMPT_LOCAL_ONLY` and gate patterns cannot be read. Correct the
file or the path. Or remove the variable where Espanso gets it (on macOS
`launchctl unsetenv PROMPTMEND_ENV` and whatever sets it at login, on Windows your user
environment variables, on Linux whatever sets it for your session, such as a file in
`~/.config/environment.d/`, then log in again) and restart Espanso, from a new terminal if you
use one, since an open one keeps the old value: the triggers then use `config.toml` and
`secrets.toml`, or the defaults where nothing is saved, so set `PROMPT_LOCAL_ONLY` again if you
use it. An empty `PROMPTMEND_ENV` counts as not set.

The repository's `.env.example` sets only the key and the persona and shows every other
setting commented out with its default, so later default changes still reach you.

## Value syntax

- Values may be quoted, and an unquoted value may be followed by a ` # comment`.
- Quote a value that itself contains ` #`. For `PROMPT_EXTRA_PATTERNS` and `PROMPT_PERSONA`,
  where `#` may be part of the text, `config validate` and `doctor` report a value cut at
  ` #`. A cut `PROMPT_EXTRA_PATTERNS` also
  stops every rewrite trigger with a marker (`-p-` still pastes the persona), so the gate never
  runs on part of your patterns.
- A `.env` must be UTF-8 (a byte order mark is fine); any other encoding is an error.
- Booleans are `true` or `false`. Timeouts and token caps are numbers above 0. Temperature may
  be 0, or empty to send none.
- Every `*_BASE_URL` must be an `http://` or `https://` URL with a host and, if it has one,
  a port from 0 to 65535. A malformed one, such as `http://[::1` (no closing bracket) or
  `http://127.0.0.1:99999`, is an error when the settings load: every rewrite trigger, even
  one for another provider, stops with a marker until it is fixed (`-p-` still pastes the
  persona), and `promptmend config validate` names the setting.
- Anything else is reported inline rather than silently ignored. An error repeats the bad
  value only when it is short, does not look like a key and matches none of your
  `PROMPT_EXTRA_PATTERNS`; it never repeats a `*_BASE_URL` (it may hold a password) or a
  `PROMPT_EXTRA_PATTERNS` value.

## Proxies

Cloud calls use the system proxy (macOS System Settings, Windows Internet Options) or the
`HTTP_PROXY`, `HTTPS_PROXY` and `ALL_PROXY` environment variables. Since Espanso starts the CLI
without your shell's environment, set such variables for GUI apps (`launchctl setenv` on macOS,
user environment variables on Windows) rather than in a shell profile.

A proxy must be an `http://` or `https://` address. SOCKS (`socks5://…`) is not supported, and
one such variable stops every cloud call with a marker, even next to a valid `HTTPS_PROXY`:
unset it where Espanso starts. `NO_PROXY` takes hosts separated by commas; write an IPv6 address
without brackets (`::1`).

A base URL on this machine (`localhost`, `127.0.0.0/8`, `::1`) is always reached directly,
never through a proxy. A proxy that inspects TLS sees the whole request, the key header
included (see [Privacy](privacy.md#what-is-sent-and-to-whom)).

## Certificates

An `https://` call (a cloud provider, the daily update check) checks the server's certificate
against the operating system's trust store: the macOS keychain, the Windows certificate store,
or on Linux the CA files at OpenSSL's default paths. A company that inspects HTTPS installs its
root there, so such a network usually needs no setting.

To trust a specific CA bundle instead, set `SSL_CERT_FILE` (a PEM file) or `SSL_CERT_DIR` (a
folder of certificates) as an environment variable where Espanso sees it, as for
[Proxies](#proxies); a settings file cannot set them. Either one replaces the trust store for
every https call; an `SSL_CERT_FILE` that is missing or not a CA bundle stops those calls with a
marker that names the variable. A plain `http://` call, as to a local server, ignores both. If
the trust store cannot be used on a system, calls are checked against the CA bundle that ships
with httpx (certifi), as earlier releases always did. `promptmend doctor` shows which one
applies (`tls`), and warns when either variable names a file or folder that is not there.

An `https://` proxy URL is the exception: the proxy's own certificate is checked by httpcore
(httpx's connection layer) with `ssl.create_default_context()` plus certifi's bundle, so
against certifi's roots and Python's default CA locations, not the operating system's trust
store. A proxy given as `http://` (the usual case)
has no certificate of its own; the server's certificate behind it is checked as above.

## Settings reference

### General

| Setting | Default | Purpose |
|---------|---------|---------|
| `PROMPT_PROVIDER` | `openrouter` | Provider when `--provider` is not given: a bare `promptmend improve` on the standard tier and the interface's Try tab. The triggers name their own provider (`-ip-` runs on `PROMPT_PRO_PROVIDER`), so it does not change them |
| `PROMPT_PROFILE` | `default` | Profile when `--profile` is not given (`-i-`, `-iok-`, `-ic-`, `-io-`, and `-if-` on a non-pro model) |
| `PROMPT_LOCAL_PROFILE` | `general` | Profile for an Ollama or LM Studio call that gives no `--profile`: `-il-`, `-ilm-`, a bare `promptmend improve --provider ollama` and the Try tab on a local provider. It goes by the provider alone, so an Ollama `cloud` model or a server on another computer uses it too. Empty = `PROMPT_PROFILE`. An `-il-` or `-ilm-` deployed by an earlier release still passes `--profile general`, which wins until you redeploy. Setup's answer local sets it |
| `PROMPT_PERSONA` | *(empty)* | Your first-person role, see [Persona](profiles.md#persona) |
| `PROMPT_PROFILE_OVERRIDES` | *(empty)* | Comma-separated built-in profiles (`default`, `general`) your own same-named file replaces, see [Profiles](profiles.md#replacing-a-built-in) |
| `PROMPT_OUTPUT` | `paste` | `clipboard` puts the rewrite on the clipboard instead of pasting it, see [clipboard output](usage.md#output-paste-or-clipboard) |
| `PROMPT_TIMEOUT_SECONDS` | `30` | Time limit for one call, retry included |
| `PROMPT_TEMPERATURE` | `0.2` | For OpenRouter, Ollama and LM Studio; Anthropic and OpenAI use `ANTHROPIC_TEMPERATURE` and `OPENAI_TEMPERATURE` instead. Kept low so fixed template wording survives; empty (`PROMPT_TEMPERATURE=`, or `config set PROMPT_TEMPERATURE ""`) sends no temperature, for models that reject it, while unset keeps `0.2` |

### OpenRouter

| Setting | Default | Purpose |
|---------|---------|---------|
| `OPENROUTER_API_KEY` | — | Required for OpenRouter |
| `OPENROUTER_MODEL` | `google/gemini-3.5-flash-lite` | Model for `-i-`, `-iok-` and the bare CLI's standard tier (see the [benchmark](benchmark.md)). The model alone: an endpoint goes in `OPENROUTER_ENDPOINT`, and `model@endpoint` is refused |
| `OPENROUTER_ENDPOINT` | `google-ai-studio/flex` | Pin a serving endpoint; empty = OpenRouter's own routing |
| `OPENROUTER_REASONING_EFFORT` | `minimal` | `none`…`high`; empty omits it (models without the control) |
| `OPENROUTER_ALLOW_FALLBACKS` | `true` | `false` makes the pin binding |
| `OPENROUTER_DATA_COLLECTION` | *(empty)* | `deny` routes every OpenRouter call (both tiers) only to endpoints that do not store or train on requests; `allow` permits them; empty sends nothing, so your OpenRouter account setting applies. See [Privacy](privacy.md#data-collection-preference) |
| `OPENROUTER_MAX_TOKENS` | `6000` | Output cap (cost control), for both tiers unless `OPENROUTER_PRO_MAX_TOKENS` is set. Only the tokens a reply uses are billed, but OpenRouter checks the whole cap against your credit first (see [HTTP 402](troubleshooting.md#provider-errors)). Lower it for a model that allows less output |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | API endpoint; must be `https://` |

### Pro tier

Used by `-ip-`, `-if-` and `--tier pro`. A tier is a preset: the provider, model, reasoning
effort, output cap, time limit and profile a call runs with. `PROMPT_PRO_PROVIDER` picks the
provider of a pro call that names none (`-ip-`, `promptmend improve --tier pro`); a call that
names one runs that provider's pro tier (`-if-` names OpenRouter, since its model list is
OpenRouter's). On OpenRouter the pro tier has its own model, endpoint pin, effort and output
cap (the `OPENROUTER_PRO_*` rows). On Anthropic and OpenAI it keeps that provider's own model,
effort and cap ([Anthropic](#anthropic), [OpenAI](#openai): `OPENAI_MODEL` is already the pro
model). Every provider takes the two `PROMPT_PRO_*` rows below. Ollama and LM Studio have no
pro tier. On Anthropic the pro tier sends `PROMPT_PRO_PROFILE` (empty: `PROMPT_PROFILE`, the
`default` profile) as everywhere; that combination was scored only in
[trials outside the provider](benchmark.md#claude-models-indicative-prompt-of-v0190). With
every setting left as shipped, the pro tier runs exactly as before this choice existed: OpenRouter,
`openai/gpt-6-luna` on the `openai` endpoint at effort `low`.

| Setting | Default | Purpose |
|---------|---------|---------|
| `PROMPT_PRO_PROVIDER` | `openrouter` | Which API a pro call that names no provider calls: `openrouter`, `anthropic` or `openai`; empty = `openrouter`. For `-ip-` it applies once the current match file is deployed (`promptmend doctor` warns while an older one still names OpenRouter). It sends the draft to that provider, [gated](privacy.md#the-data-protection-gate), and needs its key; `PROMPT_LOCAL_ONLY=true` refuses each of them |
| `OPENROUTER_PRO_MODEL` | `openai/gpt-6-luna` | Model for the pro tier on OpenRouter, without an endpoint as above (`OPENROUTER_PRO_ENDPOINT`) |
| `OPENROUTER_PRO_ENDPOINT` | `openai` | Endpoint pin for the pro tier on OpenRouter |
| `OPENROUTER_PRO_REASONING_EFFORT` | `low` | Reasoning effort for the pro tier on OpenRouter |
| `OPENROUTER_PRO_MAX_TOKENS` | *(empty)* | Output cap for the pro tier on OpenRouter, whose reasoning counts against it; empty = `OPENROUTER_MAX_TOKENS` |
| `PROMPT_PRO_TIMEOUT_SECONDS` | `45` | Time limit for one pro-tier call, retry included, on any provider. A very long reply can reach it before the output cap; raise it if that happens |
| `PROMPT_PRO_PROFILE` | *(empty)* | Profile for the pro tier when it runs its own model (not one picked in `-if-`); empty = `PROMPT_PROFILE` |

### Anthropic

| Setting | Default | Purpose |
|---------|---------|---------|
| `ANTHROPIC_API_KEY` | — | Required for Anthropic |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-6` | Model (Claude Sonnet 5.6); `claude-sonnet-5-5` keeps Claude Sonnet 5.5. Why this one, and why not Claude Haiku 5.5: [Model benchmark](benchmark.md#claude-models-indicative-prompt-of-v0190) |
| `ANTHROPIC_MAX_TOKENS` | `8000` | Output cap. Current Claude models think before they answer, and that thinking counts against the cap although its text is never shown, so the cap leaves room for both. Thinking is billed as output: the most one call can cost in output rose from 2,400 to 8,000 tokens (about $0.024 to $0.08 at Claude Sonnet 5.6's $10 per million output tokens), and a long reply may now end on the time-limit marker rather than the output-limit one |
| `ANTHROPIC_REASONING_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh` or `max`, sent as `output_config.effort`: how much Claude thinks before it writes the rewrite. Claude Sonnet 5.6 rejects `thinking: disabled`; `low` is the low-latency setting this provider uses, with short or no thinking on a simple draft. Never sent to a model without an effort control: Claude Sonnet 4.5, Haiku 4.5, Opus 4.1, Opus 4, Sonnet 4 and every Claude 3 or 2 model (ids starting `claude-sonnet-4-5`, `claude-haiku-4-5`, `claude-opus-4-1`, `claude-opus-4-0`, `claude-opus-4-2025`, `claude-sonnet-4-0`, `claude-sonnet-4-2025`, `claude-3`, `claude-2`). A level the model does not take (`xhigh` on a 4.6 model, `xhigh` or `max` on Opus 4.5) is sent as set and comes back as HTTP 400. Empty omits it. `--effort` does not set it |
| `ANTHROPIC_TEMPERATURE` | *(empty)* | Sampling temperature for Anthropic; empty sends none, since current Claude models (Opus 4.7, Sonnet 5 and later) return HTTP 400 for a temperature (most for any value, the rest for any but the default). A set value is sent as is, so set it only for a model that accepts one |
| `ANTHROPIC_BASE_URL` | `https://api.anthropic.com` | API endpoint; must be `https://` |

### OpenAI

OpenAI's own API, called directly (the commented-out `-io-` trigger, `--provider openai`).

| Setting | Default | Purpose |
|---------|---------|---------|
| `OPENAI_API_KEY` | — | Required for OpenAI |
| `OPENAI_MODEL` | `gpt-6-luna` | Model; the pro tier's model, benchmarked at effort `low` (see the [benchmark](benchmark.md)) |
| `OPENAI_REASONING_EFFORT` | `low` | `none`…`high`, sent as `reasoning_effort` (each model accepts only some of them; OpenAI's `xhigh` and `max` are not offered, being too slow for a trigger); `--effort` sets it for one call. Empty omits it, for a model without a reasoning control, which rejects the field |
| `OPENAI_MAX_TOKENS` | `6000` | Output cap, sent as `max_completion_tokens` (OpenAI's reasoning models reject `max_tokens`); the reasoning counts against it. Lower it for a model that allows less output |
| `OPENAI_TEMPERATURE` | *(empty)* | Sampling temperature for OpenAI; empty sends none, since OpenAI's reasoning models return HTTP 400 for any temperature but the default. A set value is sent as is, so set it only for a model that accepts one |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | API endpoint; must be `https://` |

### Ollama

| Setting | Default | Purpose |
|---------|---------|---------|
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Server address |
| `OLLAMA_MODEL` | `qwen3:8b` | Model; a `cloud`-tagged model counts as a cloud call |
| `OLLAMA_THINK` | `false` | Keep reasoning off for thinking models |
| `OLLAMA_NUM_CTX` | *(empty)* | Context window in tokens, sent as `options.num_ctx`; empty sends nothing, so Ollama's own applies. See [below](#ollama-context-window) |

### LM Studio

| Setting | Default | Purpose |
|---------|---------|---------|
| `LMSTUDIO_BASE_URL` | `http://127.0.0.1:1234/v1` | Server address |
| `LMSTUDIO_MODEL` | `local-model` | Model |

Both defaults name `127.0.0.1`, the address Ollama and LM Studio listen on by default.
`localhost` works too, but Windows tries it as `::1` first and waits about 2 s for that
refused connect on every call, so on Windows `promptmend doctor` (`local_servers`) names a
`localhost` URL and where to change it: for a saved setting the command, such as
`promptmend config set OLLAMA_BASE_URL http://127.0.0.1:11434`; for one set in the environment
or in the `.env` that `PROMPTMEND_ENV` names, that place. A server that listens on `::1`
only needs its URL set to `http://[::1]:<port>`.

### Privacy and gate

See [Privacy](privacy.md) for what each one changes.

| Setting | Default | Purpose |
|---------|---------|---------|
| `PROMPT_LOCAL_ONLY` | `false` | `true` refuses every provider that can send the draft off this machine. Setup's answer local sets it; cloud or both remove it |
| `PROMPT_GATE_LOCAL` | `false` | `true` runs the gate for Ollama / LM Studio on `localhost` too (a local relay to a cloud API, or an `ollama cp` alias of a cloud model) |
| `PROMPT_EXTRA_PATTERNS` | *(empty)* | Your own `;`-separated regexes for the gate |
| `PROMPT_GATE_PACKS` | `vn` | Comma-separated pattern packs the gate also scans with (`vn`: Vietnamese ID numbers and labels); empty turns them off and weakens the gate |
| `PROMPT_GATE_OVERRIDE` | `false` | `true` lets flagged drafts reach cloud providers |

### Usage history

| Setting | Default | Purpose |
|---------|---------|---------|
| `PROMPT_HISTORY` | `true` | Keep a local [usage history](privacy.md#usage-history) (metadata only); `false` keeps none |
| `PROMPT_HISTORY_RETENTION_DAYS` | `365` | Days a record is kept before pruning (1 to 36500) |

### Interface

| Setting | Default | Purpose |
|---------|---------|---------|
| `PROMPT_UPDATE_CHECK` | `true` | `doctor` and the interface's Home ask pypi.org, once a day, whether a newer release exists ([privacy](privacy.md#update-check)); `false` makes no request |

### Files

Read from the real environment only, never from a file.

| Setting | Default | Purpose |
|---------|---------|---------|
| `PROMPTMEND_ENV` | *(unset)* | Path of the `.env` to load, alone: no `config.toml` or `secrets.toml`. The triggers stop while that file is missing or cannot be read. Set it for GUI apps, since Espanso does not inherit your shell |

## Ollama context window

The context window must hold the profile, the draft and the reply. Ollama's default window
depends on its version, the model and the available memory, and can be as small as 4,096
tokens. The `default` profile alone takes about 4,000 tokens; `general`, which the local
triggers use by default, about 300.

A draft that does not fit gives `[promptmend: Ollama: the draft does not fit the model's
context window; raise OLLAMA_NUM_CTX]`. A reply that fills the window ends there, with the
output-limit note after it. In both cases set `OLLAMA_NUM_CTX` to a larger value the model
supports, such as `promptmend config set OLLAMA_NUM_CTX 16384`. A larger window uses more
memory, and changing it reloads the model. It applies to models that Ollama runs itself; a
cloud-tagged model uses its own context.

PromptMend asks for this with `truncate: false` and `shift: false`:

- Ollama before 0.12.6 ignores both and still drops the start of a long prompt, the
  instructions first, without an error. Update Ollama if rewrites ignore the template.
- Ollama 0.30.0 to 0.40.16 reloads the model when another app used it without `shift: false`
  in between, so the first rewrite after that is slower.

For LM Studio, set the context length when loading the model. Its API has no documented field
that makes a too-long prompt fail, so PromptMend cannot tell when LM Studio shortens one.

## Renamed settings

Four settings have new names from 0.28.0 on. The old names still work until 0.30.0.

| Old name | New name | Works until |
|----------|----------|-------------|
| `OPENROUTER_PROVIDER` | `OPENROUTER_ENDPOINT` | 0.30.0 |
| `OPENROUTER_PRO_PROVIDER` | `OPENROUTER_PRO_ENDPOINT` | 0.30.0 |
| `ANTHROPIC_EFFORT` | `ANTHROPIC_REASONING_EFFORT` | 0.30.0 |
| `ALLOW_CLOUD_OVERRIDE` | `PROMPT_GATE_OVERRIDE` | 0.30.0 |

What to do:

- **In `config.toml`:** nothing. The next save of the file (by `promptmend config set`, setup
  or the interface) rewrites an old name to the new one. `promptmend config set` with an old
  name saves the new one, and `promptmend config unset` with either name removes both. An old
  name whose value is of the wrong type (a list, a section) goes when that setting is saved.
- **In a `.env` or a shell profile:** rename it yourself before 0.30.0.

How an old name is read until then:

- `config validate`, `config show`, `doctor` and the interface show a warning that gives the
  new name. Other commands say nothing, and a trigger takes the old name silently.
- When both names are in the same place, the new one wins there, even when its value is empty
  or invalid (which is reported).
- Between places the usual order holds: an old name in the environment still outranks a new
  name in `config.toml`. `config set` warns when that happens.

From 0.30.0 an old name in `config.toml` is reported as a name that is no setting and is not
applied. One in a `.env` or the environment is ignored without a message, so the setting falls
back to a lower layer or its default. For `ALLOW_CLOUD_OVERRIDE` that means the gate stays
closed.

## See also

- [Profiles](profiles.md): your persona and your own profiles
- [Privacy](privacy.md): what the gate settings change
- [Commands](commands.md): every `config` and `secrets` option
