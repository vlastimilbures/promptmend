import base64
import random
import re
import string
import time
from collections.abc import Iterable
from typing import Any

import pytest
from gate_corpus import _B64_JSON, _BODY, _FAKE, _HTTP_CLI, _PW, MUST_DETECT, MUST_PASS

from promptmend.redaction import compile_extra, is_bare_token, safe_repr, scan, scan_draft


# scan() flags a Luhn-valid payment card number.
def test_detects_payment_card() -> None:
    assert "payment_card" in scan("card 4111 1111 1111 1111")


# scan() does not flag a digit run that fails the Luhn checksum.
def test_ignores_non_luhn_digit_run() -> None:
    assert "payment_card" not in scan("order id 1234 5678 9012 3456")


# scan() flags an email address.
def test_detects_email() -> None:
    assert "email" in scan("contact john.doe@example.com")


# scan() flags a confidentiality label like "CONFIDENTIAL".
def test_detects_confidential_label() -> None:
    assert "confidential_label" in scan("This is CONFIDENTIAL material")


# scan() flags a Vietnamese national ID number.
def test_detects_vietnam_id() -> None:
    assert "vietnam_id_12" in scan("ID 012345678901")


# scan() flags a 9-digit Vietnamese ID only alongside a context keyword.
def test_detects_vietnam_id_9_with_context() -> None:
    assert "vietnam_id_9" in scan("CMND so 123456789")


# scan() does not flag a bare 9-digit number with no ID context.
def test_ignores_bare_9_digit_number() -> None:
    assert scan("123456789") == []


# scan() does not flag a large plain number like a formatted amount.
def test_ignores_large_plain_number() -> None:
    assert scan("budget is 1,500,000,000 VND") == []


# scan() flags an AWS access key ID.
def test_detects_aws_access_key() -> None:
    assert "aws_access_key" in scan("key AKIAIOSFODNN7EXAMPLE")


# scan() flags a JWT (assembled at runtime, like the fake keys below).
def test_detects_jwt() -> None:
    token = ".".join(
        [
            "eyJhbGciOiJIUzI1NiJ9",
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0",
            "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        ]
    )
    assert "jwt" in scan(f"auth header {token}")


# scan() flags PEM, OpenSSH and PGP private key headers.
@pytest.mark.parametrize(
    "kind", ["RSA PRIVATE KEY", "OPENSSH PRIVATE KEY", "PGP PRIVATE KEY BLOCK"]
)
def test_detects_pem_private_key(kind: str) -> None:
    assert "pem_private_key" in scan(f"-----BEGIN {kind}-----\nMIIB...")


# Text with no sensitive matches returns no findings.
def test_clean_text_has_no_findings() -> None:
    assert scan("Summarize the quarterly risk trend in plain terms") == []


# Text with a sensitive match returns findings.
def test_dirty_text_has_findings() -> None:
    assert scan("customer data for account 4111 1111 1111 1111") != []


# scan() flags each vendor key format, including ones with '-'/'_' after a short prefix.
@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("sk-or-v1-" + "0123456789abcdef" * 4, "openrouter_key"),
        ("sk-ant-api03-" + _BODY, "anthropic_key"),
        ("sk-proj-" + _BODY, "openai_key"),
        ("sk-" + _BODY, "openai_key"),
        ("sk_live_" + _BODY, "stripe_key"),
        ("ghp_" + _BODY + "ab", "github_token"),
        ("github_pat_11" + _BODY, "github_token"),
        ("glpat-" + _BODY[:20], "gitlab_token"),
        ("hf_" + _BODY[:34], "huggingface_token"),
        ("xoxb-1234-" + _BODY, "slack_token"),
        ("AIza" + _BODY[:35], "google_api_key"),
        ("xai-" + _BODY, "xai_key"),
    ],
)
def test_detects_vendor_keys(text: str, name: str) -> None:
    assert name in scan(f"use key {text} please")


# An OpenRouter or Anthropic key is reported under its own name, not also as an OpenAI key.
def test_vendor_keys_are_not_double_reported_as_openai() -> None:
    assert "openai_key" not in scan("sk-or-v1-" + "0123456789abcdef" * 4)
    assert "openai_key" not in scan("sk-ant-api03-" + _BODY)


