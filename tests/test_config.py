import os
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import read_env_file, resolved_settings

from promptmend import config, parsers
from promptmend.config import ConfigLayers, Finding, Settings, env_names, split_model_spec
from promptmend.providers.registry import PROVIDERS


# Settings are resolved (env vars read) when they are loaded, not at import time.
def test_settings_read_at_instantiation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PROVIDER", "lmstudio")
    monkeypatch.setenv("PROMPT_TIMEOUT_SECONDS", "12")
    settings = resolved_settings()
    assert settings.provider == "lmstudio"
    assert settings.timeout == 12.0


# Bare Settings() is the built-in defaults: it never reads the environment, not even a bad
# value (#409). Only Settings.load() (ConfigLayers) resolves the settings. The three asserts
# are the proof (the bad value made the old code raise); the loop only checks that every
# built-in default parses and is what its field holds.
def test_bare_settings_ignore_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PROVIDER", "lmstudio")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-from-env")
    monkeypatch.setenv("OPENROUTER_MAX_TOKENS", "lots")
    settings = Settings()
    assert settings.provider == "openrouter"
    assert settings.openrouter_api_key == ""
    assert settings.openrouter_max_tokens == 6000
    for f in config.setting_fields():
        assert getattr(settings, f.name) == config.parse_setting(
            f.metadata["env"], f.metadata["parse"], f.metadata["default"]
        )


# Default values apply when the relevant env vars are unset.
def test_defaults() -> None:
    settings = resolved_settings()
    assert settings.provider == "openrouter"
    assert settings.profile == "default"
    assert settings.timeout == 30.0
    assert settings.temperature == 0.2
    assert settings.ollama_base_url == "http://127.0.0.1:11434"
    assert settings.ollama_model == "qwen3:8b"
    assert settings.ollama_think is False
    assert settings.openrouter_base_url == "https://openrouter.ai/api/v1"
    assert settings.openrouter_model == "google/gemini-3.5-flash-lite"
    assert settings.openrouter_api_key == ""
    assert settings.openrouter_max_tokens == 6000
    assert settings.openrouter_endpoint == "google-ai-studio/flex"
    assert settings.openrouter_allow_fallbacks is True
    assert settings.openrouter_reasoning_effort == "minimal"
    assert settings.openrouter_pro_model == "openai/gpt-6-luna"
    assert settings.openrouter_pro_endpoint == "openai"
    assert settings.openrouter_pro_reasoning_effort == "low"
    assert settings.pro_timeout == 45.0
    assert settings.pro_provider == "openrouter"
    assert settings.openrouter_pro_max_tokens is None
    assert settings.lmstudio_base_url == "http://127.0.0.1:1234/v1"
    assert settings.lmstudio_model == "local-model"
    assert settings.anthropic_base_url == "https://api.anthropic.com"
    assert settings.anthropic_model == "claude-sonnet-5-5"
    assert settings.anthropic_api_key == ""
    assert settings.anthropic_max_tokens == 8000
    assert settings.anthropic_reasoning_effort == "low"
    assert settings.gate_override is False


# for_tier("pro") swaps in the pro model, endpoint, effort, timeout and profile; standard is
# a no-op.
def test_for_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_PRO_MODEL", "x/pro")
    settings = resolved_settings()
    assert settings.for_tier("standard") is settings
    pro = settings.for_tier("pro")
    assert (pro.openrouter_model, pro.openrouter_endpoint) == ("x/pro", "openai")
    assert (pro.openrouter_reasoning_effort, pro.timeout) == ("low", 45.0)
    assert pro.persona == settings.persona
    assert pro.profile == settings.profile == "default"  # empty by default: one prompt
    monkeypatch.setenv("PROMPT_PRO_PROFILE", "general")
    assert resolved_settings().for_tier("pro").profile == "general"
    assert resolved_settings().for_tier("standard").profile == settings.profile
    with pytest.raises(ValueError, match="Unknown tier"):
        settings.for_tier("ultra")


# for_call: the tier, then the overrides; a pro call on another model loses the pro profile.
def test_for_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    settings = resolved_settings()
    assert settings.for_call("standard") == settings
    assert settings.for_call("pro", model="default") == settings.for_tier("pro")
    assert settings.for_call("standard", model="x/m").profile == "general"
    assert settings.for_call("pro") == settings.for_tier("pro")
    monkeypatch.setenv("PROMPT_PRO_PROFILE", "default")
    settings = resolved_settings()
    assert settings.for_call("pro", model=f"{settings.openrouter_pro_model}@auto").profile == (
        "default"
    )
    other = settings.for_call("pro", model="x/m@y", effort="high")
    assert (other.openrouter_model, other.openrouter_endpoint) == ("x/m", "y")
    assert (other.profile, other.timeout) == ("general", settings.pro_timeout)


# Ollama and LM Studio have no pro tier: for_call("pro") keeps the standard profile and
# timeout there, even with PROMPT_PRO_PROFILE set (#31).
@pytest.mark.parametrize("provider", ["ollama", "lmstudio"])
def test_for_call_pro_tier_not_on_local_providers(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv("PROMPT_PRO_PROFILE", "general")
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "")
    settings = resolved_settings()
    assert settings.for_call("pro", provider=provider) == settings
    assert settings.tier_preset("pro", provider) is None
    assert settings.for_call("pro", provider=provider, timeout="7").timeout == 7
    pro = settings.for_call("pro", provider="openrouter")
    assert (pro.profile, pro.timeout) == ("general", settings.pro_timeout)
    with pytest.raises(ValueError, match="Unknown tier"):
        settings.for_call("ultra", provider=provider)


# PROMPT_LOCAL_PROFILE (#404): a call on a local provider (registry ``cloud`` False) that names
# no --profile sends it, keyed on the provider's name alone; empty falls back to
# PROMPT_PROFILE; the cloud providers and their pro tier are unaffected.
def test_local_profile_default_is_general() -> None:
    assert config.Settings().local_profile == "general"
    assert resolved_settings().for_call("standard", provider="ollama").profile == "general"
    assert resolved_settings().for_call("standard", provider="openrouter").profile == "default"


@pytest.mark.parametrize("provider", ["ollama", "lmstudio"])
def test_local_profile_on_local_providers(monkeypatch: pytest.MonkeyPatch, provider: str) -> None:
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "default")
    settings = resolved_settings()
    call = settings.for_call("standard", provider=provider)
    assert call == replace(settings, profile="default")
    assert settings.uses_local_profile(provider)
    # The per-call overrides still apply; a pro call there has no preset, the same profile.
    assert settings.for_call("standard", provider=provider, model="m").profile == "default"
    assert settings.for_call("pro", provider=provider).profile == "default"
    # PROMPT_PROVIDER naming it counts too: the rule is on the provider that runs.
    monkeypatch.setenv("PROMPT_PROVIDER", provider)
    assert resolved_settings().for_call("standard").profile == "default"


def test_an_empty_local_profile_is_prompt_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "")
    settings = resolved_settings()
    assert not settings.uses_local_profile("ollama")
    assert settings.for_call("standard", provider="ollama").profile == "general"
    assert settings.configured_profiles() == ("general",)


