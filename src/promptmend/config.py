from __future__ import annotations

import os
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import Field, dataclass, field, fields, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

from . import config_files
from .config_files import CONFIG_VERSION, VERSION_KEY, ConfigFileError, SecretStoreError
from .env_file import _read_env_file
from .parsers import (
    DEFAULT_PRO_PROVIDER,
    EFFORTS,
    PASTE,
    _anthropic_effort,
    _base_url,
    _bool,
    _builtin_profiles,
    _data_collection,
    _effort,
    _gate_packs,
    _optional_positive_int,
    _output,
    _positive_float,
    _positive_int,
    _pro_provider,
    _regexes,
    _retention_days,
    _temperature,
)
from .paths import env_file_override, settings_file, user_config_dir
from .providers.registry import PROVIDERS
from .redaction import compile_extra, safe_repr, set_user_patterns

_EXTRA = "PROMPT_EXTRA_PATTERNS"

# Renamed settings (#403), old name -> new name: the only place src/ spells an old name. Every
# layer that takes settings by name (config.toml, the legacy .env, the real environment) also
# reads the old one, as the new name's value in that layer; when both are in one layer the new
# name wins there. Between layers the usual order holds. A trigger takes an old name silently;
# repair mode reports each one (alias_finding()), as a warning, never a failure. No old name is
# in env_names(), and any save of config.toml writes the new name (config_store). Removed in
# ALIASES_REMOVED_IN, no sooner than 30 days after 0.28.0 (CONTRIBUTING.md, "Compatibility
# paths"); after that an old name is a leftover that is not applied.
ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "OPENROUTER_PROVIDER": "OPENROUTER_ENDPOINT",
        "OPENROUTER_PRO_PROVIDER": "OPENROUTER_PRO_ENDPOINT",
        "ANTHROPIC_EFFORT": "ANTHROPIC_REASONING_EFFORT",
        "ALLOW_CLOUD_OVERRIDE": "PROMPT_GATE_OVERRIDE",
    }
)
ALIASES_REMOVED_IN = "0.30.0"


def former_names(name: str) -> tuple[str, ...]:
    """The old names (ALIASES) of setting ``name``; empty for most."""
    return tuple(old for old, new in ALIASES.items() if new == name)


def fold_aliases[T](
    values: Mapping[str, T], present: Collection[str] | None = None
) -> tuple[dict[str, T], dict[str, str]]:
    """``values`` (one layer's, by name) with each old name's value under its new name, unless
    the new name is there too (it wins), and no old name left; and, for each value taken from
    an old name, the new name -> the old one (the name a rejected value is reported under).
    ``present`` (default: the keys of ``values``) are the names the layer holds at all, a
    rejected value's included: a new name there, valid or not, always drops its old one, so
    a broken PROMPT_GATE_OVERRIDE never lets an old ALLOW_CLOUD_OVERRIDE apply."""
    present = values.keys() if present is None else present
    folded = {k: v for k, v in values.items() if k not in ALIASES}
    spelled = {}
    for old, new in ALIASES.items():
        if old in values and new not in present:
            folded[new] = values[old]
            spelled[new] = old
    return folded, spelled


def alias_finding(old: str, where: str, *, both: bool) -> str:
    """Repair mode's warning about the old name ``old`` found ``where`` ("in config.toml",
    "in the environment"); ``both``: the new name is set there too, so the old one is
    ignored there. Names only, never a value."""
    new = ALIASES[old]
    if both:
        return (
            f"{old} {where} is now {new}, which is set there too, so {old} is ignored there; "
            f"remove {old}"
        )
    return f"{old} {where} is now {new}; the old name works until {ALIASES_REMOVED_IN}"


def secret_in_settings_file(key: str, file: str) -> str:
    """What to do about secret ``key`` found in config.toml (``file``, its name): the one
    wording for repair mode's finding and config_store.save_settings()'s refusal, naming the
    command that clears it and the one that saves the key properly (#454). Never the value."""
    return (
        f"{key} in {file} is a secret; clear it with `promptmend config unset {key}` and "
        f"save the key with `promptmend secrets set {key}`"
    )


def _saved_layer(
    path: Path,
    fail: Callable[..., None],
    note: Callable[[str, str], None],
) -> tuple[Layer, frozenset[str]] | None:
    """The settings in config.toml and every name the file holds (a rejected value's too,
    for fold_aliases()), or None when it does not exist. A file that cannot be read or parsed
    fails and leaves an empty layer; so does a drive or share that cannot be reached, and a
    link, the file or a folder above it, whose target is missing (a dotfiles folder that was
    moved or is not mounted): its PROMPT_LOCAL_ONLY must not be lost in silence."""
    source = f"file:{path}"
    name = config_files.SETTINGS_FILE
    try:
        loaded = config_files.load_toml(path)
        if loaded is None:
            there = config_files.nearest_existing(path)
            if there is None:
                raise ConfigFileError(
                    "the drive or share that holds the config folder cannot be reached: connect "
                    "it, then try again"
                )
            if not os.path.exists(there):  # a link (or a junction) whose target is missing
                what, kind = (name, "file") if there == path else ("the config folder", "folder")
                raise ConfigFileError(
                    f"{what} is a link to a missing {kind}: put the {kind} back, or delete the "
                    "link to start from the defaults"
                )
    except ConfigFileError as exc:
        fail(source, str(exc))
        return Layer(source, {}), frozenset()
    if loaded is None:
        if config_files.lexists(path):
            note(source, f"{name} is not a file; it was ignored")
        return None
    table = loaded[0]
    version = config_files.config_version(table)
    if version is None:
        fail(source, f"{VERSION_KEY} in {name} must be a whole number above 0")
    elif version > CONFIG_VERSION:
        note(
            source,
            f"{name} has {VERSION_KEY} {version}, newer than this version reads "
            f"({CONFIG_VERSION}); it is read-only here",
        )
    known, secrets = (*env_names(), *ALIASES), secret_names()
    values = {}
    for key, value in table.items():
        if key == VERSION_KEY:
            continue
        if key not in known:
            note(source, f"{safe_repr(key)} in {name} is not a setting; it was ignored")
            continue
        text = saved_text(ALIASES.get(key, key), value)
        if text is None and ALIASES.get(key) in table:
            text = ""  # an old name whose new one is there too: fold_aliases() drops it unread
        if text is None:
            affects = (ALIASES.get(key, key),)
            fail(source, f"{key} in {name} must be text, a number or true/false", affects)
            continue
        if key in secrets:
            note(source, secret_in_settings_file(key, name))
        values[key] = text
    return Layer(source, values), frozenset(table)