# The longest real-shaped secrets are still caught now that every repeat is bounded: a JWS
# whose header carries an x5c certificate chain (App Store Server API style, ~5.5k chars), a
# large payload, an RS512/4096-bit signature, and long vendor keys and bearer tokens.
@pytest.mark.parametrize(
    ("text", "name"),
    [
        (
            ".".join(["eyJ" + "a1B2-c3_D" * 600, "eyJ" + "x9Y8z7" * 2_000, "s1-G_" * 137]),
            "jwt",
        ),
        ("sk-or-v1-" + "0123456789abcdef" * 4, "openrouter_key"),
        ("sk-ant-api03-" + _BODY * 3 + "-AAAA", "anthropic_key"),
        ("sk-proj-" + _BODY * 5, "openai_key"),
        ("github_pat_11" + _BODY * 3, "github_token"),
        ("Bearer " + _BODY * 60, "bearer_token"),
        ("Bearer " + "a" * 3_000 + "-" + "b" * 3_000, "bearer_token"),
    ],
    ids=["jwt-x5c", "openrouter", "anthropic", "openai-proj", "github-pat", "bearer", "bearer-6k"],
)
def test_detects_longest_real_secrets(text: str, name: str) -> None:
    assert name in scan(f"use {text} please")


# The bounded jwt, bearer_token and pem_private_key patterns flag everything the unbounded
# ones before #36 flagged, at any length: a bound only stops the traversal of what search()
# does not need, and a run longer than a bound counts as a match.
_UNBOUNDED = {
    "jwt": r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b",
    "bearer_token": r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}\b",
    "pem_private_key": r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----",
}
_SIG = "s1-G_" * 137


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Bearer " + "a" * 5_000, "bearer_token"),
        ("Bearer" + " " * 40 + _BODY, "bearer_token"),
        ("Bearer\n" + "\t" * 200 + _BODY, "bearer_token"),
        (".".join(["eyJ" + "a1B2" * 10, "eyJ" + "x9Y8" * 4_300, _SIG]), "jwt"),
        (".".join(["eyJ" + "a1B2" * 2_250, "eyJ" + "x9Y8" * 10, _SIG]), "jwt"),
        ("Bearer " + ".".join(["eyJ" + "a1B2" * 10, "eyJ" + "x9Y8" * 4_300, _SIG]), "jwt"),
        ("-----BEGIN " + "ENCRYPTED " * 7 + "PRIVATE KEY-----", "pem_private_key"),
    ],
    ids=[
        "bearer-5k-alnum",
        "bearer-40-spaces",
        "bearer-200-tabs",
        "jwt-17k-payload",
        "jwt-9k-header",
        "bearer-jwt-17k",
        "pem-70-label",
    ],
)
def test_bounded_patterns_flag_what_unbounded_ones_did(text: str, name: str) -> None:
    assert re.search(_UNBOUNDED[name], text)
    assert name in scan(f"use {text} please")


# Every repeat in a built-in pattern has an upper bound, as the comment on _RULES says:
# an unbounded one is tried at every start position and makes a long run quadratic.
def test_builtin_patterns_have_no_unbounded_repeat() -> None:
    import re._constants as sre
    import re._parser as parser

    from promptmend.redaction import _RULES

    def unbounded(items: Iterable[tuple[Any, Any]]) -> bool:
        for op, av in items:
            if op in (sre.MAX_REPEAT, sre.MIN_REPEAT, sre.POSSESSIVE_REPEAT):
                if av[1] == sre.MAXREPEAT or unbounded(av[2]):
                    return True
            elif op in (sre.SUBPATTERN, sre.ASSERT, sre.ASSERT_NOT):
                if unbounded(av[-1]):
                    return True
            elif (op is sre.ATOMIC_GROUP and unbounded(av)) or (
                op is sre.BRANCH and any(unbounded(b) for b in av[1])
            ):
                return True
        return False

    flagged = [
        r.name for r in _RULES if unbounded(parser.parse(r.pattern.pattern, r.pattern.flags))
    ]
    assert flagged == []


# The short jwt and bearer_token patterns add no false positives of their own: a JWT's payload
# is base64url JSON too (eyJ), and a Bearer token holds a letter, digit or underscore within
# its first 16 characters.
@pytest.mark.parametrize(
    ("text", "name"),
    [
        (f"cache file {_B64_JSON}.jsonl_backup saved", "jwt"),
        (f"{_B64_JSON}.payload_here_xx", "jwt"),
        ("Bearer\n----------------", "bearer_token"),
        ("Bearer ................ 12", "bearer_token"),
    ],
    ids=["jsonl-backup", "plain-payload", "bearer-dashes", "bearer-dots"],
)
def test_short_patterns_add_no_false_positive(text: str, name: str) -> None:
    assert name not in scan(text)