# Keyed on the name: an Ollama cloud model or a remote base URL, which leave this machine,
# still take PROMPT_LOCAL_PROFILE.
def test_local_profile_follows_the_name_not_the_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "default")
    monkeypatch.setenv("PROMPT_PROFILE", "general")
    monkeypatch.setenv("OLLAMA_MODEL", "gpt-oss:120b-cloud")
    monkeypatch.setenv("LMSTUDIO_BASE_URL", "https://lm.example.com/v1")
    settings = resolved_settings()
    assert settings.for_call("standard", provider="ollama").profile == "default"
    assert settings.for_call("standard", provider="lmstudio").profile == "default"


@pytest.mark.parametrize("provider", ["openrouter", "anthropic", "openai"])
def test_local_profile_leaves_cloud_providers_alone(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "general")
    monkeypatch.setenv("PROMPT_PRO_PROFILE", "mine")
    settings = resolved_settings()
    assert not settings.uses_local_profile(provider)
    assert settings.for_call("standard", provider=provider).profile == "default"
    assert settings.for_call("pro", provider=provider).profile == "mine"
    # An unknown name is left to make_provider(): nothing changes here.
    assert not settings.uses_local_profile("nosuch")
    assert settings.for_call("standard", provider="nosuch").profile == "default"


def test_configured_profiles_lists_each_named_profile_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert config.Settings().configured_profiles() == ("default", "general")
    monkeypatch.setenv("PROMPT_PRO_PROFILE", "mine")
    monkeypatch.setenv("PROMPT_LOCAL_PROFILE", "default")
    assert resolved_settings().configured_profiles() == ("default", "mine")


# The pro tier on Anthropic or OpenAI directly (#278): that provider's own model, effort and
# cap, with the pro time limit and profile; nothing of OpenRouter's pro tier is swapped in.
@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_pro_tier_on_a_direct_provider(monkeypatch: pytest.MonkeyPatch, provider: str) -> None:
    monkeypatch.setenv("PROMPT_PRO_PROFILE", "general")
    monkeypatch.setenv("PROMPT_PRO_TIMEOUT_SECONDS", "50")
    settings = resolved_settings()
    spec = PROVIDERS[provider]
    assert settings.tier_preset("pro", provider) == config.Preset(
        "pro", provider, spec.model(settings), None, None, None, 50.0, "general"
    )
    call = settings.for_call("pro", provider=provider)
    assert call == replace(settings, timeout=50.0, profile="general", call_tier="pro")
    assert (spec.max_tokens(call), spec.reasoning_effort(call)) == (
        spec.max_tokens(settings),
        spec.reasoning_effort(settings),
    )
    # Another model than the tier's loses PROMPT_PRO_PROFILE, as on OpenRouter.
    other = settings.for_call("pro", provider=provider, model="m", max_tokens="900")
    assert (spec.model(other), other.profile, spec.max_tokens(other)) == ("m", "default", 900)
    assert settings.for_call("pro", provider=provider, timeout="7").timeout == 7


# PROMPT_PRO_PROVIDER picks the provider of a pro call that names none; a call that names its
# provider runs that provider's pro tier (-if-: --provider openrouter).
@pytest.mark.parametrize("pro_provider", ["openrouter", "anthropic", "openai"])
def test_pro_provider_picks_the_unnamed_provider(
    monkeypatch: pytest.MonkeyPatch, pro_provider: str
) -> None:
    monkeypatch.setenv("PROMPT_PROVIDER", "ollama")
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", f" {pro_provider.upper()} ")
    settings = resolved_settings()
    assert settings.pro_provider == pro_provider
    assert (settings.provider_for("pro"), settings.provider_for("standard")) == (
        pro_provider,
        "ollama",
    )
    preset = settings.tier_preset("pro")
    assert preset is not None
    assert preset.provider == pro_provider
    assert settings.for_tier("pro") == settings.for_tier("pro", pro_provider)
    assert settings.for_call("pro") == settings.for_call("pro", provider=pro_provider)
    # -if- names OpenRouter, so OPENROUTER_PRO_* applies whatever PROMPT_PRO_PROVIDER says.
    named = settings.for_call("pro", provider="openrouter")
    assert (named.openrouter_model, named.openrouter_endpoint) == ("openai/gpt-6-luna", "openai")
    assert settings.tier_preset("standard") is None