def _secrets_layer(
    directory: Path,
    strict: bool,
    fail: Callable[[str, str], None],
    note: Callable[[str, str], None],
) -> Layer | None:
    """The API keys in the secrets file, or None when it holds none. A store that fails
    fails the settings: there is no fallback to another store."""
    store = config_files.secret_store(directory)
    try:
        values = store.read()
    except SecretStoreError as exc:
        fail(store.source, str(exc))
        return None
    path = store.path
    if not strict and config_files.lexists(path) and not config_files.is_file(path):
        note(store.source, f"{path.name} is not a file; it was ignored")
    if not values:
        return None
    secrets = secret_names()
    for key in values:
        if key not in secrets:
            note(store.source, f"{safe_repr(key)} is not a secret setting; it was ignored")
    if not strict and (exposure := store.exposure()):
        note(store.source, exposure)
    return Layer(store.source, {k: v for k, v in values.items() if k in secrets})


def _merged_lines(pairs: Mapping[str, str]) -> list[str]:
    """Keys whose value holds another assignment (a setting name in any case, or any
    `UPPER_CASE` name, then `=`): a .env saved without the newline between two lines, whose
    rest would otherwise become part of this setting's value. PROMPT_EXTRA_PATTERNS is
    exempt, since a user regex may well match such text."""
    known = "|".join(re.escape(name) for name in (*env_names(), *ALIASES))
    assignment = re.compile(rf"(?:(?i:{known})|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\s*=")
    return [
        key
        for key, value in pairs.items()
        if key != "PROMPT_EXTRA_PATTERNS" and assignment.search(value)
    ]


def _merged_line_error(key: str) -> str:
    # An unknown key is shown only through safe_repr: a key line merged in front of it
    # would otherwise be repeated.
    shown = key if key in env_names() or key in ALIASES else safe_repr(key)
    return f"{shown} in .env runs into the next line; add the missing newline"


# Settings whose rejected value is never quoted, not even through safe_repr: a user regex may
# describe the very data it guards (a project code name), and errors are pasted into the
# focused app. The parser's message names the position instead. A base URL may carry a user
# name and password (http://user:pw@host), so no rejected *_BASE_URL is quoted either.
_UNQUOTED = frozenset({"PROMPT_EXTRA_PATTERNS"})
_UNQUOTED_SUFFIX = "_BASE_URL"


def parse_setting(name: str, parse: Callable[[str], Any], raw: str) -> Any:
    try:
        return parse(raw)
    except ValueError as exc:
        unquoted = name in _UNQUOTED or name.endswith(_UNQUOTED_SUFFIX)
        got = "" if unquoted else f", got {safe_repr(raw)}"
        raise ValueError(f"{name} must be {exc}{got}") from None


def _env(
    name: str, default: str, parse: Callable[[str], Any] = str, *, secret: bool = False
) -> Any:
    """A dataclass field for the setting `name` (its env var), defaulting to ``default``
    parsed: bare Settings() is the built-in defaults and never reads the environment or a
    file (#409). The real settings come from Settings.load() (ConfigLayers), which reads
    this metadata. A ``secret`` stays out of repr(), so a traceback or test failure cannot
    print it."""

    def read() -> Any:
        return parse_setting(name, parse, default)

    metadata = {"env": name, "default": default, "parse": parse, "secret": secret}
    return field(default_factory=read, repr=not secret, metadata=metadata)


def setting_fields() -> tuple[Field[Any], ...]:
    """The Settings fields read from a setting (env var, .env, config.toml), in field order;
    a per-call field such as call_max_tokens has none."""
    return tuple(f for f in fields(Settings) if "env" in f.metadata)


def env_names() -> tuple[str, ...]:
    """Every environment variable Settings reads, in field order."""
    return tuple(f.metadata["env"] for f in setting_fields())


def secret_names() -> tuple[str, ...]:
    """The settings that hold a secret (API keys): saved only in the secrets file, never in
    config.toml, and kept out of repr()."""
    return tuple(f.metadata["env"] for f in setting_fields() if f.metadata["secret"])


def list_names() -> tuple[str, ...]:
    """The settings that hold a comma-separated list (PROMPT_PROFILE_OVERRIDES,
    PROMPT_GATE_PACKS)."""
    return tuple(f.metadata["env"] for f in setting_fields() if str(f.type).startswith("tuple"))