# Short or prose-like near misses are not flagged as keys.
@pytest.mark.parametrize("text", ["sk-learn is a library", "the ghp_ prefix", "AIza short"])
def test_ignores_key_near_misses(text: str) -> None:
    assert scan(text) == []


# scan() flags credentials embedded in a URL.
def test_detects_url_credentials() -> None:
    assert "url_credentials" in scan("dsn postgres://app:s3cretpw@db.internal:5432/x")


# A URL without a user:password part is not flagged.
def test_ignores_url_without_credentials() -> None:
    assert scan("see https://example.com:8080/path") == []


# scan() flags a password or token assignment whose value looks like a secret, including
# env-style names with a prefix, JSON keys and the AWS secret key. Values are assembled at
# runtime so no secret-shaped literal sits in the repo.
_VALUE = "a1b2c3" * 2


@pytest.mark.parametrize(
    "name",
    [
        "password=",
        "API_KEY: ",
        "DB_PASSWORD=",
        "client_secret: ",
        "access_token=",
        '"password": ',
        "AWS_SECRET_ACCESS_KEY=",
        "export GITHUB_TOKEN=",
    ],
)
def test_detects_secret_assignment(name: str) -> None:
    assert "secret_assignment" in scan(f"{name}'{_VALUE}'")


# Prose after "token:", or a longer word that merely contains a key name, is not a secret.
@pytest.mark.parametrize(
    "text",
    [
        "token: explanation of the design",
        "tokenizer: bert-base-2",
        "token_count=12345678",
        "max_tokens=24000000",
        "passwords: see policy doc",
    ],
)
def test_ignores_secret_assignment_near_misses(text: str) -> None:
    assert scan(text) == []


# A dot-separated card number is still a card.
def test_detects_dotted_payment_card() -> None:
    assert "payment_card" in scan("card 4111.1111.1111.1111")


# User-defined patterns are reported by position, never by pattern text.
def test_extra_patterns_reported_by_position() -> None:
    extra = compile_extra("project[- ]falcon; CUST-\\d{6}")
    assert scan("status of Project Falcon for CUST-123456", extra) == ["custom_1", "custom_2"]


# Empty entries in PROMPT_EXTRA_PATTERNS are skipped.
def test_extra_patterns_skip_empty_entries() -> None:
    assert compile_extra(" ; ;") == ()


# An invalid user regex raises ValueError naming its position, not its text, with the
# custom_N name a finding of that entry gets (both count the non-empty entries from 1).
def test_extra_patterns_invalid_regex() -> None:
    with pytest.raises(ValueError, match=r"entry 2 \(custom_2\) is not") as exc:
        compile_extra("ok;secret[")
    assert "secret" not in str(exc.value)


# scan() flags a Bearer token.
def test_detects_bearer_token() -> None:
    assert "bearer_token" in scan("Authorization: Bearer abcdefghijklmnop1234")


# scan() flags confidentiality labels in English and Vietnamese.
def test_detects_confidentiality_label_variants() -> None:
    for text in (
        "marked RESTRICTED",
        "for internal only use",
        "t\u00e0i li\u1ec7u mật",
        "l\u01b0u h\u00e0nh nội bộ",
    ):
        assert "confidential_label" in scan(text)


# scan() returns every matching finding, not just the first.
def test_scan_returns_multiple_findings() -> None:
    findings = scan("CONFIDENTIAL: contact john.doe@example.com about card 4111 1111 1111 1111")
    assert {"confidential_label", "email", "payment_card"} <= set(findings)


# A Luhn-failing digit run before a real card must not hide the card: scan() checks
# every candidate match, not just the first one.
def test_detects_card_after_non_luhn_digit_run() -> None:
    assert "payment_card" in scan("order 1234 5678 9012 3456, card 4111 1111 1111 1111")


# A Luhn-failing digit run after a real card is irrelevant to the finding.
def test_detects_card_before_non_luhn_digit_run() -> None:
    assert "payment_card" in scan("card 4111 1111 1111 1111, order 1234 5678 9012 3456")