# An empty PROMPT_PRO_PROVIDER (a line left as `PROMPT_PRO_PROVIDER=`) means the default.
@pytest.mark.parametrize("raw", ["", "  "])
def test_empty_pro_provider_is_openrouter(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", raw)
    assert resolved_settings().pro_provider == parsers.DEFAULT_PRO_PROVIDER == "openrouter"
    assert ConfigLayers.resolve().settings().provider_for("pro") == "openrouter"


# PROMPT_PRO_PROVIDER is strict otherwise: only a provider with the pro tier.
@pytest.mark.parametrize("raw", ["ollama", "lmstudio", "open-router", "x y"])
def test_pro_provider_rejects_others(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("PROMPT_PRO_PROVIDER", raw)
    expected = r"^PROMPT_PRO_PROVIDER must be empty or one of openrouter, anthropic, openai, got "
    with pytest.raises(ValueError, match=expected):
        resolved_settings()
    with pytest.raises(ValueError, match=expected):
        ConfigLayers.resolve().settings()
    layers = ConfigLayers.resolve(strict=False)
    assert layers.entries["PROMPT_PRO_PROVIDER"].value == "openrouter"
    assert any("PROMPT_PRO_PROVIDER" in f.message for f in layers.findings)


# The pro tier's resolved call on OpenRouter is what for_tier() built before presets (#278):
# the same model, pin, effort, cap, timeout and profile, for the defaults and a spread of
# saved configs. ``before`` is main's for_tier(), written out field by field.
@pytest.mark.parametrize(
    "env",
    [
        {},
        {"PROMPT_PRO_PROFILE": "general"},
        {"OPENROUTER_PRO_MAX_TOKENS": "4000", "OPENROUTER_MAX_TOKENS": "1000"},
        {
            "OPENROUTER_PRO_MODEL": "anthropic/claude-x",
            "OPENROUTER_PRO_ENDPOINT": "anthropic",
            "OPENROUTER_PRO_REASONING_EFFORT": "high",
            "PROMPT_PRO_TIMEOUT_SECONDS": "90",
        },
        {"PROMPT_PROVIDER": "ollama", "PROMPT_PROFILE": "general"},
        {"OPENROUTER_PRO_REASONING_EFFORT": "", "OPENROUTER_PRO_ENDPOINT": ""},
        {"PROMPT_LOCAL_ONLY": "true", "OPENROUTER_DATA_COLLECTION": "deny"},
    ],
    ids=["default", "pro-profile", "caps", "custom", "ollama-default", "empties", "local-only"],
)
def test_openrouter_pro_tier_parity(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    s = resolved_settings()
    before = replace(
        s,
        openrouter_model=s.openrouter_pro_model,
        openrouter_endpoint=s.openrouter_pro_endpoint,
        openrouter_reasoning_effort=s.openrouter_pro_reasoning_effort,
        openrouter_max_tokens=s.openrouter_pro_max_tokens or s.openrouter_max_tokens,
        timeout=s.pro_timeout,
        profile=s.pro_profile or s.profile,
        call_tier="pro",
    )
    assert s.for_tier("pro") == before
    assert s.for_call("pro") == before
    assert s.for_call("pro", provider="openrouter") == before
    knobs = {"model": "default", "effort": "default", "max_tokens": "default"}
    assert s.for_call("pro", provider="openrouter", timeout="default", **knobs) == before
    assert s.provider_for("pro") == "openrouter"
    assert s.for_call("standard", provider="openrouter") == s


# --tier pro needs a provider with the pro tier and --effort one with an effort setting (the
# registry's pro and effort); the neutral values pass anywhere.
def test_provider_options() -> None:
    config.check_provider_options("openrouter", "pro", "high")
    config.check_provider_options("openai", "pro", "high")
    config.check_provider_options("anthropic", "pro", None)
    config.check_provider_options("openai", "standard", "high")
    for neutral in ((("standard", None)), ("standard", "default")):
        config.check_provider_options("ollama", *neutral)
    with pytest.raises(
        ValueError,
        match=r"^--tier pro applies only to OpenRouter, Anthropic and OpenAI, --effort only to "
        r"OpenRouter and OpenAI, not 'lmstudio'$",
    ):
        config.check_provider_options("lmstudio", "pro", "low")
    with pytest.raises(
        ValueError, match=r"^--effort applies only to OpenRouter and OpenAI, not 'anthropic'"
    ):
        config.check_provider_options("anthropic", "pro", "low")
    with pytest.raises(
        ValueError, match=r"^--effort applies only to OpenRouter and OpenAI, not 'x y'$"
    ):
        config.check_provider_options("x y", "standard", "none")
    with pytest.raises(
        ValueError,
        match=r"^--effort applies only to OpenRouter and OpenAI, not 'anthropic'; "
        r"set ANTHROPIC_REASONING_EFFORT instead$",
    ):
        config.check_provider_options("anthropic", "standard", "low")


# The setting that names the model a call runs, for every provider and tier:
# OPENROUTER_PRO_MODEL only on OpenRouter's pro tier; Anthropic's and OpenAI's pro tier keep
# their own model, and a provider without a pro tier names its own model on either tier.
_MODEL_SETTINGS = {
    ("ollama", "standard"): "OLLAMA_MODEL",
    ("ollama", "pro"): "OLLAMA_MODEL",
    ("lmstudio", "standard"): "LMSTUDIO_MODEL",
    ("lmstudio", "pro"): "LMSTUDIO_MODEL",
    ("openrouter", "standard"): "OPENROUTER_MODEL",
    ("openrouter", "pro"): "OPENROUTER_PRO_MODEL",
    ("anthropic", "standard"): "ANTHROPIC_MODEL",
    ("anthropic", "pro"): "ANTHROPIC_MODEL",
    ("openai", "standard"): "OPENAI_MODEL",
    ("openai", "pro"): "OPENAI_MODEL",
}


def test_model_settings_cover_the_registry() -> None:
    assert set(_MODEL_SETTINGS) == {(p, t) for p in PROVIDERS for t in config.TIERS}
    assert parsers.PRO_PROVIDERS == ("openrouter", "anthropic", "openai")


@pytest.mark.parametrize(("provider", "tier"), sorted(_MODEL_SETTINGS))
def test_model_setting(provider: str, tier: str) -> None:
    name = config.model_setting(provider, tier)
    assert name == _MODEL_SETTINGS[provider, tier]
    assert name in env_names()


# --max-tokens is kept for the local providers too, which have no cap setting of their own.
def test_with_overrides_call_max_tokens() -> None:
    settings = resolved_settings()
    assert settings.call_max_tokens is None
    assert settings.with_overrides(max_tokens="300").call_max_tokens == 300
    assert "call_max_tokens" not in [f.metadata.get("env") for f in config.setting_fields()]


# The tier and the --timeout of one call are kept for the failure markers (#398), and neither
# is a setting.
def test_call_tier_and_call_timeout() -> None:
    settings = resolved_settings()
    assert (settings.call_tier, settings.call_timeout) == ("standard", None)
    assert settings.for_call("pro").call_tier == "pro"
    assert settings.for_call("pro", provider="anthropic").call_tier == "pro"
    # A provider without the pro tier keeps its own settings, so it stays standard.
    assert settings.for_call("pro", provider="ollama").call_tier == "standard"
    assert settings.for_call("standard").call_tier == "standard"
    assert settings.for_call("pro", timeout="default").call_timeout is None
    call = settings.for_call("pro", timeout="7")
    assert (call.timeout, call.call_timeout) == (7.0, 7.0)
    names = {f.name for f in config.setting_fields()}
    assert not {"call_tier", "call_timeout"} & names


# OPENROUTER_PRO_MAX_TOKENS: empty (the default) inherits OPENROUTER_MAX_TOKENS for the pro
# tier; set, it caps the pro tier only (#31).
def test_pro_max_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_MAX_TOKENS", "1000")
    settings = resolved_settings()
    assert settings.openrouter_pro_max_tokens is None
    assert settings.for_tier("pro").openrouter_max_tokens == 1000
    monkeypatch.setenv("OPENROUTER_PRO_MAX_TOKENS", "")
    assert Settings.load().for_tier("pro").openrouter_max_tokens == 1000
    monkeypatch.setenv("OPENROUTER_PRO_MAX_TOKENS", "4000")
    settings = resolved_settings()
    assert settings.openrouter_pro_max_tokens == 4000
    assert settings.for_tier("pro").openrouter_max_tokens == 4000
    assert settings.for_tier("standard").openrouter_max_tokens == 1000
    assert settings.for_call("pro").openrouter_max_tokens == 4000
    assert settings.for_call("pro", max_tokens="default").openrouter_max_tokens == 4000
    assert settings.for_call("pro", max_tokens="8000").openrouter_max_tokens == 8000
    assert settings.for_call("standard").openrouter_max_tokens == 1000
    # A pro call on another model (the -if- popup) is still the pro tier: it keeps the cap.
    assert settings.for_call("pro", model="x/m@auto").openrouter_max_tokens == 4000
    for provider in ("ollama", "lmstudio", "anthropic"):
        call = settings.for_call("pro", provider=provider)
        assert (call.openrouter_max_tokens, call.anthropic_max_tokens) == (1000, 8000)
        assert call.call_max_tokens is None


@pytest.mark.parametrize("raw", ["0", "-1", "lots", "inf", " "])
def test_bad_pro_max_tokens(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("OPENROUTER_PRO_MAX_TOKENS", raw)
    with pytest.raises(
        ValueError,
        match=f"^OPENROUTER_PRO_MAX_TOKENS must be empty or a whole number above 0, got '{raw}'$",
    ):
        resolved_settings()


# OLLAMA_NUM_CTX (#168): unset or empty keeps Ollama's own context size; the tiers and
# per-call overrides leave it alone.
def test_ollama_num_ctx(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolved_settings().ollama_num_ctx is None
    monkeypatch.setenv("OLLAMA_NUM_CTX", "")
    assert resolved_settings().ollama_num_ctx is None
    monkeypatch.setenv("OLLAMA_NUM_CTX", "8192")
    settings = resolved_settings()
    assert settings.ollama_num_ctx == 8192
    assert settings.for_tier("pro").ollama_num_ctx == 8192
    assert settings.for_call("pro", provider="ollama").ollama_num_ctx == 8192
    assert settings.with_overrides(max_tokens="300", model="m").ollama_num_ctx == 8192


@pytest.mark.parametrize("raw", ["0", "-1", "abc", "1.5", " "])
def test_bad_num_ctx(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("OLLAMA_NUM_CTX", raw)
    with pytest.raises(
        ValueError,
        match=f"^OLLAMA_NUM_CTX must be empty or a whole number above 0, got '{raw}'$",
    ):
        resolved_settings()


# An empty PROMPT_TEMPERATURE means "send no temperature"; unset keeps the default.
def test_empty_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolved_settings().temperature == 0.2
    monkeypatch.setenv("PROMPT_TEMPERATURE", "")
    assert resolved_settings().temperature is None
    assert Settings.load().temperature is None
    monkeypatch.setenv("PROMPT_TEMPERATURE", " ")
    with pytest.raises(ValueError, match="PROMPT_TEMPERATURE must be empty or a number"):
        resolved_settings()


# ANTHROPIC_TEMPERATURE is empty by default (current Claude models reject a temperature, so
# none is sent), a set value is taken as is, and PROMPT_TEMPERATURE never sets it (#273).
def test_anthropic_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolved_settings().anthropic_temperature is None
    for raw, value in (("1", 1.0), ("0", 0.0), ("0.3", 0.3), ("", None)):
        monkeypatch.setenv("ANTHROPIC_TEMPERATURE", raw)
        assert Settings.load().anthropic_temperature == value
    monkeypatch.delenv("ANTHROPIC_TEMPERATURE")
    monkeypatch.setenv("PROMPT_TEMPERATURE", "0.7")
    assert resolved_settings().anthropic_temperature is None


# OpenAI's own settings (#274): its reasoning models reject a non-default temperature, so
# none is sent by default and PROMPT_TEMPERATURE never sets it; effort low, the https API.
def test_openai_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = resolved_settings()
    assert (cfg.openai_base_url, cfg.openai_model) == ("https://api.openai.com/v1", "gpt-6-luna")
    assert (cfg.openai_max_tokens, cfg.openai_reasoning_effort) == (6000, "low")
    assert (cfg.openai_temperature, cfg.openai_api_key) == (None, "")
    monkeypatch.setenv("PROMPT_TEMPERATURE", "0.7")
    monkeypatch.setenv("OPENAI_TEMPERATURE", "0.3")
    assert (resolved_settings().temperature, resolved_settings().openai_temperature) == (0.7, 0.3)
    monkeypatch.setenv("OPENAI_API_KEY", "  sk-test  ")
    assert resolved_settings().openai_api_key == "sk-test"
    assert "sk-test" not in repr(resolved_settings())


# split_model_spec: a bare slug has no pin, slug@endpoint pins it, @auto unpins.
def test_split_model_spec() -> None:
    assert split_model_spec(None) == (None, None)
    assert split_model_spec("x/m") == ("x/m", None)
    assert split_model_spec("x/m@openai/flex") == ("x/m", "openai/flex")
    assert split_model_spec("x/m@auto") == ("x/m", "")
    for bad in ("x/m@", "@openai"):
        with pytest.raises(ValueError, match="slug@endpoint"):
            split_model_spec(bad)


# with_overrides: None and `default` keep the settings; real values replace them.
def test_with_overrides() -> None:
    settings = resolved_settings()
    assert settings.with_overrides() is settings
    assert settings.with_overrides(effort="default", max_tokens="default") is settings
    custom = settings.with_overrides(effort="high", max_tokens="9000", timeout="120")
    assert custom.openrouter_endpoint == settings.openrouter_endpoint
    assert custom.openrouter_reasoning_effort == "high"
    assert (custom.openrouter_max_tokens, custom.anthropic_max_tokens) == (9000, 9000)
    assert custom.timeout == 120.0
    assert custom.openrouter_model == settings.openrouter_model


# --model sets every provider's model, so it applies to whichever one runs; its @endpoint
# part pins OpenRouter (@auto: no pin), and a bare slug keeps the configured pin.
def test_with_overrides_model() -> None:
    settings = resolved_settings()
    pinned = settings.with_overrides(model="x/m@auto")
    models = (
        pinned.ollama_model,
        pinned.lmstudio_model,
        pinned.openrouter_model,
        pinned.anthropic_model,
    )
    assert models == ("x/m",) * 4
    assert pinned.openrouter_endpoint == ""
    assert settings.with_overrides(model="x/m").openrouter_endpoint == settings.openrouter_endpoint
    with pytest.raises(ValueError, match="slug@endpoint"):
        settings.with_overrides(model="x/m@")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"effort": "extreme"}, "--effort must be one of"),
        ({"max_tokens": "lots"}, "--max-tokens must be a whole number above 0 or default"),
        ({"max_tokens": "0"}, "--max-tokens must be a whole number above 0"),
        ({"timeout": "soon"}, "--timeout must be a number above 0 or default"),
        ({"timeout": "-5"}, "--timeout must be a number above 0"),
    ],
)
def test_with_overrides_rejects_bad_values(kwargs: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        resolved_settings().with_overrides(**kwargs)


# A bad numeric env var raises a ValueError naming the setting and what it must be,
# instead of Python's opaque "could not convert string to float". Infinite, NaN, zero and
# negative values are refused too: an `inf` timeout would hang Espanso.
@pytest.mark.parametrize(
    ("env_name", "expected"),
    [
        ("PROMPT_TIMEOUT_SECONDS", "a number above 0"),
        ("PROMPT_PRO_TIMEOUT_SECONDS", "a number above 0"),
        ("PROMPT_TEMPERATURE", "empty or a number of 0 or more"),
        ("ANTHROPIC_TEMPERATURE", "empty or a number of 0 or more"),
        ("OPENAI_TEMPERATURE", "empty or a number of 0 or more"),
        ("OPENROUTER_MAX_TOKENS", "a whole number above 0"),
        ("ANTHROPIC_MAX_TOKENS", "a whole number above 0"),
        ("OPENAI_MAX_TOKENS", "a whole number above 0"),
    ],
)
@pytest.mark.parametrize("raw", ["not-a-number", "inf", "nan", "-1"])
def test_bad_numeric_env_var_raises(
    monkeypatch: pytest.MonkeyPatch, env_name: str, expected: str, raw: str
) -> None:
    monkeypatch.setenv(env_name, raw)
    with pytest.raises(ValueError, match=f"^{env_name} must be {expected}, got '{raw}'$"):
        resolved_settings()


# A whole number too large for a float is refused like any other bad one, by name.
@pytest.mark.parametrize(
    "env_name", ["OPENROUTER_MAX_TOKENS", "OLLAMA_NUM_CTX", "PROMPT_HISTORY_RETENTION_DAYS"]
)
def test_a_huge_number_names_the_setting(monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
    monkeypatch.setenv(env_name, "9" * 400)
    with pytest.raises(ValueError, match=f"^{env_name} must be .*a whole number"):
        resolved_settings()


# Zero is refused where it makes no sense, and allowed for temperature.
def test_zero_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_TEMPERATURE", "0")
    assert resolved_settings().temperature == 0.0
    monkeypatch.setenv("OPENROUTER_MAX_TOKENS", "0")
    with pytest.raises(ValueError, match="OPENROUTER_MAX_TOKENS must be a whole number above 0"):
        resolved_settings()


# API keys never appear in repr(), so a traceback or a failing assertion cannot print them.
def test_repr_hides_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-secret-value")
    text = repr(resolved_settings())
    assert "secret-value" not in text
    assert "openrouter_model=" in text


# PROMPTMEND_ENV names the .env to load; real env vars still win over it.
def test_load_dotenv_explicit_path_does_not_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("PROMPT_PROVIDER=ollama\nOLLAMA_MODEL=from-file\n")
    monkeypatch.setenv("PROMPTMEND_ENV", str(env_file))
    monkeypatch.setenv("PROMPT_PROVIDER", "anthropic")

    settings = Settings.load()

    assert settings.ollama_model == "from-file"
    assert settings.provider == "anthropic"


# .env only sets the settings this package reads: a proxy or CA bundle variable there would
# change how httpx connects, so it is ignored, while real environment variables still apply.
def test_load_dotenv_exports_only_known_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    others = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "FOO")
    for name in others:
        monkeypatch.setenv(name, "x")  # so monkeypatch restores the original state afterwards
        monkeypatch.delenv(name)
    lines = [f"{name}=http://127.0.0.1:9" for name in others]
    (tmp_path / ".env").write_text("\n".join([*lines, "OLLAMA_MODEL=from-file", ""]))

    layers = ConfigLayers.resolve()

    assert layers.settings().ollama_model == "from-file"
    assert not [name for name in others if name in os.environ]
    assert not [name for layer in layers.layers for name in others if name in layer.values]
    assert set(layers.entries) == set(env_names())


# A .env in the current directory or its parents is never loaded: a planted file in an
# untrusted checkout must not redirect the base URL or enable PROMPT_GATE_OVERRIDE.
def test_load_dotenv_ignores_cwd_and_parents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    (tmp_path / ".env").write_text("PROMPT_GATE_OVERRIDE=true\n")
    (nested / ".env").write_text("PROMPT_GATE_OVERRIDE=true\n")
    monkeypatch.chdir(nested)
    monkeypatch.delenv("PROMPTMEND_ENV")

    layers = ConfigLayers.resolve()

    assert layers.settings().gate_override is False
    assert layers.entries["PROMPT_GATE_OVERRIDE"].source == "default"
    assert [layer.source for layer in layers.layers] == ["default", "env"]


# Comment lines, blank lines, and lines without '=' are skipped; '=' inside a
# value is preserved via partition(); surrounding quotes are stripped.
def test_load_dotenv_parses_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text(
        "# a comment\n"
        "\n"
        "not a valid line\n"
        'OPENROUTER_API_KEY="sk-abc=def"\n'
        "LMSTUDIO_MODEL='local-model'\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LMSTUDIO_MODEL", raising=False)

    settings = Settings.load()

    assert settings.openrouter_api_key == "sk-abc=def"
    assert settings.lmstudio_model == "local-model"


# Booleans are "true" or "false" in any case.
@pytest.mark.parametrize(("raw", "expected"), [("TRUE", True), ("true", True), ("False", False)])
def test_bool_parsing(monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool) -> None:
    monkeypatch.setenv("PROMPT_GATE_OVERRIDE", raw)
    monkeypatch.setenv("OLLAMA_THINK", raw)
    monkeypatch.setenv("OPENROUTER_ALLOW_FALLBACKS", raw)
    monkeypatch.setenv("PROMPT_LOCAL_ONLY", raw)
    monkeypatch.setenv("PROMPT_GATE_LOCAL", raw)
    settings = resolved_settings()
    assert settings.gate_local is expected
    assert settings.gate_override is expected
    assert settings.ollama_think is expected
    assert settings.openrouter_allow_fallbacks is expected
    assert settings.local_only is expected


# OPENROUTER_DATA_COLLECTION: empty (the default) or allow/deny in any case, kept lower case.
@pytest.mark.parametrize(
    ("raw", "expected"), [("", ""), ("deny", "deny"), ("DENY", "deny"), ("Allow", "allow")]
)
def test_data_collection_parsing(monkeypatch: pytest.MonkeyPatch, raw: str, expected: str) -> None:
    monkeypatch.setenv("OPENROUTER_DATA_COLLECTION", raw)
    settings = resolved_settings()
    assert settings.openrouter_data_collection == expected
    assert settings.for_tier("pro").openrouter_data_collection == expected


def test_data_collection_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_DATA_COLLECTION", raising=False)
    assert resolved_settings().openrouter_data_collection == ""


# A typo is reported naming the variable, never silently sent (OpenRouter would 400).
@pytest.mark.parametrize("raw", ["no", "true", "denied"])
def test_data_collection_rejects_other_values(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("OPENROUTER_DATA_COLLECTION", raw)
    with pytest.raises(
        ValueError,
        match=f"^OPENROUTER_DATA_COLLECTION must be empty or one of allow, deny, got '{raw}'$",
    ):
        resolved_settings()


# Anything else is an error, not a silent false: OLLAMA_THINK=1 must not mean "off".
@pytest.mark.parametrize("raw", ["1", "yes", ""])
@pytest.mark.parametrize("name", ["OLLAMA_THINK", "PROMPT_GATE_LOCAL"])
def test_bool_parsing_rejects_other_values(
    monkeypatch: pytest.MonkeyPatch, raw: str, name: str
) -> None:
    monkeypatch.setenv(name, raw)
    with pytest.raises(ValueError, match=f"^{name} must be true or false, got '{raw}'$"):
        resolved_settings()


# Every reasoning-effort setting accepts empty (omit the field) or a known effort, any case.
_EFFORT_SETTINGS = [
    "OPENROUTER_REASONING_EFFORT",
    "OPENROUTER_PRO_REASONING_EFFORT",
    "OPENAI_REASONING_EFFORT",
]


@pytest.mark.parametrize("env_name", _EFFORT_SETTINGS)
@pytest.mark.parametrize(("raw", "expected"), [("", ""), ("low", "low"), ("HIGH", "high")])
def test_effort_parsing(
    monkeypatch: pytest.MonkeyPatch, env_name: str, raw: str, expected: str
) -> None:
    monkeypatch.setenv(env_name, raw)
    assert getattr(resolved_settings(), env_name.lower()) == expected


# A typo is reported at load instead of reaching the API as an opaque HTTP 400.
@pytest.mark.parametrize("env_name", _EFFORT_SETTINGS)
def test_effort_typo_is_rejected(monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
    monkeypatch.setenv(env_name, "hihg")
    with pytest.raises(
        ValueError,
        match=f"^{env_name} must be empty or one of none, minimal, low, medium, high, got 'hihg'$",
    ):
        resolved_settings()


# ANTHROPIC_REASONING_EFFORT takes Anthropic's own levels (#277): xhigh and max too, none or minimal
# never, since the Messages API rejects them; empty omits the field.
@pytest.mark.parametrize(
    ("raw", "expected"), [("", ""), ("low", "low"), ("XHIGH", "xhigh"), ("max", "max")]
)
def test_anthropic_reasoning_effort_parsing(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    monkeypatch.setenv("ANTHROPIC_REASONING_EFFORT", raw)
    assert resolved_settings().anthropic_reasoning_effort == expected


@pytest.mark.parametrize("raw", ["none", "minimal", "hihg"])
def test_anthropic_reasoning_effort_rejects_others(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("ANTHROPIC_REASONING_EFFORT", raw)
    with pytest.raises(
        ValueError,
        match="^ANTHROPIC_REASONING_EFFORT must be empty or one of low, medium, high, xhigh, max, "
        f"got '{raw}'$",
    ):
        resolved_settings()


FAKE_KEY = "sk-or-v1-" + "cd" * 32


# A rejected value that may hold a secret is never repeated in the error, which the CLI
# pastes into the focused app. Short harmless values still are (see the tests above).
@pytest.mark.parametrize(
    "raw",
    [
        "2400OPENROUTER_API_KEY=" + FAKE_KEY,
        FAKE_KEY,
        "x" * 41,
    ],
    ids=["merged-line", "key", "long"],
)
def test_parse_error_never_echoes_secret_like_values(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("OPENROUTER_MAX_TOKENS", raw)
    with pytest.raises(ValueError, match=r"^OPENROUTER_MAX_TOKENS must be") as caught:
        resolved_settings()
    message = str(caught.value)
    assert "sk-or-v1" not in message
    assert "cdcd" not in message
    assert "xxxx" not in message
    assert f"<redacted, {len(raw)} chars" in message


# Per-call overrides follow the same rule.
def test_override_error_never_echoes_secret_like_values() -> None:
    with pytest.raises(ValueError, match="redacted") as caught:
        resolved_settings().with_overrides(max_tokens=FAKE_KEY)
    assert "cdcd" not in str(caught.value)


# A .env saved without the newline between two lines is refused by setting name, whatever
# the second line's name, case or spacing.
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("OPENROUTER_MAX_TOKENS=2400", "OPENROUTER_API_KEY="),
        ("PROMPT_PERSONA=I am a tester.", "OPENROUTER_API_KEY="),
        ("PROMPT_PERSONA=I am a tester.", "OPENROUTER_API_KEY = "),
        ("PROMPT_PERSONA=I am a tester.", "openrouter_api_key="),
        ("PROMPT_PERSONA=I am a tester.", "OPENAI_API_KEY="),
    ],
    ids=["number", "persona", "spaced", "lowercase", "other-name"],
)
def test_load_rejects_merged_env_lines(tmp_path: Path, first: str, second: str) -> None:
    (tmp_path / ".env").write_text(f"{first}{second}{FAKE_KEY}\n")
    key = first.partition("=")[0]
    with pytest.raises(ValueError, match=f"^{key} in .env runs into the next line") as caught:
        Settings.load()
    assert "cdcd" not in str(caught.value)


# The error names an unknown key only through safe_repr: a key line merged in front of it
# would otherwise be repeated.
def test_load_merged_line_error_redacts_unknown_key(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(f"{FAKE_KEY}PROMPT_PERSONA=x OPENROUTER_MODEL=y\n")
    with pytest.raises(ValueError, match=r"^<redacted, ") as caught:
        Settings.load()
    assert "cdcd" not in str(caught.value)


# User regexes may match assignment-like text, so PROMPT_EXTRA_PATTERNS is not checked.
def test_load_allows_assignments_in_extra_patterns(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("PROMPT_EXTRA_PATTERNS=OPENROUTER_API_KEY=\\S+;DB_PASS\n")
    assert Settings.load().extra_patterns == "OPENROUTER_API_KEY=\\S+;DB_PASS"


# An invalid PROMPT_EXTRA_PATTERNS regex is rejected when settings load, so `config validate`,
# `config set`, doctor and the interface report it, not only a trigger. The message names the
# entry, never the pattern text, which may describe the data it guards.
# A repeat count too large for the engine (OverflowError) or nesting too deep to compile
# (RecursionError) is an invalid entry too, not an unexpected error.
_TOO_BIG = "a{99999999999}"
_TOO_DEEP = "(" * 2_000 + "a" + ")" * 2_000


@pytest.mark.parametrize(
    ("raw", "entry"),
    [("(", 1), ("falcon;secret[", 2), ("a;;(?P<x", 2), (f"ok;{_TOO_BIG}", 2), (_TOO_DEEP, 1)],
    ids=["paren", "bracket", "group", "overflow", "recursion"],
)
def test_invalid_extra_pattern_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str, entry: int
) -> None:
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", raw)
    with pytest.raises(ValueError, match=r"^PROMPT_EXTRA_PATTERNS must be") as caught:
        resolved_settings()
    message = str(caught.value)
    assert f"entry {entry} (custom_{entry}) is not" in message
    shown = message.replace(f"(custom_{entry})", "")  # the label's own parenthesis
    for text in (raw, "falcon", "secret"):
        assert text not in shown


@pytest.mark.parametrize(
    "raw", ["ok;(", f"ok;{_TOO_BIG}", _TOO_DEEP], ids=["paren", "overflow", "recursion"]
)
def test_invalid_extra_pattern_is_a_repair_finding(tmp_path: Path, raw: str) -> None:
    (tmp_path / ".env").write_text(f"PROMPT_EXTRA_PATTERNS={raw}\n")
    layers = ConfigLayers.resolve(strict=False)
    assert any("PROMPT_EXTRA_PATTERNS must be" in f.message for f in layers.findings)
    assert layers.settings().extra_patterns == ""


# A space pasted along with an API key is dropped.
def test_api_keys_are_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", f" {FAKE_KEY} ")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-key\t")
    settings = resolved_settings()
    assert (settings.openrouter_api_key, settings.anthropic_api_key) == (FAKE_KEY, "ant-key")


# An empty key in .env (as in .env.example) counts as unset for the provider check.
def test_empty_api_key_is_kept_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert not resolved_settings().openrouter_api_key


# Shell-style `export KEY=value` lines are accepted, since .env files are often sourced too.
def test_load_dotenv_accepts_export_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("export OLLAMA_MODEL=exported\n")
    monkeypatch.chdir(tmp_path)
    assert Settings.load().ollama_model == "exported"


# Only a matching pair of surrounding quotes is removed; inner or lone quotes survive.
def test_load_dotenv_quote_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text(
        'OLLAMA_MODEL="it\'s"\nLMSTUDIO_MODEL=\'a"\nPROMPT_PROFILE="general"  \n'
    )
    monkeypatch.chdir(tmp_path)
    settings = Settings.load()
    assert settings.ollama_model == "it's"
    assert settings.lmstudio_model == "'a\""
    assert settings.profile == "general"


# An inline ` # comment` after an unquoted value is not part of the value; a quoted value
# keeps its '#', and a '#' without whitespace before it is data.
def test_load_dotenv_strips_inline_comments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        "OPENROUTER_ENDPOINT=openai  # pinned for the pro tier\n"
        'PROMPT_PERSONA="I am #1 here" # note\n'
        "LMSTUDIO_MODEL=model#v2\n"
        "OLLAMA_MODEL=#\n"
    )
    monkeypatch.chdir(tmp_path)
    settings = Settings.load()
    assert settings.openrouter_endpoint == "openai"
    assert settings.persona == "I am #1 here"
    assert settings.lmstudio_model == "model#v2"
    assert settings.ollama_model == "#"


# PROMPT_PERSONA is empty unless configured.
def test_persona_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolved_settings().persona == ""
    monkeypatch.setenv("PROMPT_PERSONA", "I am a tester.")
    assert resolved_settings().persona == "I am a tester."


# Loading reads the .env again each time: an edit shows up in the same process, which the
# old os.environ.setdefault() loader hid behind the first load's values.
def test_load_sees_an_edited_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OLLAMA_MODEL=first\n")
    assert Settings.load().ollama_model == "first"
    env_file.write_text("OLLAMA_MODEL=second\nPROMPT_PROVIDER=ollama\n")
    settings = Settings.load()
    assert (settings.ollama_model, settings.provider) == ("second", "ollama")


# Loading never writes the process environment, so child processes inherit nothing from .env.
def test_load_leaves_os_environ_unchanged(tmp_path: Path) -> None:
    lines = [f"{name}=x" for name in ("OLLAMA_MODEL", "LMSTUDIO_MODEL", "PROMPT_PERSONA", "FOO")]
    (tmp_path / ".env").write_text("\n".join([*lines, "OLLAMA_THINK=true", ""]))
    before = dict(os.environ)
    assert Settings.load().ollama_think is True
    ConfigLayers.resolve(strict=False)
    assert dict(os.environ) == before


# Each key reports where its value came from; a real env var shadowing a .env value says so.
def test_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OLLAMA_MODEL=from-file\nPROMPT_PROVIDER=ollama\n")
    monkeypatch.setenv("PROMPT_PROVIDER", "lmstudio")
    monkeypatch.setenv("LMSTUDIO_MODEL", "from-env")

    layers = ConfigLayers.resolve()

    file = f"file:{env_file}"
    assert [layer.source for layer in layers.layers] == ["default", file, "env"]
    got = {
        name: (
            layers.entries[name].value,
            layers.entries[name].source,
            layers.entries[name].shadows,
        )
        for name in ("OLLAMA_MODEL", "PROMPT_PROVIDER", "LMSTUDIO_MODEL", "OPENROUTER_MODEL")
    }
    assert got == {
        "OLLAMA_MODEL": ("from-file", file, ()),
        "PROMPT_PROVIDER": ("lmstudio", "env", (file,)),
        "LMSTUDIO_MODEL": ("from-env", "env", ()),
        "OPENROUTER_MODEL": ("google/gemini-3.5-flash-lite", "default", ()),
    }
    assert layers.findings == ()
    assert layers.settings() == Settings.load()


# Entries and layers never print a value, which may be an API key.
def test_provenance_repr_hides_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    layers = ConfigLayers.resolve()
    assert "cdcd" not in repr(layers)
    assert "cdcd" not in repr(layers.entries["OPENROUTER_API_KEY"])


# A broken .env: strict mode raises today's exact error; repair mode returns the same text as
# findings and falls back to the next lower layer, so management commands can still run.
def test_repair_mode_returns_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"PROMPT_PERSONA=I am a tester.OPENROUTER_API_KEY={FAKE_KEY}\n"
        "OPENROUTER_MAX_TOKENS=lots\n"
        "OLLAMA_MODEL=from-file\n"
        "OLLAMA_THINK=1\n"
    )
    monkeypatch.setenv("PROMPT_TIMEOUT_SECONDS", "inf")
    merged = "PROMPT_PERSONA in .env runs into the next line; add the missing newline"
    with pytest.raises(ValueError, match=f"^{merged}$"):
        Settings.load()

    layers = ConfigLayers.resolve(strict=False)

    file = f"file:{env_file}"
    assert layers.findings == (
        Finding(file, merged),
        Finding("env", "PROMPT_TIMEOUT_SECONDS must be a number above 0, got 'inf'"),
        Finding(file, "OLLAMA_THINK must be true or false, got '1'"),
        Finding(file, "OPENROUTER_MAX_TOKENS must be a whole number above 0, got 'lots'"),
    )
    assert "cdcd" not in repr(layers.findings)
    settings = layers.settings()
    assert (settings.persona, settings.timeout, settings.ollama_think) == ("", 30.0, False)
    assert (settings.openrouter_max_tokens, settings.ollama_model) == (6000, "from-file")
    assert layers.entries["PROMPT_TIMEOUT_SECONDS"].source == "default"


# Strict mode reports a bad number with today's message, from the .env as from the env.
def test_strict_bad_number_in_env_file(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("OPENROUTER_MAX_TOKENS=lots\n")
    message = "^OPENROUTER_MAX_TOKENS must be a whole number above 0, got 'lots'$"
    with pytest.raises(ValueError, match=message):
        Settings.load()


# Repair mode falls back past a bad env value to a valid .env value, not to the default.
def test_repair_mode_falls_back_to_next_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("PROMPT_TIMEOUT_SECONDS=12\n")
    monkeypatch.setenv("PROMPT_TIMEOUT_SECONDS", "soon")
    layers = ConfigLayers.resolve(strict=False)
    assert layers.settings().timeout == 12.0
    entry = layers.entries["PROMPT_TIMEOUT_SECONDS"]
    assert (entry.source, entry.shadows, entry.rejected) == (f"file:{env_file}", (), ("env",))
    assert [finding.source for finding in layers.findings] == ["env"]
    assert layers.entries["OLLAMA_MODEL"].rejected == ()


# resolve() takes the environment as a mapping, so a caller can resolve another one.
def test_resolve_takes_an_environment_mapping(tmp_path: Path) -> None:
    env_file = tmp_path / "other.env"
    env_file.write_text("OLLAMA_MODEL=from-file\n")
    environ = {"PROMPTMEND_ENV": str(env_file), "PROMPT_PROVIDER": "ollama"}
    settings = ConfigLayers.resolve(environ).settings()
    assert (settings.provider, settings.ollama_model) == ("ollama", "from-file")


# Repair mode reports a line without '=' by number (never its text); strict mode skips it.
def test_repair_mode_reports_lines_without_equals(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"# note\n\nOLLAMA_MODEL=m\n{FAKE_KEY}\nexport\n")
    assert Settings.load().ollama_model == "m"
    layers = ConfigLayers.resolve(strict=False)
    file = f"file:{env_file}"
    assert layers.findings == (
        Finding(file, "line 4 of .env has no '=' and was ignored"),
        Finding(file, "line 5 of .env has no '=' and was ignored"),
    )
    assert "cdcd" not in repr(layers.findings)
    assert layers.settings().ollama_model == "m"


# The PROMPTMEND_ENV file that is not UTF-8 is a finding in repair mode, which falls back to
# the defaults (strict mode refuses it, see test_strict_mode_refuses_undecodable_env).
def test_repair_mode_reports_undecodable_env_file(tmp_path: Path) -> None:
    (tmp_path / ".env").write_bytes(b"OLLAMA_MODEL=\xff\xfe\n")
    layers = ConfigLayers.resolve(strict=False)
    assert layers.findings == (
        Finding(
            f"file:{tmp_path / '.env'}",
            "the .env named by PROMPTMEND_ENV is not UTF-8 text; save it as UTF-8",
        ),
    )
    assert layers.entries["OLLAMA_MODEL"].source == "default"


# A .env saved with a UTF-8 byte order mark (Windows Notepad) keeps its first key (#32).
def test_env_with_byte_order_mark(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_bytes(b"\xef\xbb\xbfPROMPT_EXTRA_PATTERNS=CUST-\\d{6}\nOLLAMA_MODEL=m\n")
    assert Settings.load().extra_patterns == r"CUST-\d{6}"
    assert ConfigLayers.resolve(strict=False).findings == ()
    assert read_env_file(path) == {
        "PROMPT_EXTRA_PATTERNS": r"CUST-\d{6}",
        "OLLAMA_MODEL": "m",
    }


# A .env that is not UTF-8 stops strict mode with an error naming the problem, not a value
# (#32).
def test_strict_mode_refuses_undecodable_env(tmp_path: Path) -> None:
    (tmp_path / ".env").write_bytes("OLLAMA_MODEL=secret-ish\n".encode("utf-16"))
    with pytest.raises(
        ValueError,
        match=r"^the \.env named by PROMPTMEND_ENV is not UTF-8 text; save it as UTF-8$",
    ):
        Settings.load()


# An unquoted value cut at ` #` keeps dotenv's comment meaning. Repair mode reports the cut
# only for the free-text settings where '#' may be data (a regex, the persona), naming the
# setting only; elsewhere ` # note` is an ordinary comment (#32).
def test_repair_mode_reports_a_value_cut_at_a_comment(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "PROMPT_EXTRA_PATTERNS=ticket #\\d{5};CUST-\\d{6}\n"
        'OPENROUTER_ENDPOINT="openai" # quoted, so not cut\n'
        "LMSTUDIO_MODEL=model#v2\n"
        "OLLAMA_MODEL=qwen3:8b  # a note\n"
        "PROMPT_TIMEOUT_SECONDS=45 # seconds\n"
        "PROMPT_PERSONA=I am #1 here\n"
        "NOT_A_SETTING=x # y\n"
    )
    # A cut gate pattern fails closed; repair mode falls back to the default (no patterns).
    with pytest.raises(ValueError, match=r"^the value of PROMPT_EXTRA_PATTERNS was cut"):
        Settings.load()
    layers = ConfigLayers.resolve(strict=False)
    settings = layers.settings()
    assert settings.extra_patterns == ""
    assert settings.persona == "I am"
    assert (settings.ollama_model, settings.timeout) == ("qwen3:8b", 45)
    source = f"file:{tmp_path / '.env'}"
    assert layers.findings == tuple(
        Finding(source, f"the value of {key} was cut at ' #' (a comment); quote the value")
        for key in ("PROMPT_EXTRA_PATTERNS", "PROMPT_PERSONA")
    )


# A rejected value that matches one of the user's PROMPT_EXTRA_PATTERNS is never quoted, even
# in the error raised while the settings load (#32).
def test_rejected_value_matching_a_user_pattern_is_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", "falcon")
    monkeypatch.setenv("PROMPT_TIMEOUT_SECONDS", "falcon")
    with pytest.raises(ValueError, match="PROMPT_TIMEOUT_SECONDS must be") as exc:
        Settings.load()
    assert "falcon" not in str(exc.value)
    assert "<redacted, 6 chars>" in str(exc.value)
    findings = ConfigLayers.resolve(strict=False).findings
    assert findings
    assert all("falcon" not in f.message for f in findings)


# PROMPT_OUTPUT (#134): paste by default, paste or clipboard in any case, anything else names
# the variable.
@pytest.mark.parametrize(("raw", "expected"), [("paste", "paste"), ("CLIPBOARD", "clipboard")])
def test_output_parsing(monkeypatch: pytest.MonkeyPatch, raw: str, expected: str) -> None:
    assert resolved_settings().output == "paste"
    monkeypatch.setenv("PROMPT_OUTPUT", raw)
    assert resolved_settings().output == expected


@pytest.mark.parametrize("raw", ["", "copy", "both"])
def test_output_parsing_rejects_other_values(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("PROMPT_OUTPUT", raw)
    with pytest.raises(
        ValueError, match=f"^PROMPT_OUTPUT must be paste or clipboard, got '{raw}'$"
    ):
        resolved_settings()


# --output beats PROMPT_OUTPUT either way; None and `default` keep it; a bad value is refused.
def test_output_override(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolved_settings().for_call("standard", output="clipboard").output == "clipboard"
    monkeypatch.setenv("PROMPT_OUTPUT", "clipboard")
    settings = resolved_settings()
    assert settings.for_call("pro", output="paste").output == "paste"
    assert settings.with_overrides(output="default").output == "clipboard"
    assert settings.with_overrides().output == "clipboard"
    with pytest.raises(ValueError, match=r"^--output must be paste or clipboard or default"):
        settings.with_overrides(output="copy")


_URL_SETTINGS = [n for n in env_names() if n.endswith("_BASE_URL")]


def test_every_base_url_setting_is_checked() -> None:
    assert _URL_SETTINGS == [
        "OLLAMA_BASE_URL",
        "OPENROUTER_BASE_URL",
        "LMSTUDIO_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "OPENAI_BASE_URL",
    ]


# #368: urlsplit() or .port raises on these, which surfaced later as a doctor traceback. A URL
# may carry a password, so the error names the setting and never quotes the value.
@pytest.mark.parametrize(
    "raw",
    [
        "http://[::1",
        "http://[::1:11434/v1",
        "http://user:hunter2@[::1",
        "http://[not-an-ip]:1234",
        "http://host:99999",
        "http://host:abc",
        "http://[::1]:x",
        "",
        "127.0.0.1:11434",
        "ftp://host/v1",
        "http://",
        "http://:1234/v1",
    ],
)
@pytest.mark.parametrize("name", _URL_SETTINGS)
def test_malformed_base_url_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, raw: str
) -> None:
    monkeypatch.setenv(name, raw)
    with pytest.raises(
        ValueError, match=f"^{name} must be an http:// or https:// URL with a valid host and port$"
    ):
        resolved_settings()


@pytest.mark.parametrize(
    "raw",
    ["http://[::1]:11434", "http://127.0.0.1:1234/v1", "https://relay.example", "HTTP://h:1/"],
)
@pytest.mark.parametrize("name", _URL_SETTINGS)
def test_base_url_is_accepted(monkeypatch: pytest.MonkeyPatch, name: str, raw: str) -> None:
    monkeypatch.setenv(name, raw)
    settings = resolved_settings()
    assert getattr(settings, name.lower()) == raw


def test_malformed_base_url_is_a_repair_finding(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("OLLAMA_BASE_URL=http://user:hunter2@[::1\n")
    layers = ConfigLayers.resolve(strict=False)
    messages = [f.message for f in layers.findings]
    assert any("OLLAMA_BASE_URL must be" in m for m in messages)
    assert not any("hunter2" in m for m in messages)
    assert layers.settings().ollama_base_url == "http://127.0.0.1:11434"