def saved_text(name: str, value: object) -> str | None:
    """A config.toml value as setting text (config_files.scalar_text), or None when it is not
    one. A list setting also takes an array of text, joined with commas: releases up to 0.26.0
    saved PROMPT_PROFILE_OVERRIDES that way, and such a file loads instead of failing every
    trigger (0.29.0 removes it, not before 2026-12-17: CONTRIBUTING.md, "Compatibility
    paths"). Any other array, or one holding anything but text, stays refused."""
    if isinstance(value, list) and name in list_names():
        return ",".join(value) if all(isinstance(v, str) for v in value) else None
    return config_files.scalar_text(value)


TIERS = ("standard", "pro")


# Option value meaning "keep the configured setting"; the -if- popup's choice lists
# cannot express "unset", so each one offers this word instead.
KEEP = "default"
# --model value suffix `@auto` drops the endpoint pin (OpenRouter's blended routing).
AUTO_ENDPOINT = "auto"


def has_pro_tier(provider: str) -> bool:
    """Whether ``provider`` has the pro tier (its spec's ``pro``): OpenRouter, Anthropic and
    OpenAI."""
    spec = PROVIDERS.get(provider)
    return spec is not None and spec.pro


def model_setting(provider: str, tier: str) -> str:
    """The setting that names the model a call on ``provider`` and ``tier`` runs
    (Settings.tier_preset()): OPENROUTER_PRO_MODEL on OpenRouter's pro tier, else the
    provider's own model setting (Anthropic's and OpenAI's pro tier keep theirs).
    ``provider`` is a name in PROVIDERS."""
    spec = PROVIDERS[provider]
    if tier == "pro" and spec.router:
        return "OPENROUTER_PRO_MODEL"
    return spec.model_setting


def _listed(labels: list[str]) -> str:
    """`A`, `A and B`, `A, B and C`."""
    return " and ".join(filter(None, (", ".join(labels[:-1]), labels[-1])))


def check_provider_options(provider: str, tier: str, effort: str | None) -> None:
    """Refuse --tier pro for a provider without the pro tier and --effort for one without a
    reasoning-effort setting (registry.ProviderSpec ``pro`` and ``effort``); silently
    ignoring them would paste a rewrite the user did not ask for. The neutral values (--tier
    standard, --effort default) pass."""
    spec = PROVIDERS.get(provider)
    refused = []
    if tier == "pro" and not (spec and spec.pro):
        refused.append(("--tier pro", [s.label for s in PROVIDERS.values() if s.pro]))
    if effort not in (None, KEEP) and not (spec and spec.effort):
        refused.append(("--effort", [s.label for s in PROVIDERS.values() if s.effort]))
    if refused:
        parts = [
            f"{option}{' applies' if i == 0 else ''} only to {_listed(labels)}"
            for i, (option, labels) in enumerate(refused)
        ]
        # Anthropic's effort has its own levels, so it is a setting, never --effort.
        hint = (
            "; set ANTHROPIC_REASONING_EFFORT instead"
            if provider == "anthropic" and refused[-1][0] == "--effort"
            else ""
        )
        raise ValueError(f"{', '.join(parts)}, not {safe_repr(provider)}{hint}")


def split_model_spec(spec: str | None) -> tuple[str | None, str | None]:
    """Split `slug@endpoint` into (slug, endpoint pin); a bare slug has no pin (None).

    The popup's model list carries the endpoint with the model because the configured pin
    (e.g. google-ai-studio/flex) only serves one vendor's models. `@auto` maps to "".
    """
    if not spec or "@" not in spec:
        return spec, None
    model, _, endpoint = spec.partition("@")
    if not model or not endpoint:
        raise ValueError(f"--model must be slug or slug@endpoint, got {safe_repr(spec)}")
    return model, "" if endpoint == AUTO_ENDPOINT else endpoint


def _override[T](raw: str | None, option: str, parse: Callable[[str], T]) -> T | None:
    """Parse an optional per-call override; None or `default` means keep the setting."""
    if raw is None or raw == KEEP:
        return None
    try:
        return parse(raw)
    except ValueError as exc:
        raise ValueError(f"{option} must be {exc} or {KEEP}, got {safe_repr(raw)}") from None


# PROMPT_TIMEOUT_SECONDS' built-in default; also loading_limit()'s, known without any setting.
DEFAULT_TIMEOUT = "30"


def loading_limit(timeout: str | None) -> float:
    """How long improve's watchdog lets Settings.load() take, before any setting is read: the
    call's ``--timeout`` when it is a valid number, else PROMPT_TIMEOUT_SECONDS' built-in
    default (a bad value is reported once the settings are loaded, as before)."""
    try:
        seconds = _override(timeout, "--timeout", _positive_float)
    except ValueError:
        seconds = None
    return float(DEFAULT_TIMEOUT) if seconds is None else seconds


@dataclass(frozen=True)
class Preset:
    """A quality tier on one provider: what Settings.for_tier() swaps in. ``effort``, ``cap``
    and ``endpoint`` (the OpenRouter pin) are None where the tier keeps the provider's own
    setting; ``model`` is what the call runs unless a --model replaces it."""

    tier: str
    provider: str
    model: str
    effort: str | None
    cap: int | None
    endpoint: str | None
    timeout: float
    profile: str