# Separators copied from web pages and PDFs cannot split a card number: no-break space,
# zero-width space, soft hyphen, variation selectors, Hangul fillers and fullwidth digits are
# folded before scanning.
@pytest.mark.parametrize(
    "text",
    [
        "card 4111\u00a01111\u00a01111\u00a01111",
        "card 4111\u200b1111\u200b1111\u200b1111",
        "card 4111\u00ad1111\u00ad1111\u00ad1111",
        "card 4111\ufe0f1111\ufe0f1111\ufe0f1111",
        "card 4111\U000e01011111\U000e01011111\U000e01011111",
        "card 4111\u31641111\u31641111\u31641111",
        "card 4111\uffa01111\uffa01111\uffa01111",
        "card 4111\u034f1111\u034f1111\u034f1111",
        "card 4111\u180b1111\u180b1111\u180b1111",
        "card 4111\u17b41111\u17b41111\u17b41111",
        "card 4111\ufff01111\ufff01111\ufff01111",
        "card 4111\U000e02001111\U000e02001111\U000e02001111",
        "card 4111\u28001111\u28001111\u28001111",
        # Fullwidth digits U+FF10..FF19.
        "card "
        + "4111 1111 1111 1111".translate({ord(d): ord(d) + 0xFF10 - 0x30 for d in "0123456789"}),
    ],
)
def test_detects_card_behind_unicode_separators(text: str) -> None:
    assert "payment_card" in scan(text)


# Published test numbers, one or more per brand in redaction._CARD_BRANDS (#397).
BRAND_TEST_CARDS = [
    pytest.param("4222222222222", id="visa-13"),
    pytest.param("4111111111111111", id="visa-16"),
    pytest.param("4111111111111111110", id="visa-19"),
    pytest.param("5555555555554444", id="mastercard"),
    pytest.param("2223003122003222", id="mastercard-2-series"),
    pytest.param("378282246310005", id="amex-37"),
    pytest.param("343434343434343", id="amex-34"),
    pytest.param("6011111111111117", id="discover-6011"),
    pytest.param("6445644564456445", id="discover-644"),
    pytest.param("6510000000000000002", id="discover-65-19"),
    pytest.param("3530111333300000", id="jcb"),
    pytest.param("30569309025904", id="diners-305"),
    pytest.param("36227206271667", id="diners-36"),
    pytest.param("38520000023237", id="diners-38"),
    pytest.param("6200000000000005", id="unionpay"),
]


def _grouped(digits: str) -> str:
    return " ".join(digits[k : k + 4] for k in range(0, len(digits), 4))


# A real card is found unseparated (it has a brand's prefix and length) and grouped.
@pytest.mark.parametrize("digits", BRAND_TEST_CARDS)
def test_detects_each_card_brand(digits: str) -> None:
    assert "payment_card" in scan(f"card {digits}")
    assert "payment_card" in scan(f"card {_grouped(digits)}")


# An unseparated Luhn-valid run with no brand's prefix and length is not a card (#397); the
# same digits grouped still are, as before.
@pytest.mark.parametrize(
    "digits",
    [
        pytest.param("1234567812345670", id="no-brand-prefix"),
        pytest.param("3700000000000007", id="amex-prefix-16-digits"),
        pytest.param("550000000000004", id="mastercard-prefix-15-digits"),
    ],
)
def test_unseparated_luhn_run_needs_a_brand(digits: str) -> None:
    assert "payment_card" not in scan(f"id {digits}")
    assert "payment_card" in scan(f"id {_grouped(digits)}")


def _luhn_number(prefix: str, length: int) -> str:
    """``prefix`` padded with zeros to ``length`` digits, the last one the Luhn check digit."""
    body = prefix.ljust(length - 1, "0")
    doubled = (int(ch) * (2 - k % 2) for k, ch in enumerate(reversed(body)))
    total = sum(d - 9 if d > 9 else d for d in doubled)
    return body + str(-total % 10)


# The edges of each brand's prefix range and its lengths, on Luhn-valid unseparated runs.
@pytest.mark.parametrize(
    ("prefix", "length", "card"),
    [
        ("4", 13, True),
        ("4", 15, False),
        ("4", 16, True),
        ("4", 17, False),
        ("4", 18, False),
        ("4", 19, True),
        ("50", 16, False),
        ("51", 16, True),
        ("55", 16, True),
        ("56", 16, False),
        ("2220", 16, False),
        ("2221", 16, True),
        ("2720", 16, True),
        ("2721", 16, False),
        ("34", 15, True),
        ("34", 16, False),
        ("35", 15, False),
        ("37", 15, True),
        ("6011", 16, True),
        ("6012", 16, False),
        ("643", 16, False),
        ("644", 16, True),
        ("649", 19, True),
        ("65", 15, False),
        ("65", 16, True),
        ("3527", 16, False),
        ("3528", 16, True),
        ("3589", 19, True),
        ("3590", 16, False),
        ("300", 14, True),
        ("305", 19, True),
        ("306", 14, False),
        ("3095", 14, True),
        ("3096", 14, False),
        ("36", 13, False),
        ("36", 14, True),
        ("38", 14, True),
        ("39", 14, True),
        ("62", 15, False),
        ("62", 16, True),
        ("63", 16, False),
    ],
)
def test_card_brand_edges(prefix: str, length: int, card: bool) -> None:
    assert ("payment_card" in scan(f"id {_luhn_number(prefix, length)}")) is card