@dataclass(frozen=True)
class Settings:
    """Runtime settings, resolved by Settings.load(); bare Settings() is the built-in
    defaults, whatever the environment holds."""

    provider: str = _env("PROMPT_PROVIDER", "openrouter")
    profile: str = _env("PROMPT_PROFILE", "default")
    # Opening sentence of the default profile's CONTEXT and of the -p- snippet, e.g.
    # "I am working as a Head of Data at Example Corp." Empty: no fixed persona.
    persona: str = _env("PROMPT_PERSONA", "")
    # paste: improve prints the rewrite for Espanso to paste. clipboard: it copies the rewrite
    # and prints only markers (errors, the sent-despite note, a cut-off note), so a successful
    # trigger just vanishes and the user pastes when ready.
    output: str = _env("PROMPT_OUTPUT", PASTE, _output)
    timeout: float = _env("PROMPT_TIMEOUT_SECONDS", DEFAULT_TIMEOUT, _positive_float)
    # Low by default: the rewrite must reproduce fixed template wordings verbatim.
    # Empty omits the temperature from every OpenRouter, Ollama and LM Studio request (models
    # that reject the field); Anthropic and OpenAI have their own (anthropic_temperature,
    # openai_temperature).
    temperature: float | None = _env("PROMPT_TEMPERATURE", "0.2", _temperature)
    ollama_base_url: str = _env("OLLAMA_BASE_URL", "http://127.0.0.1:11434", _base_url)
    ollama_model: str = _env("OLLAMA_MODEL", "qwen3:8b")
    ollama_think: bool = _env("OLLAMA_THINK", "false", _bool)
    # options.num_ctx, the context window in tokens. Empty (the default) sends nothing, so
    # Ollama's own applies.
    ollama_num_ctx: int | None = _env("OLLAMA_NUM_CTX", "", _optional_positive_int)
    openrouter_base_url: str = _env(
        "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1", _base_url
    )
    openrouter_model: str = _env("OPENROUTER_MODEL", "google/gemini-3.5-flash-lite")
    # Stripped: a space pasted along with a key is never part of it.
    openrouter_api_key: str = _env("OPENROUTER_API_KEY", "", str.strip, secret=True)
    openrouter_max_tokens: int = _env("OPENROUTER_MAX_TOKENS", "6000", _positive_int)
    # OpenRouter routes one model slug across many hosts, and the host drives latency,
    # cost and template fidelity (see docs/benchmark.md). Pin one
    # endpoint tag; empty string restores OpenRouter's own blended routing.
    openrouter_endpoint: str = _env("OPENROUTER_ENDPOINT", "google-ai-studio/flex")
    # OpenRouter `reasoning.effort` (none/minimal/low/medium/high); empty omits the field
    # for models without a reasoning control. Gemini 3.x cannot switch thinking off, and
    # minimal keeps the inline rewrite at ~2 s.
    openrouter_reasoning_effort: str = _env("OPENROUTER_REASONING_EFFORT", "minimal", _effort)
    # Preference, not constraint: a pinned endpoint can be down, and in Espanso that
    # surfaces as an error marker pasted into the editor. Set false for a hard pin.
    openrouter_allow_fallbacks: bool = _env("OPENROUTER_ALLOW_FALLBACKS", "true", _bool)
    # OpenRouter `provider.data_collection` for every OpenRouter call, both tiers: `deny`
    # routes only to endpoints that do not store or train on requests (a pin that does not
    # qualify then fails). Empty (the default) sends no field, so the body is unchanged.
    openrouter_data_collection: str = _env("OPENROUTER_DATA_COLLECTION", "", _data_collection)
    # The `pro` tier (-ip-): a reasoning model for hard, multi-part drafts. It
    # swaps in these OpenRouter settings; everything else is shared with the default tier.
    openrouter_pro_model: str = _env("OPENROUTER_PRO_MODEL", "openai/gpt-6-luna")
    openrouter_pro_endpoint: str = _env("OPENROUTER_PRO_ENDPOINT", "openai")
    openrouter_pro_reasoning_effort: str = _env("OPENROUTER_PRO_REASONING_EFFORT", "low", _effort)
    # Output cap for the pro tier, whose reasoning counts against it; empty (the default)
    # uses OPENROUTER_MAX_TOKENS, so both tiers share one cap.
    openrouter_pro_max_tokens: int | None = _env(
        "OPENROUTER_PRO_MAX_TOKENS", "", _optional_positive_int
    )
    pro_timeout: float = _env("PROMPT_PRO_TIMEOUT_SECONDS", "45", _positive_float)
    # Where a pro call runs when it names no provider (-ip-, `improve --tier pro`): OpenRouter
    # with OPENROUTER_PRO_*, or Anthropic or OpenAI directly with their own settings. A call
    # that names its provider (-if-: --provider openrouter) runs that provider's pro tier.
    pro_provider: str = _env("PROMPT_PRO_PROVIDER", DEFAULT_PRO_PROVIDER, _pro_provider)
    # Profile for the pro tier; empty (the default) uses PROMPT_PROFILE, so both tiers send
    # the same prompt. An escape hatch for a prompt tuned to OPENROUTER_PRO_MODEL.
    pro_profile: str = _env("PROMPT_PRO_PROFILE", "")
    # Profile for a call to a local provider (one that is not ``cloud`` in the registry:
    # Ollama, LM Studio) that names no --profile: -il-, -ilm-, a bare `improve --provider
    # ollama` and the Try tab. Keyed on the provider, so an Ollama cloud model or a server on
    # another computer follows it too. Empty uses PROMPT_PROFILE (uses_local_profile()).
    local_profile: str = _env("PROMPT_LOCAL_PROFILE", "general")
    # Built-in profiles that a same-named file in the user profile directory replaces
    # (prompt_builder.user_profiles_dir()). Empty: such a file is ignored, never a silent swap.
    profile_overrides: tuple[str, ...] = _env("PROMPT_PROFILE_OVERRIDES", "", _builtin_profiles)
    lmstudio_base_url: str = _env("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1", _base_url)
    lmstudio_model: str = _env("LMSTUDIO_MODEL", "local-model")
    anthropic_base_url: str = _env("ANTHROPIC_BASE_URL", "https://api.anthropic.com", _base_url)
    # The current Sonnet, better than Claude Sonnet 5.5 at its price (docs/benchmark.md, #546).
    anthropic_model: str = _env("ANTHROPIC_MODEL", "claude-sonnet-5-6")
    anthropic_api_key: str = _env("ANTHROPIC_API_KEY", "", str.strip, secret=True)
    # Current Claude models think by default, and the thinking counts against this cap even
    # though its text is never returned, so it leaves room for both (#277).
    anthropic_max_tokens: int = _env("ANTHROPIC_MAX_TOKENS", "8000", _positive_int)
    # `output_config.effort`. Claude Sonnet 5.6 rejects thinking `disabled` (HTTP 400), so low
    # keeps a rewrite's thinking short, or skips it, for the trigger's latency (#277). Empty
    # omits the field; it is never sent to a model in anthropic.NO_EFFORT_MODELS.
    anthropic_reasoning_effort: str = _env("ANTHROPIC_REASONING_EFFORT", "low", _anthropic_effort)
    # Current Claude models (Opus 4.7, Sonnet 5 and later) return HTTP 400 for a temperature
    # (most for any value, the rest for any but the default), so empty (the default)
    # sends none; a set value is sent as is, for a model that accepts one.
    anthropic_temperature: float | None = _env("ANTHROPIC_TEMPERATURE", "", _temperature)
    # OpenAI's own API, called at /chat/completions with the cap as
    # max_completion_tokens, which its reasoning models require.
    openai_base_url: str = _env("OPENAI_BASE_URL", "https://api.openai.com/v1", _base_url)
    # The model -ip- runs through OpenRouter (openai/gpt-6-luna), benchmarked at effort low.
    openai_model: str = _env("OPENAI_MODEL", "gpt-6-luna")
    openai_api_key: str = _env("OPENAI_API_KEY", "", str.strip, secret=True)
    openai_max_tokens: int = _env("OPENAI_MAX_TOKENS", "6000", _positive_int)
    # A top-level `reasoning_effort`: without one a reasoning model takes its default effort,
    # too slow for a trigger. Empty omits the field, for a model without a reasoning control.
    openai_reasoning_effort: str = _env("OPENAI_REASONING_EFFORT", "low", _effort)
    # OpenAI's reasoning models return HTTP 400 for any temperature but the default, so empty
    # (the default) sends none; a set value is sent as is, for a model that accepts one.
    openai_temperature: float | None = _env("OPENAI_TEMPERATURE", "", _temperature)
    # Let a draft the data-protection gate flags leave this machine anyway, for every call.
    gate_override: bool = _env("PROMPT_GATE_OVERRIDE", "false", _bool)
    # Refuse every provider that can send the draft off this machine (factory.make_provider),
    # whatever --provider a trigger passes.
    local_only: bool = _env("PROMPT_LOCAL_ONLY", "false", _bool)
    # Also run the data-protection gate for Ollama and LM Studio on loopback (factory.py),
    # for a localhost server that relays to a cloud API. Changes neither PROMPT_LOCAL_ONLY nor
    # what counts as leaving this machine.
    gate_local: bool = _env("PROMPT_GATE_LOCAL", "false", _bool)
    # Extra `;`-separated regexes the data-protection gate blocks on, e.g. internal project
    # code names or customer-ID formats. Compiled by redaction.compile_extra().
    extra_patterns: str = _env("PROMPT_EXTRA_PATTERNS", "", _regexes)
    # The locale-specific pattern packs the gate scans with besides the built-in patterns
    # (redaction.GATE_PACKS; `vn`: Vietnamese ID numbers and confidentiality labels). Empty
    # turns them off, which weakens the gate.
    gate_packs: tuple[str, ...] = _env("PROMPT_GATE_PACKS", "vn", _gate_packs)
    # Local usage history (history.py): metadata only, never prompt, clipboard, output,
    # persona or key text, kept in user_data_dir() on this device. false records nothing.
    history: bool = _env("PROMPT_HISTORY", "true", _bool)
    # Days a history record is kept; HistoryStore.prune() deletes older ones.
    history_retention_days: int = _env("PROMPT_HISTORY_RETENTION_DAYS", "365", _retention_days)
    # Whether doctor and the interface's Home ask PyPI, at most once a day, for a newer
    # release (update_check.py); false makes no request. The triggers never ask.
    update_check: bool = _env("PROMPT_UPDATE_CHECK", "true", _bool)
    # Not a setting (no env var, see setting_fields()): the --max-tokens of one call, for the
    # providers without a cap setting (Ollama num_predict, LM Studio max_tokens). None sends
    # them no cap.
    call_max_tokens: int | None = field(default=None)
    # Not a setting either: the tier this call's settings are on, `pro` only where
    # _with_preset() swapped a pro preset in (a provider without the pro tier keeps its own
    # settings, so it stays `standard`). The failure markers name the setting that applies.
    call_tier: str = field(default="standard")
    # Not a setting either: the --timeout of one call (the -if- popup passes it); None when
    # the limit came from PROMPT_TIMEOUT_SECONDS or PROMPT_PRO_TIMEOUT_SECONDS.
    call_timeout: float | None = field(default=None)
    # Not a setting either: the keys set and empty in the real environment while a settings
    # file below it holds one (ConfigLayers.hidden_by_empty_env()). The empty value still wins
    # (the layering is documented); this lets the missing-key marker say why (#456). Names
    # only, never a value.
    hidden_keys: tuple[str, ...] = field(default=())

    @classmethod
    def load(cls) -> Settings:
        """Settings from ConfigLayers.resolve(): default < config.toml or .env < secrets file
        < real environment. Each call reads the files again, and os.environ is never
        written."""
        return ConfigLayers.resolve().settings()

    def provider_for(self, tier: str) -> str:
        """The provider a call on ``tier`` runs when it names none: PROMPT_PRO_PROVIDER for
        the pro tier, PROMPT_PROVIDER otherwise."""
        return self.pro_provider if tier == "pro" else self.provider

    def tier_preset(self, tier: str, provider: str | None = None) -> Preset | None:
        """The pro tier on ``provider`` (provider_for() when None), or None: the standard
        tier, and a provider without the pro tier (has_pro_tier()), keep the settings as they
        are. On OpenRouter the pro tier has its own model, endpoint, effort and output cap
        (OPENROUTER_PRO_*; an empty OPENROUTER_PRO_MAX_TOKENS: OPENROUTER_MAX_TOKENS); on
        Anthropic or OpenAI it keeps that provider's model, effort and cap. Everywhere it
        takes PROMPT_PRO_TIMEOUT_SECONDS and PROMPT_PRO_PROFILE (empty: PROMPT_PROFILE)."""
        if tier not in TIERS:
            raise ValueError(f"Unknown tier: {safe_repr(tier)}. Choose from: {', '.join(TIERS)}")
        name = provider or self.provider_for(tier)
        if tier == "standard" or not has_pro_tier(name):
            return None
        spec = PROVIDERS[name]
        profile = self.pro_profile or self.profile
        if spec.router:
            return Preset(
                tier,
                name,
                self.openrouter_pro_model,
                self.openrouter_pro_reasoning_effort,
                self.openrouter_pro_max_tokens or self.openrouter_max_tokens,
                self.openrouter_pro_endpoint,
                self.pro_timeout,
                profile,
            )
        return Preset(tier, name, spec.model(self), None, None, None, self.pro_timeout, profile)

    def for_tier(self, tier: str, provider: str | None = None) -> Settings:
        """Settings for a quality tier on ``provider`` (provider_for() when None): `standard`
        as-is, `pro` with its tier_preset() swapped in."""
        return self._with_preset(self.tier_preset(tier, provider))

    def _with_preset(self, preset: Preset | None) -> Settings:
        """These settings with ``preset`` swapped in; None changes nothing."""
        if preset is None:
            return self
        spec = PROVIDERS[preset.provider]
        changes: dict[str, Any] = {
            spec.model_field: preset.model,
            "timeout": preset.timeout,
            "profile": preset.profile,
            "call_tier": preset.tier,
        }
        if preset.effort is not None and spec.effort:
            changes[spec.effort] = preset.effort
        if preset.cap is not None and spec.cap:
            changes[spec.cap] = preset.cap
        if preset.endpoint is not None:
            changes["openrouter_endpoint"] = preset.endpoint
        return replace(self, **changes)

    def for_call(
        self,
        tier: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        max_tokens: str | None = None,
        timeout: str | None = None,
        output: str | None = None,
    ) -> Settings:
        """Settings for one CLI call on ``provider`` (provider_for() when None): for_tier(),
        then the per-call overrides. Its ``profile`` is what a call that names no --profile
        sends (an explicit --profile always wins, pipeline.rewrite()): PROMPT_LOCAL_PROFILE on a
        local provider (uses_local_profile()), else PROMPT_PROFILE, or on the pro tier
        PROMPT_PRO_PROFILE when set. A set PROMPT_PRO_PROFILE is meant for the pro tier's
        model, so a pro call that runs another model (one picked in the -if- popup) uses
        PROMPT_PROFILE instead."""
        name = provider or self.provider_for(tier)
        preset = self.tier_preset(tier, provider)
        cfg = self._with_preset(preset).with_overrides(
            model=model, effort=effort, max_tokens=max_tokens, timeout=timeout, output=output
        )
        if self.uses_local_profile(name):
            return replace(cfg, profile=self.local_profile)
        if preset is not None and PROVIDERS[preset.provider].model(cfg) != preset.model:
            return replace(cfg, profile=self.profile)
        return cfg

    def uses_local_profile(self, provider: str) -> bool:
        """Whether a call on ``provider`` that names no --profile sends PROMPT_LOCAL_PROFILE:
        a provider that is not a cloud API (registry ``cloud`` False: Ollama, LM Studio), by
        its name alone, so a cloud model or a remote base URL changes nothing, while
        PROMPT_LOCAL_PROFILE is set (empty: PROMPT_PROFILE, as for any other call). Such a
        provider has no pro tier, so PROMPT_PRO_PROFILE never applies to it."""
        spec = PROVIDERS.get(provider)
        return spec is not None and not spec.cloud and bool(self.local_profile)

    def configured_profiles(self) -> tuple[str, ...]:
        """The profiles the settings name (PROMPT_PROFILE, PROMPT_PRO_PROFILE and
        PROMPT_LOCAL_PROFILE; an empty one falls back to PROMPT_PROFILE), each once, in that
        order: what doctor and `config validate` check loads, and what may send the
        persona."""
        named = (self.profile, self.pro_profile, self.local_profile)
        return tuple(dict.fromkeys(filter(None, named)))

    def with_overrides(
        self,
        *,
        model: str | None = None,
        effort: str | None = None,
        max_tokens: str | None = None,
        timeout: str | None = None,
        output: str | None = None,
    ) -> Settings:
        """Per-call overrides from the CLI (the -if- popup, --output). Values arrive as strings;
        None or `default` keeps the setting. ``model`` applies to whichever provider runs, and its
        `slug@endpoint` form also sets the OpenRouter pin. Bad values raise ValueError, which
        the CLI prints inline."""
        if effort not in (None, KEEP, *EFFORTS):
            raise ValueError(f"--effort must be one of {', '.join((KEEP, *EFFORTS))}")
        slug, endpoint = split_model_spec(None if model == KEEP else model)
        tokens = _override(max_tokens, "--max-tokens", _positive_int)
        seconds = _override(timeout, "--timeout", _positive_float)
        destination = _override(output, "--output", _output)
        changes: dict[str, Any] = {}
        if slug:
            changes |= dict.fromkeys((spec.model_field for spec in PROVIDERS.values()), slug)
        if endpoint is not None:
            changes["openrouter_endpoint"] = endpoint
        if effort not in (None, KEEP):
            changes |= dict.fromkeys(
                [spec.effort for spec in PROVIDERS.values() if spec.effort], effort
            )
        if tokens is not None:
            caps = [spec.cap for spec in PROVIDERS.values() if spec.cap]
            changes |= dict.fromkeys([*caps, "call_max_tokens"], tokens)
        if seconds is not None:
            changes |= {"timeout": seconds, "call_timeout": seconds}
        if destination is not None:
            changes["output"] = destination
        return replace(self, **changes) if changes else self