# A 13+ digit run is not a card's group: a timestamp and a number next to it are not a grouped
# card, though 17327000000001354 and 13541732700000000 pass Luhn.
@pytest.mark.parametrize(
    "text",
    [
        "ts=1732700000000 1354",
        "ts=1732700000000-1354",
        "ts=1732700000000\n1354",
        "ts=1354 1732700000000",
        "12 1354 1732700000000 12",
    ],
)
def test_long_run_is_not_a_card_group(text: str) -> None:
    assert "payment_card" not in scan(text)


# A card wrapped after its 13th digit has a brand's prefix and length, so it is still found.
@pytest.mark.parametrize("text", ["4111111111111\n111", "4111111111111 111", "37828224631000 5"])
def test_detects_card_with_a_long_first_group(text: str) -> None:
    assert "payment_card" in scan(text)


# Digits of another script that NFKC does not fold (Arabic-Indic, Devanagari) still carry the
# brand's prefix.
@pytest.mark.parametrize("zero", [0x0660, 0x06F0, 0x0966], ids=hex)
def test_card_brand_in_other_digit_scripts(zero: int) -> None:
    script = str.maketrans("0123456789", "".join(chr(zero + n) for n in range(10)))
    assert "payment_card" in scan("4111111111111111".translate(script))
    assert "payment_card" not in scan("1234567812345670".translate(script))


# Millisecond timestamps and long IDs in logs are rarely blocked as cards (#397: 10% before).
def test_timestamps_and_ids_are_rarely_cards() -> None:
    rng = random.Random(397)  # noqa: S311 - test data, not a secret
    stamps = [rng.randint(1_577_836_800_000, 2_082_758_399_999) for _ in range(10_000)]
    ids = [rng.randint(10**17, 10**18 - 1) for _ in range(10_000)]
    stamp_hits = sum("payment_card" in scan_draft(f"ts={n}") for n in stamps)
    id_hits = sum("payment_card" in scan_draft(f'{{"id": {n}}}') for n in ids)
    # Measured: 0 timestamps (no 13-digit brand starts with 1 or 2) and about 0.7% of IDs.
    # A brand table a little too wide gives 130 or more ID hits.
    assert stamp_hits < 50  # 0.5%
    assert id_hits < 120  # 1.2%


# A zero-width space inside a vendor key does not hide it.
def test_detects_key_split_by_zero_width_space() -> None:
    key = "sk-ant-" + "\u200b".join("a" * 30)
    assert "anthropic_key" in scan(key)


# Normalization only adds findings: a raw-text match still counts.
def test_custom_pattern_matches_raw_text() -> None:
    assert scan("\uff21BC", compile_extra("\uff21BC")) == ["custom_1"]


# scan() stays linear on long runs that used to make the email, URL and secret patterns
# quadratic (80k chars took 15 s and froze Espanso). CPU time, not wall time, so a busy
# machine cannot fail it; a quadratic pattern still takes many times the budget.
# Explicit ids: a 200k-char node id breaks Windows, where pytest puts it in an env var.
@pytest.mark.parametrize(
    "text",
    [
        "a." * 100_000,
        "a-" * 100_000,
        "Bearer " + "a." * 100_000,
        "token=" * 30_000,
        "_token='" * 30_000,
        "-----BEGIN " + "A " * 100_000,
        "4\ufe0f" * 100_000,
        "curl " * 40_000,
        "curl -u " * 25_000,
        "password is " * 16_000,
        "m\u1eadt kh\u1ea9u " * 20_000,
        "Basic " + "A" * 200_000,
        "1\n" * 100_000,
        "1  " * 66_000,
        "1\u2013" * 100_000,
        "CZ65" + " 0" * 100_000,
        "aToken" * 30_000,
        "&sig=" * 40_000,
        "AccountKey=" * 20_000,
        "password a " * 20_000,
        "m\u1eadt kh\u1ea9u a " * 20_000,
        "password" + " " * 200_000,
        "'password' => " * 15_000,
        "curl \\\n" * 40_000,
        "CZ65-0-" * 30_000,
        "1/" * 100_000,
        "aPASSWORD" * 20_000,
        "-u a:b " * 30_000,
        "curl\n-u a:b\n" * 17_000,
        "curlx -u a:b " * 16_000,
        "\n**Confidential" * 15_000,
        "Classification: " * 12_000,
        "a@b.cd " * 30_000,
        "\n- confidential " * 12_000,
        "tài liệu " * 25_000,
        "[confidential " * 15_000,
        "eyJ-" * 50_000,
        "eyJa.eyJb." * 20_000,
        "sk-" * 66_000,
        "ghp_" * 50_000,
        "xoxb-" * 40_000,
        "Bearer -" * 25_000,
        "password>1" * 20_000,
        "ya29.dp.st." * 18_000,
        "a@" + "a." * 25_000,
        "a@b.cd:" + "a/" * 25_000,
        "a@b.cd:a/a " * 5_000,
        "a2@b.cd," * 6_000,
        "password=<" + "a1-" * 17_000,
        "password=<a1-a1-a1-" * 2_600,
        "password=${A" * 4_000,
        "password=a" * 5_000,
        "password=a.a.a.a.a.a.a.a.a.a" * 1_800,
        "password is SHA-256-GCM-encode " * 6_000,
        "password is 8-to-64-characters-long- " * 5_000,
        "pass: " * 33_000,
        "user a " * 28_000,
        ("password (" + "a" * 40 + ")") * 4_000,
        "password -> a_a_a_a_a_a_a " * 7_000,
        "--a-a-a-" * 25_000,
        "--password " * 18_000,
        ("|" + " " * 30 + "password" + " " * 30) * 3_000,
        ("|password|" + "a1" * 32) * 2_700,
        "|a_a_" * 40_000,
        "password for a a a a " * 9_500,
        "password has been now changed to " * 6_000,
        "set the a a password for a a a a " * 6_000,
    ],
    ids=[
        "dots",
        "dashes",
        "bearer",
        "assignments",
        "prefixed-assignments",
        "pem",
        "selectors",
        "curl",
        "curl-u",
        "password-is",
        "mat-khau",
        "basic",
        "newline-digits",
        "double-spaced-digits",
        "en-dashed-digits",
        "iban",
        "camel-case",
        "sas",
        "azure",
        "password-words",
        "mat-khau-words",
        "assignment-spaces",
        "php-arrows",
        "curl-continuations",
        "iban-dashes",
        "slashed-digits",
        "compound-names",
        "user-options",
        "curl-then-options",
        "not-curl-options",
        "label-markdown",
        "classification-fields",
        "emails",
        "label-lines",
        "vn-label",
        "brackets",
        "jwt-starts",
        "jwt-segments",
        "key-prefixes",
        "github-prefixes",
        "slack-prefixes",
        "bearer-dashes",
        "xml-values",
        "service-prefixes",
        "long-host",
        "long-remote-path",
        "remote-paths",
        "email-list",
        "long-bracket-placeholder",
        "bracket-placeholders",
        "brace-placeholders",
        "code-values",
        "dotted-code-values",
        "word-descriptions",
        "number-descriptions",
        "pass",
        "pass-users",
        "parentheses",
        "arrow-names",
        "option-names",
        "options",
        "row-spaces",
        "row-values",
        "row-names",
        "changed-for",
        "changed-to",
        "verb-first",
    ],
)
def test_scan_is_fast_on_adversarial_input(text: str) -> None:
    started = time.process_time()
    scan_draft(text)
    assert time.process_time() - started < 2


# Error messages repeat a short, harmless value; anything that could be a secret is described.
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("abc", "'abc'"),
        ("", "''"),
        ("x" * 40, repr("x" * 40)),
        ("x" * 41, "<redacted, 41 chars>"),
        ("jane.doe@example.com", "<redacted, 20 chars>"),
        ("4111 1111 1111 1111", "<redacted, 19 chars>"),
        ("a=b", "<redacted, 3 chars; two .env lines may have run together>"),
    ],
)
def test_safe_repr(raw: str, expected: str) -> None:
    assert safe_repr(raw) == expected


@pytest.mark.parametrize(("text", "name"), MUST_DETECT)
def test_gate_corpus_detects(text: str, name: str) -> None:
    assert name in scan_draft(text)