# Provenance of a setting value: a built-in default, a settings file (`file:<path>`: a .env,
# config.toml or secrets.toml) or the real environment.
DEFAULT_SOURCE = "default"
ENV_SOURCE = "env"


@dataclass(frozen=True)
class Layer:
    """One source of setting values, as unparsed strings, keyed by env var name (the new name
    of a renamed setting, ALIASES). ``spelled`` maps a name whose value this layer took from
    an old name to that old name, which a rejected value is reported under."""

    source: str
    values: Mapping[str, str] = field(repr=False)
    spelled: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Entry:
    """A setting's effective value and the layer it came from. ``shadows`` lists the other
    layers (not the default) that also set it and lost, e.g. a .env value overridden by a
    real environment variable. ``rejected`` lists the higher layers whose value repair mode
    refused (see ConfigLayers.findings), so the value fell back to this one."""

    value: str = field(repr=False)  # may be an API key
    source: str
    shadows: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    """A problem repair mode skipped instead of raising; ``message`` is strict mode's error.
    A ``warning`` is no problem: an old setting name (ALIASES) that still works, which strict
    mode takes silently and `config validate` shows as a note, never a failure."""

    source: str
    message: str
    warning: bool = False


@dataclass(frozen=True)
class ConfigLayers:
    """The layers that make up the settings, lowest precedence first, and the effective
    value of every setting in env_names().

    A pure merge: building it reads the environment mapping and the .env file but never
    writes os.environ, so a second resolve sees an edited file and child processes inherit
    nothing from it.
    """

    layers: tuple[Layer, ...]
    entries: Mapping[str, Entry]
    findings: tuple[Finding, ...] = ()

    @classmethod
    def resolve(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        strict: bool = True,
        only: str | None = None,
    ) -> ConfigLayers:
        """Merge default < saved settings < secrets file < ``environ`` (os.environ by default).

        The saved settings are the .env named by PROMPTMEND_ENV (legacy mode: that file alone,
        no config.toml or secrets file), else config.toml in the user config dir. No other
        .env is ever read. The secrets file (secrets.toml) is read outside legacy mode.

        Only env_names() keys are taken from either source, and the old names in ALIASES, each
        read as its new name's value in that layer (the new name wins there): any other key
        (HTTP_PROXY, SSL_CERT_FILE, ...) would change how httpx connects, which is not what a
        settings file is for. Repair mode reports each old name as a warning Finding. Strict
        mode (``improve``, ``persona``) raises the first problem as a ValueError. Repair mode
        records each as a Finding instead and falls back to the next lower layer, so
        management commands still run on a broken config. Repair mode also notes what strict
        mode skips silently: a line of the .env without `=` (by number, never its text).

        With ``only`` (a setting name), strict mode raises only the problems that can change
        that setting: an unreadable settings file, or its own value. Another setting's bad
        value or a failing secrets file (``only`` not a secret) is recorded as a finding and
        falls back as in repair mode, so ``persona`` still finds PROMPT_PERSONA when an
        unrelated setting is broken; a file problem is tolerated too when ``only`` is set in
        ``environ``. Only ``entries[only]`` is meant to be read then.

        PROMPT_EXTRA_PATTERNS resolves first and is registered with
        redaction.set_user_patterns(), so safe_repr() describes any later rejected value
        that matches a user pattern. An error raised before that (a file-level one, a merged
        line) is quoted with the built-in patterns only, as is a Click usage error before
        any settings load; a later load that fails keeps the patterns registered last.
        """
        environ = os.environ if environ is None else environ
        findings: list[Finding] = []

        def note(source: str, message: str) -> None:
            # Repair mode only: strict mode has always skipped these silently.
            if not strict:
                findings.append(Finding(source, message))

        def fail(source: str, message: str, affects: tuple[str, ...] | None = None) -> None:
            # ``affects``: the settings the problem can change; None means any of them, except
            # one set in the real environment, which no file problem can change.
            if strict and (
                only is None
                or (affects is None and not set_in_environ(only))
                or (affects is not None and only in affects)
            ):
                raise ValueError(message)
            findings.append(Finding(source, message))

        def fail_secrets(source: str, message: str) -> None:
            fail(source, message, secret_names())

        def unaliased(layer: Layer, where: str, present: Collection[str]) -> Layer:
            # The old names (ALIASES) in ``layer``: each under its new name, or dropped when
            # the layer holds the new name at all (``present``: every name it holds, a
            # rejected value's too); repair mode names each one.
            for old in [old for old in ALIASES if old in layer.values]:
                if not strict:
                    both = ALIASES[old] in present
                    message = alias_finding(old, where, both=both)
                    findings.append(Finding(layer.source, message, warning=True))
            values, spelled = fold_aliases(layer.values, present)
            return Layer(layer.source, values, spelled)

        def set_in_environ(name: str) -> bool:
            return any(n in environ for n in (name, *former_names(name)))

        known = env_names()
        readable = (*known, *ALIASES)
        defaults = {f.metadata["env"]: f.metadata["default"] for f in setting_fields()}
        layers = [Layer(DEFAULT_SOURCE, defaults)]
        named = env_file_override(environ)
        if named is None:
            if (saved := _saved_layer(settings_file(environ), fail, note)) is not None:
                table_layer, present = saved
                where = f"in {config_files.SETTINGS_FILE}"
                layers.append(unaliased(table_layer, where, present))
            if secrets := _secrets_layer(user_config_dir(environ), strict, fail_secrets, note):
                layers.append(secrets)
        elif (pairs := _read_env_file(path := Path(named).expanduser(), note, fail)) is not None:
            source = f"file:{path}"
            merged = _merged_lines(pairs)
            for key in merged:
                fail(source, _merged_line_error(key), (ALIASES.get(key, key),))
            values = {k: v for k, v in pairs.items() if k in readable and k not in merged}
            layers.append(unaliased(Layer(source, values), "in .env", pairs.keys()))
        real = Layer(ENV_SOURCE, {k: environ[k] for k in readable if k in environ})
        layers.append(unaliased(real, "in the environment", environ.keys()))
        # A key without the spaces around it, as its setting parses it: a blank one is empty in
        # every layer and entry, so whatever asks whether a key is set gets the call's answer.
        for i, layer in enumerate(layers):
            keys = {n: layer.values[n].strip() for n in secret_names() if n in layer.values}
            layers[i] = replace(layer, values={**layer.values, **keys})

        entries: dict[str, Entry] = {}
        # PROMPT_EXTRA_PATTERNS first: once it is known, every other rejected value that
        # matches one of the user's patterns is described, never quoted (safe_repr).
        ordered = sorted(setting_fields(), key=lambda f: f.metadata["env"] != _EXTRA)
        for f in ordered:
            name = f.metadata["env"]
            setters = [layer for layer in reversed(layers) if name in layer.values]
            rejected: list[str] = []
            for index, layer in enumerate(setters):
                raw = layer.values[name]
                try:
                    parse_setting(layer.spelled.get(name, name), f.metadata["parse"], raw)
                except ValueError as exc:
                    fail(layer.source, str(exc), (name,))
                    rejected.append(layer.source)
                    continue
                lost = setters[index + 1 :]
                shadows = tuple(s.source for s in lost if s.source != DEFAULT_SOURCE)
                entries[name] = Entry(raw, layer.source, shadows, tuple(rejected))
                if name == _EXTRA:
                    set_user_patterns(compile_extra(raw))
                break
        entries = {name: entries[name] for name in known if name in entries}
        return cls(tuple(layers), entries, tuple(findings))

    def settings(self) -> Settings:
        """Settings built from the effective values, with the keys an empty environment
        value hides (hidden_keys)."""
        return Settings(
            **{
                f.name: parse_setting(
                    f.metadata["env"], f.metadata["parse"], self.entries[f.metadata["env"]].value
                )
                for f in setting_fields()
            },
            hidden_keys=tuple(n for n in secret_names() if self.hidden_by_empty_env(n)),
        )

    def hidden_by_empty_env(self, name: str) -> bool:
        """Whether the key ``name`` is set and blank in the real environment while the next
        layer that sets it (the secrets file, or the .env PROMPTMEND_ENV names) holds one:
        the empty value wins, so the saved key is not used (#456), until it is unset there."""
        entry = self.entries.get(name)
        if entry is None or entry.value or entry.source != ENV_SOURCE:
            return False
        return any(source in entry.shadows[:1] for source in self.keys_below(name))

    def keys_below(self, name: str) -> tuple[str, ...]:
        """The sources that hold the key ``name`` too and lost (Entry.shadows), without those
        where it is blank, which hold none."""
        held = {layer.source for layer in self.layers if layer.values.get(name)}
        return tuple(source for source in self.entries[name].shadows if source in held)