@pytest.mark.parametrize("text", MUST_PASS)
def test_gate_corpus_passes(text: str) -> None:
    assert scan_draft(text) == []


def _generated_password(rng: random.Random) -> str:
    """Three groups of six letters, one a capital and one replaced by a digit."""
    chars = [rng.choice(string.ascii_lowercase) for _ in range(18)]
    capital, digit = rng.sample(range(18), 2)
    chars[capital] = chars[capital].upper()
    chars[digit] = rng.choice(string.digits)
    return "-".join("".join(chars[i : i + 6]) for i in (0, 6, 12))


# The shape password managers generate is found wherever a password is (#540): as an assigned
# value, in prose and next to an email address (a hard finding, unlike the address alone).
@pytest.mark.parametrize(
    ("draft", "name"),
    [
        ("Login: admin, password: {}", "secret_assignment"),
        ("the password is {}", "password_value"),
        ("login jane@example.com {}", "credential_pair"),
    ],
    ids=["assigned", "prose", "email"],
)
def test_detects_generated_passwords(draft: str, name: str) -> None:
    rng = random.Random(540)  # noqa: S311 - test data, not a secret
    passwords = [_generated_password(rng) for _ in range(2_000)]
    assert [p for p in passwords if name not in scan(draft.format(p))] == []


# The camelCase name boundary is case-sensitive: MYAPIKEY is one word, not MY + APIKEY, even
# though the pattern ignores case. Names that end a compound env name (PASSWORD, TOKEN,
# SECRET) match anywhere, but not as the start of a longer word.
def test_secret_name_boundaries() -> None:
    assert "secret_assignment" not in scan("rename MYAPIKEY=abc12345678 to X")
    assert "secret_assignment" in scan("rename myApiKey=abc12345678 to X")
    assert "secret_assignment" in scan("rename MYTOKEN=abc12345678 to X")
    assert "secret_assignment" not in scan("rename MYTOKENIZER=abc12345678 to X")


# bare_token is a whole-draft rule: a password-like word inside a sentence is left to the
# other patterns, and only the gate applies it (safe_repr still quotes a short setting value).
def test_bare_token_is_whole_draft_only() -> None:
    assert not is_bare_token(f"my vault entry {_PW}x is old")
    assert is_bare_token(_PW + "x")
    assert scan(_PW + "x") == []
    assert safe_repr(_PW + "x") == repr(_PW + "x")


# Single words that are too short, too long or of one character class are not tokens.
@pytest.mark.parametrize(
    "text", ["Ab1!x", "A" * 201 + "b1!", "abcdefgh1", "ABCD-1234", "Abcdefghij", "abc_def!x"]
)
def test_bare_token_needs_length_and_classes(text: str) -> None:
    assert not is_bare_token(text)


# An IBAN needs its country's length and a valid checksum; a broken one or an unknown
# country is not flagged.
@pytest.mark.parametrize(
    "text", ["CZ65 0800 0000 1920 0014 5398", "QQ65 0800 0000 1920 0014 5399", "DE89 3704 0044"]
)
def test_iban_needs_checksum_and_length(text: str) -> None:
    assert "iban" not in scan(text)


# Basic credentials that are not valid base64 or do not decode to user:password are ignored.
@pytest.mark.parametrize(
    "text",
    [
        "Basic " + base64.b64encode(b"no colon here").decode(),
        "Basic " + base64.b64encode(b"\xff\xfe:binary").decode(),
        "Basic abc=defgh",
    ],
)
def test_basic_auth_needs_user_password(text: str) -> None:
    assert "basic_auth" not in scan(text)


# -u belongs to curl only on the same logical line; a later line or another command is not curl.
@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        (f"{_HTTP_CLI} https://x \\\n  -H 'a: b' \\\n  -u admin:{_FAKE}", True),
        (f"{_HTTP_CLI} https://x\nssh -u admin:{_FAKE}", False),
        (f"curly -u admin:{_FAKE}", False),
        (f"tar -u admin:{_FAKE}", False),
    ],
    ids=["continued-twice", "next-line", "other-word", "other-command"],
)
def test_curl_user_needs_the_curl_command(text: str, flagged: bool) -> None:
    assert ("curl_user" in scan(text)) == flagged


# An email next to a date, a description or a word without digits is just an email (soft).
@pytest.mark.parametrize(
    "text",
    [
        "Send to jane@example.com, 2024-10-04 latest",
        "Invite jane@example.com, bob2@example.com",
        "Invite jane@example.com,bob2@example.com,eve3@example.com.",
        "Connect to jane@example.com:8080",
        "Ask jane@example.com, git@github.com:acme/app2.git is broken",
        "jane@example.com 2FA-enabled account",
        "Invite jane@example.com, 30-minute call",
        "Reply to jane@example.com: 5-star review",
        "Send jane@example.com, Q3-report",
        "Contact jane@example.com. 2nd-level support will answer.",
        "To: jane@example.com\nSOC2-report attached",
        "| jane@example.com | 3rd-floor | open |",
        "jane@example.com about the Q3 plan",
    ],
)
def test_email_without_password_is_soft(text: str) -> None:
    assert scan_draft(text) == ["email"]


# safe_repr() and redact_words() also describe a value that matches one of the user's
# PROMPT_EXTRA_PATTERNS once settings have loaded them (#32).
def test_safe_repr_honours_user_patterns(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import redaction
    from promptmend.config import Settings

    assert safe_repr("PRJ-12345") == "'PRJ-12345'"
    monkeypatch.setenv("PROMPT_EXTRA_PATTERNS", r"PRJ-\d+")
    Settings.load()
    assert safe_repr("PRJ-12345") == "<redacted, 9 chars>"
    assert redaction.redact_words("got PRJ-12345") == "got <redacted, 9 chars>"
    redaction.set_user_patterns(())
    assert safe_repr("PRJ-12345") == "'PRJ-12345'"


def test_looks_like_a_key_uses_the_users_patterns(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import redaction

    custom = "zz-falcon-1234"
    assert not redaction.looks_like_a_key(custom)
    monkeypatch.setattr(redaction, "_user_patterns", (re.compile("zz-falcon"),))
    assert redaction.looks_like_a_key(custom)
    # Showing PROMPT_EXTRA_PATTERNS itself never hides it behind its own pattern.
    assert not redaction.looks_like_a_key("zz-falcon", user_patterns=False)


# _normalize() returns ASCII text as is, without unicodedata (#312): exactly what the full
# fold gives, for every ASCII code point and for random ASCII strings (controls, tabs and
# newlines included), so the gate's findings cannot change.
def test_normalize_ascii_fast_path_equals_the_fold() -> None:
    from promptmend import redaction

    for code in range(128):
        assert redaction._fold(chr(code)) == chr(code) == redaction._normalize(chr(code))
    every = "".join(map(chr, range(128)))
    assert redaction._fold(every) == every
    rng = random.Random(312)  # noqa: S311 - test data, not a secret
    for _ in range(2000):
        text = "".join(chr(rng.randrange(128)) for _ in range(rng.randrange(1, 80)))
        assert redaction._fold(text) == text == redaction._normalize(text)


# The gate's findings for ASCII drafts are the same with the full fold in place of the fast
# path.
def test_scan_findings_unchanged_by_the_ascii_fast_path(monkeypatch: pytest.MonkeyPatch) -> None:
    from promptmend import redaction

    drafts = [
        "card 4111 1111 1111 1111",
        "contact john.doe@example.com\tCONFIDENTIAL\r\n",
        "IBAN DE89 3704 0044 0532 0130 00\x00\x1b[0m",
        "password: hunter2\x7f",
        "plain text, nothing to flag",
    ]
    fast = [scan_draft(d) for d in drafts]
    monkeypatch.setattr(redaction, "_normalize", redaction._fold)
    assert [scan_draft(d) for d in drafts] == fast
    assert any(fast)


# Non-ASCII text still takes the fold: fullwidth digits become ASCII, a zero-width space goes.
def test_normalize_folds_non_ascii() -> None:
    from promptmend import redaction

    assert redaction._normalize("\uff14\uff11\uff11\uff11\u200b") == "4111"


# secrets_only (a management command's error text) keeps the soft findings and still hides a
# secret, in one word or spread over several (#401).
def test_redact_message_secrets_only() -> None:
    from promptmend.redaction import redact_message

    path = "Permission denied: '/Volumes/Team/internal only/jane@example.com/x.yml'"
    assert redact_message(path, secrets_only=True) == path
    assert redact_message(path) != path
    key = "sk-or-v1-" + "ab12" * 8
    assert redact_message(f"bad value {key} here", secrets_only=True) == (
        f"bad value <redacted, {len(key)} chars> here"
    )
    spread = "the header was Bearer abcdefgh12345678 today"
    assert redact_message(spread, secrets_only=True).startswith("<redacted, ")
