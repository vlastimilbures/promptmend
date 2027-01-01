from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable, Collection
from typing import NamedTuple

# Patterns that suggest content should not leave the device for a cloud model.
# These are heuristics, not a guarantee: a draft blocked only for SOFT_FINDINGS can be sent
# once with --allow-flagged (-iok-), but false negatives are expected and the patterns
# should not be treated as a compliance control on their own.
#
# Every repeat is bounded ({1,64}, not +; tests/test_redaction.py checks each pattern): scan()
# tries each pattern at every position, so an unbounded class there makes a large clipboard
# quadratic and stalls Espanso before any request timeout applies. A value is matched only for
# its existence ({8}, not {8,}): search() needs no more, and nothing uses a match's span. A run
# that must be read whole (a JWT header, a PEM label) and is longer than its bound counts as a
# match, so a bound never hides a secret the unbounded pattern would have found.
#
# A secret name starts at a non-alphanumeric character; in camelCase, at an upper-case letter
# after a lower-case letter or digit (clientSecret, dbPassword); or, for the words that end a
# compound env name, anywhere (PGPASSWORD, GITHUBTOKEN, dbpassword). The camelCase lookarounds
# are case-sensitive even inside an IGNORECASE pattern, or MYAPIKEY would be MY + APIKEY.
_NAME_START = (
    r"(?:(?<![A-Za-z0-9])|(?-i:(?<=[a-z0-9])(?=[A-Z]))"
    r"|(?<=[A-Za-z0-9])(?=(?:password|passwd|secret|token)(?![a-z])))"
)
_PW_WORDS = r"(?:password|passwd|passphrase|pwd)"
_KEY_WORDS = (
    r"(?:secret[_-]?access[_-]?key|(?:secret|private|signing|encryption|account|access|master)"
    r"[_-]?key(?:[_-]?base)?|client[_-]?secret|secret|api[_-]?key"
    r"|(?:auth|access|refresh)[_-]?token|token)"
)
# Plus DB_PASS, smtp_pass and the like: other names ending in _pass are counters or steps
# (num_pass, forward_pass, proxy_pass). A bare PASS counts before "=" only ("--- PASS: TestLogin2"
# is a test result), and not with a count, a shell expression or an escape code as its value.
_PW_NAMES = (
    rf"(?:{_PW_WORDS}"
    r"|(?:db|sql|mysql|postgres|pg|redis|mongo|rabbitmq|smtp|e?mail|ftp|ssh|ldap|wp|admin|root|sudo"
    r"|user|auth)_pass"
    r"|(?<!_)(?-i:PASS)(?=\s{0,32}=\s{0,32}+[\"']?+(?!\d{1,5}\b|[$\\])))"
)
# name: value, name = "value", "name": "value", 'name' => 'value' (PHP), name := "value" (Go),
# define('NAME', 'value'), environ["NAME"] = "value", {\"name\":\"value\"} (JSON in a string),
# **name:** value, *name*: value and `name`: value (Markdown). A comma counts only after a quote.
_QUOTE = r"\\{0,3}[\"']"
_MARKUP = r"(?:[*`]{1,2}|__)?"
_ASSIGN = (
    rf"(?:{_QUOTE}\]?\s{{0,32}}(?:=>|:=|[:=,])|\]?{_MARKUP}\s{{0,32}}(?:=>|:=|[:=]){_MARKUP})"
    rf"\s{{0,32}}(?:{_QUOTE})?"
)
# The value must contain a digit, so prose such as "token: explanation" does not trip it.
_WITH_DIGIT = r"(?=[^\s\"']{0,256}\d)"
# A key or token also contains a letter, unlike a count or an ID (maxToken: 16384000).
_WITH_LETTER = r"(?=[^\s\"']{0,256}[A-Za-z])"
# <name>value</name>: the value ends at the closing tag, so its digit and letter are looked for
# before the next "<".
_ELEMENT_DIGIT = r"(?=[^\s<]{0,256}\d)"
_ELEMENT_LETTER = r"(?=[^\s<]{0,256}[A-Za-z])"
_ELEMENT_END = r"(?:</|[^\s<])"
# A password in prose is not a description of one: a word and an ending ("is base64-encoded",
# "is AES-256-GCM-encrypted") or a number and a unit ("is 6-digit", "is 8-to-64-characters-long").
# Generated passwords have hyphens too (three groups of six letters), so both lists are closed and
# lower case, and the description is the whole value. After "=", "=>" or a quote the value is data,
# not prose, and counts as a password.
_WORD_ENDINGS = (
    r"(?:based|derived|enabled|encoded|encrypted|generated|hashed|protected|salted|signed)"
)
_UNITS = (
    r"(?:bit|byte|char|character|digit|letter|symbol|word|hour|day|week|month|year)s?"
    r"(?:-(?:long|old))?"
)
_NOT_A_DESCRIPTION = (
    r"(?!(?<![=>\"'])(?<![=>]\s)[*_`(]{0,3}(?:"
    rf"[A-Za-z0-9]{{1,10}}(?:[-/](?:\d{{1,4}}|[A-Za-z]{{2,4}}\d{{0,3}})){{0,2}}-(?-i:{_WORD_ENDINGS})"
    rf"|\d{{1,4}}(?:\+|(?:-|-to-|\u2013)\d{{1,4}})?-(?-i:{_UNITS})"
    r")[*_`\\.,:;?)\]]{0,4}(?![^\s\"']))"
)
# Next to an email address, "Q3-report", "2nd-level" and "30-minute" are words. One hyphen only,
# and a first part shorter than the groups of generated passwords.
_NOT_A_COMPOUND = (
    r"(?![*_`(]{0,3}(?:\d{1,4}[A-Za-z]{0,2}|[A-Za-z]{1,3}\d{1,2}[A-Za-z]?)-[a-z]{3,20}"
    r"[*_`\\.,:;?)\]]{0,4}(?![^\s\"']))"
)

# The end of a value that is read whole: closing punctuation, then a space, a quote or the end of
# the text, or a closing XML tag.
_VALUE_END = r"(?:</|[\\.,:;?)\]}>`|]{0,3}(?![^\s\"']))"
# ${NAME}, $NAME and <your-key-1>. ${NAME:-default} may hold a real default, and <...> counts only
# with words and short numbers in it, not with a pasted key.
_PLACEHOLDER = (
    r"(?:\$\{[A-Za-z_]\w{0,64}\}|(?-i:\$[A-Z_][A-Z0-9_]{0,64})"
    r"|<[A-Za-z]{0,20}\d{0,3}(?:[_-][A-Za-z]{0,20}\d{0,3}){0,8}>)"
)
# A value that is wholly a placeholder, or that starts as code does: hash_password(pw1),
# config.tokens[0]. Code only without a quote or an XML tag before it: "Winter2026(x" is a string.
# The [=>] is the rest of a ":=" or "=>" that _ASSIGN read as one character.
_NOT_A_REFERENCE = (
    rf"(?![=>]?(?:{_PLACEHOLDER}{_VALUE_END}"
    r"|(?<![\"'>])[A-Za-z_]\w{0,64}(?:\.[A-Za-z_]\w{0,64}){0,8}[(\[]))"
)

# The looser ways to write a password (#550) sit next to text that names an algorithm, a way to
# log in, a column or a test instead: "password -> SHA256", "| Password | OAuth2 |",
# "| password | password_hash2 |", "pass: TestLogin2".
# So those rules skip a value that is wholly such a name.
_NOT_A_NAME = (
    r"(?![*_`(]{0,3}(?:"
    r"(?:hmac-)?(?:sha-?\d{1,3}(?:[-/]\d{3})?|md5|blake\d[a-z]?)(?:sum)?|pbkdf2(?:-[\w-]{1,20})?"
    r"|argon2(?:id|i|d)?|bcrypt\d?[a-z]?|base(?:32|58|64)(?:url)?|aes-?\d{3}(?:-[a-z]{3})?"
    r"|(?:oauth-?2(?:\.\d)?|saml2|fido2|2fa)(?:/\w{1,20})?"
    r"|(?-i:[a-z]{1,20}(?:_[a-z0-9]{1,20}){1,6})"
    r"|(?-i:[Tt]est(?=[_A-Z/]))[\w./:-]{1,100}|tests?/[\w./:-]{1,100}"
    rf")[*_]{{0,3}}{_VALUE_END})"
)
# Words before "pass:" that make it a password and not a result, a round or a ticket ("first
# pass: 2026-10-04", "boarding pass: AB1234"). Else it opens a line or follows a separator, or a
# user name does: "login: admin pass: ...".
_LEAD_IN = (
    r"(?:(?<![^\n])[ \t>*+\u2022-]{0,8}(?:\d{1,3}[.)][ \t]{1,4})?|[,;|/({\[][ \t]{0,4}"
    r"|(?<![A-Za-z0-9])(?:(?:account|admin|database|db|e?mail|ftp|login|my|new|root|server|smtp|ssh"
    r"|sudo|temp|temporary|the|user|vpn|wi-?fi|and)[ \t]{1,4}"
    r"|(?:login|user(?:[ _]?name)?)[ \t]{0,4}[:=]?[ \t]{0,4}[^\s:=]{1,64}[ \t]{1,4}"
    r"(?:-[ \t]{1,4})?))"
)

# user@host, where the host's last label starts with a letter (react@18.2.0 is a version; db.srv1
# is a host) or the host is an IPv4 address. The host is atomic, so what follows it is checked
# after the whole host.
_ADDRESS = (
    r"\b[\w.+-]{1,64}@(?>(?:[\w-]{1,63}\.){1,10}"
    # One letter is enough in a script whose vowel signs are not \w.
    r"(?:[^\W\d_][^\W_]{1,62}|[^\W\d_A-Za-z])(?![^\W_])"
    r"|\d{1,3}(?:\.\d{1,3}){3})"
)
# The path of a git or scp address: git@github.com:acme/app2, deploy@example.com:/srv/App2,
# ssh://git@github.com/acme/app2.git#v1.2. A relative path in mixed case needs ".git": half of all
# base64 passwords contain a "/".
_REMOTE_PATH = (
    r"(?::(?:(?:~|\.{1,2})?/[\w./-]{0,256}|[a-z0-9._-]{1,100}/[a-z0-9./_-]{0,256})"
    r"|[:/][\w.-]{1,100}(?:/[\w.-]{1,100}){0,8}\.git(?:[@#][\w./-]{1,100})?)"
    rf"{_VALUE_END}"
)
# The next address of a list. Not right after ":", where it is the password and host of a URL
# (https://jane@example.com:password@host.com).
_NEXT_ADDRESS = rf"(?<!:){_ADDRESS}(?:[,:]|{_VALUE_END})"

# A confidentiality label as a line holds it: "Confidential", "Highly confidential",
# "Internal use only"; in the vn pack, Vietnamese "Mật" (secret), "Nội bộ" (internal).
_LABEL_PREFIX = r"(?:(?:strictly|highly|company|proprietary and)\s)?"
_LABEL = _LABEL_PREFIX + r"(?:confidential|restricted|internal(?: use)? only)"
_VN_LABEL = _LABEL_PREFIX + r"(?:tối mật|tuyệt mật|mật|nội bộ)"


def _label_lines(label: str) -> str:
    """A label alone on a line ("# Confidential", "Nội bộ"), or opening one before ':' or a
    dash ("**Confidential**: Q3", "Restricted - board only"; not "Restricted-access")."""
    return (
        rf"^[^\w\n]{{0,6}}{label}[^\w\n]{{0,6}}$"
        rf"|^[^\w\n]{{0,6}}{label}[*_\"]{{0,3}}\s{{0,2}}(?::|\s-|-(?!\w)|[\]\)\u2013\u2014])"
    )


# Between a classification field's name and its value: "Classification: Restricted",
# "Độ mật: Mật".
_FIELD_SEP = r"[*_\"]{0,3}\s{0,2}:\s{0,2}[*_\"]{0,3}"
_FIELD_VALUES = r"(?:highly confidential|confidential|restricted|internal|secret)\b"
_VN_FIELD_VALUES = r"(?:tối mật|tuyệt mật|mật)\b"

# Named groups of locale-specific patterns (PROMPT_GATE_PACKS, config.Settings.gate_packs).
# A pack adds patterns under the same finding names as before it was a pack, so the history,
# the markers and SOFT_FINDINGS see no difference; with every pack on (the default), scan()
# finds exactly what it found when the patterns were built in. `vn`: Vietnamese national ID
# numbers (CCCD, CMND, passport) and confidentiality labels. A Vietnamese password ("mật
# khẩu là ...") is a secret in any locale and stays in password_value.
VN = "vn"
GATE_PACKS = (VN,)
# What each pack flags, for doctor's note when one is off.
GATE_PACK_COVERS = {VN: "Vietnamese national ID numbers and confidentiality labels"}


class _Rule(NamedTuple):
    name: str
    # What a marker calls the finding (describe()): a short noun phrase that fits a list in a
    # sentence, without brackets. Two rules that share a name share the label.
    label: str
    pattern: re.Pattern[str]
    # The gate pack that holds it; "" for a built-in pattern, always on.
    pack: str = ""


# In the order scan() reports findings. Two rules may share a finding name (a pack's part of
# confidential_label follows the built-in one); the name is reported once, at its first rule.
_RULES: tuple[_Rule, ...] = (
    # Separators copied from PDFs and web pages: up to three spaces, tabs, dots, slashes,
    # underscores, hyphens, dashes or minus signs, or one line break (see _is_card).
    _Rule(
        "payment_card",
        "a payment card number",
        re.compile(r"\b(?:\d(?:[ \t./_\u2010-\u2015\u2212-]{1,3}|[ \t]?\r?\n)?){13,19}\b"),
    ),
    # A CCCD citizen ID: checked against its province and century digits (see _is_cccd).
    _Rule(
        "vietnam_id_12",
        "a 12-digit number shaped like a Vietnamese ID",
        re.compile(r"\b\d{12}\b"),
        VN,
    ),
    # A 9-digit CMND or passport number, only next to a word that names the document; a bare
    # "ID" or "số" (number) is too common before ticket and contract numbers.
    _Rule(
        "vietnam_id_9",
        "a Vietnamese ID or passport number",
        re.compile(
            r"\b(?:CMND|CCCD|(?-i:CMT)|chứng minh (?:nhân dân|thư)|căn cước(?: công dân)?|hộ chiếu"
            r"|passport|national ID|ID card)\D{0,20}\d{9}\b",
            re.IGNORECASE,
        ),
        VN,
    ),
    _Rule("email", "an email address", re.compile(rf"{_ADDRESS}(?!{_REMOTE_PATH})")),
    # Vendor keys contain '-'/'_' after a short prefix (sk-or-v1-, sk-ant-api03-, sk-proj-),
    # so the key bodies allow both.
    _Rule("openrouter_key", "an API key (OpenRouter)", re.compile(r"\bsk-or-v1-[0-9a-f]{32}")),
    _Rule("anthropic_key", "an API key (Anthropic)", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20}")),
    _Rule("openai_key", "an API key (OpenAI)", re.compile(r"\bsk-(?!or-|ant-)[A-Za-z0-9_-]{20}")),
    _Rule(
        "stripe_key", "an API key (Stripe)", re.compile(r"\b[spr]k_(?:live|test)_[A-Za-z0-9]{16}")
    ),
    _Rule(
        "github_token",
        "an access token (GitHub)",
        # The second form is an installation token that holds a JWT: ghs_<app id>_eyJ....
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|ghs_[A-Za-z0-9._-]{36}|github_pat_[A-Za-z0-9_]{22})"
        ),
    ),
    # Every prefix GitLab documents: personal, deploy, runner, CI job, trigger, feed, mail, ...
    _Rule(
        "gitlab_token",
        "an access token (GitLab)",
        re.compile(
            r"\bgl(?:pat|oas|dt|rt|rtr|cbt|jsrt|ptt|ft|imt|agent|wt|soat|ffct|hcat)"
            r"-[A-Za-z0-9_-]{20}"
        ),
    ),
    _Rule(
        "huggingface_token", "an access token (Hugging Face)", re.compile(r"\bhf_[A-Za-z0-9]{34}")
    ),
    # xapp-1-A...: the upper-case app ID tells an app token from a pod name (xapp-1-frontend-...).
    _Rule(
        "slack_token",
        "an access token (Slack)",
        re.compile(r"\b(?:x(?:ox[abeprs]|wfp)-[A-Za-z0-9-]{10}|xapp-\d-A[A-Z0-9]{6})"),
    ),
    _Rule(
        "google_api_key",
        "an API key (Google)",
        re.compile(r"\b(?:AIza[0-9A-Za-z_-]{35}|AQ\.[0-9A-Za-z_-]{30})"),
    ),
    _Rule("xai_key", "an API key (xAI)", re.compile(r"\bxai-[A-Za-z0-9]{20}")),
    # AKIA: long-term keys; ASIA: temporary (STS) keys.
    _Rule("aws_access_key", "an access key (AWS)", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    # Services with a distinctive prefix and no rule of their own.
    _Rule(
        "service_token",
        "a service's token or webhook URL",
        re.compile(
            r"\b(?:GOCSPX-[A-Za-z0-9_-]{20}"  # Google OAuth client secret
            r"|ya29\.[A-Za-z0-9._-]{20}"  # Google OAuth access token
            r"|hv[bsr]\.[A-Za-z0-9_-]{24}"  # HashiCorp Vault
            r"|whsec_[A-Za-z0-9+/]{24}"  # Stripe webhook signing secret
            r"|shp(?:at|ca|pa|rt|ss)_[A-Za-z0-9]{32}"  # Shopify
            r"|ATATT3[A-Za-z0-9_=-]{20}"  # Atlassian
            r"|do[opr]_v1_[0-9a-f]{64}"  # DigitalOcean
            r"|sntry[chmsu]_[A-Za-z0-9+/=_-]{43}"  # Sentry
            r"|pypi-[A-Za-z0-9_-]{85}"
            r"|ntn_[A-Za-z0-9]{40}"  # Notion
            r"|lin_api_[A-Za-z0-9]{40}"  # Linear
            # Doppler; a service token may name its config.
            r"|dp\.(?:audit|ct|pt|sa|said|scim|st)\.(?:[a-z0-9_-]{2,35}\.)?[A-Za-z0-9]{40}"
            r"|SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"  # SendGrid
            r"|dapi[0-9a-f]{32}"  # Databricks
            r"|r8_[A-Za-z0-9]{37}"  # Replicate
            r"|pplx-[A-Za-z0-9]{40}"  # Perplexity
            r"|hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/]{20}"
            r"|discord(?:app)?\.com/api/(?:v\d{1,2}/)?webhooks/\d{17,20}/[A-Za-z0-9_-]{20})"
        ),
    ),
    # header.payload is enough: the header's run must end at its dot, so it is read whole
    # (possessive: no backtracking into it), and one longer than the bound counts as a match.
    # Past the dot, a payload that is base64url JSON too (eyJ + 7) shows it exists; the
    # signature is not needed.
    _Rule(
        "jwt",
        "a JSON Web Token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,8192}+(?:\.eyJ[A-Za-z0-9_-]{7}|[A-Za-z0-9_-])"),
    ),
    # PEM, OpenSSH and PGP (`-----BEGIN PGP PRIVATE KEY BLOCK-----`) private keys.
    # A label longer than the bound counts as a match.
    _Rule(
        "pem_private_key",
        "a private key",
        re.compile(r"-----BEGIN (?:[A-Z ]{0,64}PRIVATE KEY(?: BLOCK)?-----|[A-Z ]{65})"),
    ),
    # The token's first 16 characters, one of them a letter, digit or underscore.
    _Rule(
        "bearer_token",
        "a bearer token",
        re.compile(r"\bBearer\s{1,256}(?=[.-]{0,15}[A-Za-z0-9_])[A-Za-z0-9._-]{16}", re.IGNORECASE),
    ),
    # scheme://user:password@host
    _Rule(
        "url_credentials",
        "a password in a URL",
        re.compile(r"\b[a-z][a-z0-9+.-]{0,31}://[^\s/:@]{0,256}:[^\s/@]{1,256}@", re.IGNORECASE),
    ),
    # password=..., DB_PASSWORD: ..., "clientSecret": "...", SECRET_KEY = '...'. The name may
    # follow '_' or '-' (access_token, AWS_SECRET_ACCESS_KEY), where \b would not match. A
    # password needs 6 characters with a digit, any other secret 8 with a digit and a letter.
    _Rule(
        "secret_assignment",
        "a password or secret assigned to a name",
        re.compile(
            _NAME_START
            + rf"(?:{_PW_NAMES}(?:{_ASSIGN}{_NOT_A_REFERENCE}{_NOT_A_DESCRIPTION}{_WITH_DIGIT}"
            + rf"[^\s\"']{{6}}|>{_NOT_A_REFERENCE}{_ELEMENT_DIGIT}[^\s<]{{6,256}}+{_ELEMENT_END})"
            + rf"|{_KEY_WORDS}(?:{_ASSIGN}{_NOT_A_REFERENCE}{_WITH_DIGIT}{_WITH_LETTER}"
            + rf"[^\s\"']{{8}}|>{_NOT_A_REFERENCE}{_ELEMENT_DIGIT}{_ELEMENT_LETTER}[^\s<]{{8,256}}+"
            + rf"{_ELEMENT_END}))",
            re.IGNORECASE,
        ),
    ),
    # "pass: ...", "user: admin, pass: ...". Never "PASS:", which is a test result.
    _Rule(
        "secret_assignment",
        "a password or secret assigned to a name",
        re.compile(
            rf"{_LEAD_IN}{_MARKUP}(?:{_QUOTE})?(?-i:[Pp]ass)(?=\W{{0,4}}:(?!:)){_ASSIGN}"
            rf"{_NOT_A_NAME}{_NOT_A_REFERENCE}{_NOT_A_DESCRIPTION}{_WITH_DIGIT}{_WITH_LETTER}"
            r"[^\s\"']{6}",
            re.IGNORECASE,
        ),
    ),
    # "password (temporary): ...", "password -> ..." and the option "--password ...". Without a
    # space, "password(" is a function. An option can also take no value: "--no-password mydb2",
    # "--password 2>/dev/null", "--password <dump2026.sql".
    _Rule(
        "secret_assignment",
        "a password or secret assigned to a name",
        re.compile(
            rf"(?:{_NAME_START}{_PW_WORDS}{_MARKUP}[ \t]{{1,4}}"
            rf"(?:\([^()\n]{{1,40}}\){_ASSIGN}{_NOT_A_NAME}"
            rf"|(?:->|\u2192)[ \t]{{1,4}}(?:{_QUOTE})?{_NOT_A_NAME})"
            rf"|(?<![\w-])--(?!(?:no|disabled|skip|ask)-)(?:[a-z0-9]{{1,20}}-){{0,3}}{_PW_WORDS}"
            rf"[ \t]{{1,4}}(?!\d?[<>])(?:{_QUOTE})?(?!--|\$\(){_NOT_A_NAME})"
            rf"{_NOT_A_REFERENCE}{_NOT_A_DESCRIPTION}{_WITH_DIGIT}[^\s\"']{{6}}",
            re.IGNORECASE,
        ),
    ),
    # The table row "| Password | ... |", whose cell is one word. A single pipe is a shell command
    # ("cat password | base64 |"), so a row starts with a pipe, or with the word at the start of
    # the line (not "pwd", a command too). "reset-password" and "hash_password" name a route or a
    # function. A cell longer than the bound counts without its end.
    _Rule(
        "secret_assignment",
        "a password or secret assigned to a name",
        re.compile(
            r"(?:\|[ \t]{0,32}|(?<![^\n])(?!pwd))[*_`]{0,2}"
            r"(?:(?:admin|database|db|default|initial|login|new|root|temp|temporary|user|wi-?fi)"
            r"[ \t]{1,4}|(?!(?:change|check|forgot|hash|reset|update|validate|verify)[_-])"
            r"[a-z0-9]{1,20}[_-]){0,2}"
            rf"{_PW_WORDS}(?:[ \t]{{0,4}}\([^()|\n]{{1,40}}\))?[*_`]{{0,2}}:?[*_`]{{0,2}}"
            r"[ \t]{0,32}\|[ \t]{0,32}"
            rf"{_NOT_A_REFERENCE}{_NOT_A_DESCRIPTION}{_NOT_A_NAME}"
            r"(?=[^\s|]{0,256}\d)(?=[^\s|]{0,256}[A-Za-z])"
            r"(?:[^\s|]{65}|[^\s|]{6,64}+[ \t]{0,64}(?:\||(?![^\n])))",
            re.IGNORECASE,
        ),
    ),
    # "the password for the admin account is: Winter2026!", and the Vietnamese "mật khẩu (wifi)
    # là ..." or "mật khẩu đăng nhập: ...". Up to a few words may sit between name and value.
    # "changed to" takes only "for ..." and auxiliaries in between: "password hashing was changed
    # to PBKDF2" names an algorithm. The verb may come first: "I changed the password to ...".
    _Rule(
        "password_value",
        "a password written out",
        re.compile(
            _NAME_START
            + rf"{_PW_WORDS}(?:(?:\s{{1,4}}[^\s:=]{{1,20}}){{0,4}}?\s{{1,4}}(?:is|was)"
            + r"(?:\s{1,4}(?:now|currently|still))?(?:\s{0,4}:)?\s{1,4}[\"']?"
            + r"|(?:\s{1,4}for(?:\s{1,4}[^\s:=]{1,20}){1,4}?)?(?:\s{1,4}(?:has|have|had|was|is|been"
            + r"|be|will|should|must|now|just)){0,3}\s{1,4}(?:changed|reset|set|updated)\s{1,4}to"
            + rf"(?:\s{{0,4}}:)?\s{{1,4}}[\"']?{_NOT_A_NAME}{_NOT_A_REFERENCE})"
            + rf"{_NOT_A_DESCRIPTION}{_WITH_DIGIT}[^\s\"']{{6}}"
            + r"|\b(?:changed?|reset|set|updated?)"
            + r"(?:\s{1,4}(?:the|my|your|our|this|its|his|her|their))?"
            + rf"(?:\s{{1,4}}[^\s:=]{{1,20}}){{0,2}}?\s{{1,4}}{_PW_WORDS}"
            + r"(?:\s{1,4}for(?:\s{1,4}[^\s:=]{1,20}){1,4}?)?\s{1,4}to(?:\s{0,4}:)?\s{1,4}[\"']?"
            + rf"{_NOT_A_NAME}{_NOT_A_REFERENCE}{_NOT_A_DESCRIPTION}{_WITH_DIGIT}[^\s\"']{{6}}"
            + r"|\b(?:mật\s{1,4}khẩu|mk)(?:\s{1,4}[^\s:=]{1,20}){0,3}?\s{0,4}(?:là|[:=])"
            + rf"\s{{0,4}}[\"']?{_WITH_DIGIT}[^\s\"']{{6}}",
            re.IGNORECASE,
        ),
    ),
    # The base64 must decode to user:password (see _is_basic_auth), or "Basic understanding"
    # would match.
    _Rule(
        "basic_auth",
        "a Basic auth password",
        re.compile(r"\bBasic\s{1,4}([A-Za-z0-9+/]{4,512}={0,2})", re.IGNORECASE),
    ),
    # curl -u user:password, --user=user:password, also after a "\" line continuation; "-u
    # user" alone makes curl prompt instead. Anchored on the option, which is rare, rather
    # than on "curl"; _after_curl() then checks the command it belongs to.
    _Rule(
        "curl_user",
        "a password in a curl command",
        re.compile(r"\s(?:-u|--user)(?:\s{1,4}|=)?[\"']?[^\s:\"']{1,64}:(?!\$)[^\s\"']"),
    ),
    _Rule("npm_token", "an access token (npm)", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    # Azure storage/service-bus connection strings and SAS URL signatures.
    _Rule(
        "azure_key",
        "an access key (Azure)",
        re.compile(
            r"(?:AccountKey|SharedAccessKey)=[A-Za-z0-9+/]{20}|[?&;]sig=[A-Za-z0-9%+/=]{20}",
            re.IGNORECASE,
        ),
    ),
    # Checked against the country's length and the mod-97 checksum (see _is_iban). A lookahead,
    # so every start is a candidate and an invalid IBAN cannot swallow a valid one after it.
    _Rule(
        "iban",
        "a bank account number (IBAN)",
        re.compile(r"(?=\b([A-Z]{2}\d{2}(?:[ -]{0,2}[A-Z0-9]){11,30})\b)", re.IGNORECASE),
    ),
    # A classification label, not the word in prose ("Output restricted to 5 bullets", "an
    # NDA defines confidential information"): upper case, at the start of a line followed by
    # ':' or a dash, in brackets, or a phrase used only as a label.
    _Rule(
        "confidential_label",
        "a confidentiality label",
        re.compile(
            # Upper case anywhere.
            r"(?-i:\b(?:CONFIDENTIAL|RESTRICTED|INTERNAL(?: USE)? ONLY|DO NOT DISTRIBUTE)\b)"
            rf"|{_label_lines(_LABEL)}"
            r"|\[(?:strictly confidential|confidential|restricted|internal(?: use)? only)\]"
            r"|\b(?:internal(?: use)? only|(?:strictly|highly|company) confidential"
            r"|proprietary and confidential|do not distribute|not for distribution)\b"
            # A classification field: "Classification: Restricted".
            rf"|\b(?:classification|sensitivity){_FIELD_SEP}{_FIELD_VALUES}",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    # The vn pack's labels, the same shapes in Vietnamese, not the word in prose ("bảo mật" =
    # security, "mật độ" = density): "tài liệu mật" (secret document), "tối mật" (top
    # secret), "lưu hành nội bộ" (internal circulation); not "mật khẩu" (password).
    _Rule(
        "confidential_label",
        "a confidentiality label",
        re.compile(
            r"(?-i:\b(?:TỐI MẬT|TUYỆT MẬT|MẬT|NỘI BỘ)\b)"
            rf"|{_label_lines(_VN_LABEL)}"
            # "Độ mật: Mật", and a Vietnamese value or field name with an English counterpart.
            rf"|\b(?:classification|sensitivity|độ mật){_FIELD_SEP}{_VN_FIELD_VALUES}"
            rf"|\bđộ mật{_FIELD_SEP}{_FIELD_VALUES}"
            r"|\b(?:tài liệu|văn bản|thông tin)\s{1,2}(?:tối mật|tuyệt mật|mật)\b"
            r"(?!\s{1,2}(?:khẩu|độ|ong|mã|thiết|thư|mía))"
            r"|\b(?:tối mật|tuyệt mật|lưu hành nội bộ)\b",
            re.IGNORECASE | re.MULTILINE,
        ),
        VN,
    ),
    # An email next to a password-like word: "jane@example.com:Summer2024!", "login
    # jane@example.com / Summer2024". Hard, unlike a bare email.
    _Rule(
        "credential_pair",
        "an email address with a password",
        re.compile(
            rf"{_ADDRESS}(?!{_REMOTE_PATH})[\w.-]{{0,253}}+(?:\s{{0,4}}[:/,|]\s{{0,4}}|\s{{1,4}})"
            rf"(?!{_NEXT_ADDRESS}){_NOT_A_COMPOUND}{_WITH_DIGIT}{_WITH_LETTER}[^\s\"']{{6}}"
        ),
    ),
)


def _luhn(digits: str) -> bool:
    """Whether ``digits`` pass the Luhn checksum."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (1 + i % 2)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


# Card brands as (first prefix, last prefix, lengths); a prefix range compares as text of
# equal length. Visa, Mastercard, American Express, Discover, JCB, Diners Club, UnionPay. One
# random number in ten passes Luhn, so an unseparated run (a millisecond timestamp, an ID in a
# log) counts only with a brand's prefix and length. No Maestro: 50 and 56-69 at 12-19 digits
# would let most of those runs back in.
_CARD_BRANDS: tuple[tuple[str, str, Collection[int]], ...] = (
    ("4", "4", (13, 16, 19)),  # Visa
    ("51", "55", (16,)),  # Mastercard
    ("2221", "2720", (16,)),  # Mastercard 2-series
    ("34", "34", (15,)),  # American Express
    ("37", "37", (15,)),  # American Express
    ("6011", "6011", range(16, 20)),  # Discover
    ("644", "649", range(16, 20)),  # Discover
    ("65", "65", range(16, 20)),  # Discover
    ("3528", "3589", range(16, 20)),  # JCB
    ("300", "305", range(14, 20)),  # Diners Club
    ("3095", "3095", range(14, 20)),  # Diners Club
    ("36", "36", range(14, 20)),  # Diners Club
    ("38", "39", range(14, 20)),  # Diners Club
    ("62", "62", range(16, 20)),  # UnionPay
)


def _is_brand(digits: str) -> bool:
    """Whether a digit run has a card brand's prefix and length. \\d also matches digits of
    other scripts (Arabic-Indic, Devanagari), which NFKC does not fold: the prefix is read
    by value."""
    head = digits[:4] if digits.isascii() else "".join(str(int(ch)) for ch in digits[:4])
    return any(
        len(digits) in lengths and first <= head[: len(first)] <= last
        for first, last, lengths in _CARD_BRANDS
    )


def _is_card(match: re.Match[str]) -> bool:
    """Whether 13-19 digits in consecutive digit groups pass the Luhn checksum. The regex
    is greedy, so a card followed by "\n2." or next to a short number is one match;
    checking each group window finds the card inside it. A card wraps over one line at
    most. A match holds at most 19 digits, so only a few windows are long enough. A window
    that holds an unseparated run of 13+ digits (always so for a window of one group) also
    needs a card brand's prefix and length (_CARD_BRANDS)."""
    text = match.group()
    groups = list(re.finditer(r"\d+", text))
    for i, first in enumerate(groups):
        digits, unseparated = "", False
        for group in groups[i:]:
            if text.count("\n", first.end(), group.start()) > 1:
                break
            size = len(group.group())
            digits += group.group()
            # A group of 13+ digits is an unseparated run, not a card's group: a window with one
            # needs a brand, or a timestamp and a number ("1732700000000 4521") would look
            # grouped. A card wrapped late ("4111111111111\n111") has its brand's prefix and
            # length and is still found.
            unseparated = unseparated or size >= 13
            if len(digits) >= 13 and _luhn(digits) and (not unseparated or _is_brand(digits)):
                return True
            # A card's groups have 4+ digits except maybe the last (4-4-4-4, 4-6-5, 4-4-4-4-3);
            # a window of shorter groups is a phone list or dates, where some window passes
            # Luhn by chance.
            if size < 4:
                break
    return False


def _after_curl(match: re.Match[str]) -> bool:
    """Whether the -u option belongs to a curl command: "curl" earlier in the same logical
    line (lines joined by a trailing backslash), within 256 characters."""
    before = match.string[max(0, match.start() - 256) : match.start()]
    if "curl" not in before.lower():
        return False
    command = re.split(r"(?<!\\)\r?\n", before)[-1]
    return re.search(r"\bcurl\b", command, re.IGNORECASE) is not None


def _is_basic_auth(match: re.Match[str]) -> bool:
    """Whether the Basic credentials decode to printable UTF-8 user:password."""
    encoded = match.group(1)
    try:
        decoded = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
        text = decoded.decode("utf-8")
    except (binascii.Error, ValueError):  # UnicodeDecodeError is a ValueError
        return False
    return text.isprintable() and ":" in text


# Text before a match that puts it inside an AWS ARN, with no whitespace in between.
_INSIDE_ARN = re.compile(r"\barn:aws[\w-]{0,20}:\S{0,256}$", re.IGNORECASE)

# CCCD province codes (the first three digits; Circular 07/2016/TT-BCA), still valid for
# cards issued before the 2025 province merger.
_CCCD_PROVINCES = frozenset(
    f"{code:03}"
    for code in (
        1, 2, 4, 6, 8, 10, 11, 12, 14, 15, 17, 19, 20, 22, 24, 25, 26, 27, 30, 31, 33, 34, 35,
        36, 37, 38, 40, 42, 44, 45, 46, 48, 49, 51, 52, 54, 56, 58, 60, 62, 64, 66, 67, 68, 70,
        72, 74, 75, 77, 79, 80, 82, 83, 84, 86, 87, 89, 91, 92, 93, 94, 95, 96,
    )
)  # fmt: skip


def _is_cccd(match: re.Match[str]) -> bool:
    """Whether 12 digits are shaped like a CCCD: a province code, then a sex/century digit
    (0-3 for births in 1900-2099). Digits inside an AWS ARN (arn:aws:iam::<account>:role/x)
    are not one, whatever they are."""
    digits = match.group()
    if digits[:3] not in _CCCD_PROVINCES or digits[3] not in "0123":
        return False
    before = match.string[max(0, match.start() - 300) : match.start()]
    return not _INSIDE_ARN.search(before)


# IBAN length per country (SWIFT IBAN registry).
_IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22,
    "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28,
    "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23,
    "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23, "IS": 26,
    "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20,
    "LV": 21, "LY": 25, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30,
    "NL": 18, "NO": 15, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22,
    "SA": 24, "SC": 31, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23,
    "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20, "BI": 27, "DJ": 27, "FK": 18,
    "HN": 28, "MN": 20, "NI": 28, "OM": 23, "RU": 33, "SD": 18, "SO": 23, "YE": 30,
}  # fmt: skip


# IBAN letters as the numbers mod-97 reads them: A=10 ... Z=35.
_IBAN_LETTERS = {ord(c): str(ord(c) - 55) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


def _is_iban(match: re.Match[str]) -> bool:
    """Whether the match starts with an IBAN of its country's length and a valid mod-97
    checksum. The regex is greedy, so a following word is cut off by the length."""
    candidate = match.group(1)
    length = _IBAN_LENGTHS.get(candidate[:2].upper())
    if length is None:
        return False
    iban = candidate.replace(" ", "").replace("-", "")[:length].upper()
    if len(iban) < length:
        return False
    return int((iban[4:] + iban[:4]).translate(_IBAN_LETTERS)) % 97 == 1


# Patterns whose raw regex match is too broad: a finding needs one match that also
# passes the validator. Every match is checked, so a failing candidate cannot hide a
# later valid one.
_VALIDATORS: dict[str, Callable[[re.Match[str]], bool]] = {
    "payment_card": _is_card,
    "vietnam_id_12": _is_cccd,
    "basic_auth": _is_basic_auth,
    "curl_user": _after_curl,
    "iban": _is_iban,
}


# Separator between user-defined regexes in PROMPT_EXTRA_PATTERNS. A literal ';' inside a
# pattern can be written as \x3b.
EXTRA_SEPARATOR = ";"


class InvalidExtraPattern(ValueError):
    """A PROMPT_EXTRA_PATTERNS entry that is not a valid regex. It names the position, never
    the pattern, which may itself describe sensitive data: counted from 1 over the non-empty
    entries, as scan() numbers the custom_N findings."""

    def __init__(self, entry: int) -> None:
        super().__init__(
            f"PROMPT_EXTRA_PATTERNS entry {entry} (custom_{entry}) is not a valid regex"
        )
        self.entry = entry


def compile_extra(spec: str) -> tuple[re.Pattern[str], ...]:
    """Compile PROMPT_EXTRA_PATTERNS (`;`-separated regexes, case-insensitive). Settings
    already rejects an invalid one (parsers._regexes); this check stays for a Settings built
    without its parsers."""
    patterns = []
    for i, raw in enumerate((p.strip() for p in spec.split(EXTRA_SEPARATOR) if p.strip()), 1):
        try:
            patterns.append(re.compile(raw, re.IGNORECASE))
        # A repeat count past the engine's limit raises OverflowError, deep nesting
        # RecursionError: invalid entries too.
        except (re.error, OverflowError, RecursionError) as exc:
            raise InvalidExtraPattern(i) from exc
    return tuple(patterns)


# Unicode's Default_Ignorable_Code_Point property (DerivedCoreProperties 16.0): code points
# that render as nothing, assigned or not. Format characters (Cf) are only part of it; it also
# holds the combining grapheme joiner, Hangul fillers, Mongolian and other variation
# selectors, and unassigned blocks such as U+E0080-E0FFF. A character class body, shared
# with sanitize.clean().
DEFAULT_IGNORABLE = (
    "\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff"
)
# Plus the braille blank, which looks like a space and can split a number as well.
_INVISIBLE = re.compile(f"[{DEFAULT_IGNORABLE}\u2800]")


def _normalize(text: str) -> str:
    """Fold look-alike characters so they cannot split a pattern: NFKC turns no-break and
    thin spaces into spaces and fullwidth digits/letters into ASCII, and invisible characters
    (zero-width space/joiner, soft hyphen, variation selectors, Hangul fillers, any other
    format character) are dropped. ASCII text is returned as is, without unicodedata (a
    native module on Windows): NFKC maps every ASCII character to itself, and none is
    in _INVISIBLE or of category Cf (tests/test_redaction.py checks all 128)."""
    if text.isascii():
        return text
    return _fold(text)


def _fold(text: str) -> str:
    """_normalize() for any text, ASCII or not."""
    import unicodedata

    folded = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    return "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")


# Longest raw value an error message repeats back as-is.
SHOWN_MAX_CHARS = 40

# The user's PROMPT_EXTRA_PATTERNS, compiled, from the settings resolved last
# (config.ConfigLayers.resolve(), before any other value is parsed), so error messages hide a
# value they match too. Replaced
# by one assignment, so a reader sees the old or the new tuple, never a mix.
_user_patterns: tuple[re.Pattern[str], ...] = ()


def set_user_patterns(patterns: tuple[re.Pattern[str], ...]) -> None:
    global _user_patterns
    _user_patterns = patterns


def looks_like_a_key(value: str, *, user_patterns: bool = True) -> bool:
    """A value the gate would block as a credential (an API key, a token, a password), or
    one the user's PROMPT_EXTRA_PATTERNS match (from the settings loaded last, see
    set_user_patterns; ``user_patterns`` false skips them, for the value of
    PROMPT_EXTRA_PATTERNS itself, which may match its own text): it belongs in the secrets
    file, so it is never saved in config.toml or printed."""
    extra = _user_patterns if user_patterns else ()
    return bool(set(scan(value, extra)) - SOFT_FINDINGS)


def safe_repr(raw: str, *, user_patterns: bool = True) -> str:
    """How an error message quotes a value it rejects. Errors are pasted into whatever app
    has focus, so a value that may hold a secret is described instead of repeated: a long
    one, one that scan() flags (with the user's patterns, see set_user_patterns, unless
    ``user_patterns`` is false: for showing PROMPT_EXTRA_PATTERNS itself, which may match
    its own text), or one containing '=' (two .env lines run together)."""
    extra = _user_patterns if user_patterns else ()
    if len(raw) <= SHOWN_MAX_CHARS and "=" not in raw and not scan(raw, extra):
        return repr(raw)
    merged = "; two .env lines may have run together" if "=" in raw else ""
    return f"<redacted, {len(raw)} chars{merged}>"


_WORD = re.compile(r"[^\s'\"(),\[\]]+")


def _flagged(text: str, secrets_only: bool) -> bool:
    findings = scan(text, _user_patterns)
    return bool(set(findings) - SOFT_FINDINGS if secrets_only else findings)


def redact_words(text: str, *, secrets_only: bool = False) -> str:
    """``text`` with every word scan() flags described instead of repeated: for messages
    that quote what was typed (a usage error naming a stray argument), which may be a key.
    ``secrets_only`` leaves the SOFT_FINDINGS (an email, a label, an ID number) as they are:
    for a management command's error on a terminal, where a path such as
    ``…/GoogleDrive-jane@example.com/…`` is what the user needs to read."""
    return _WORD.sub(
        lambda m: (
            f"<redacted, {len(m.group())} chars>"
            if _flagged(m.group(), secrets_only)
            else m.group()
        ),
        text,
    )


def redact_message(text: str, *, secrets_only: bool = False) -> str:
    """redact_words(), and the whole ``text`` described when what is left still holds a
    secret spread over several words (``Bearer …``, ``password: …``, a spaced card number)."""
    text = redact_words(text, secrets_only=secrets_only)
    return f"<redacted, {len(text)} chars>" if _flagged(text, secrets_only) else text


# Single tokens that are not secrets: a URL, an email, a path, a UUID, a lower-case slug
# (owner/model), host or file name (example.com:8080, notes2026.md), a version, a date, a
# hex hash or NAME=placeholder. Case-sensitive, so a mixed-case secret that merely contains '/'
# or '.' (half of all base64 keys) is not excused.
_NOT_A_TOKEN = re.compile(
    r"[a-z][a-z0-9+.-]{0,31}://\S{0,200}"
    r"|[\w.+-]{1,64}@[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63}){0,8}\.[a-z]{2,24}"
    r"|(?:~|\.{1,2})?/[\w.-]{1,64}(?:/[\w.-]{1,64}){0,30}/?"
    r"|[A-Za-z]:\\[\w.-]{0,64}(?:\\[\w.-]{1,64}){0,30}"
    r"|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    r"|[a-z0-9._-]{1,100}/[a-z0-9./_-]{1,100}"
    r"|[a-z0-9_-]{1,63}(?:\.[a-z0-9_-]{1,63}){0,8}\.[a-z]{2,10}(?::\d{1,5})?"
    r"|v?\d{1,9}(?:\.\d{1,9}){1,3}(?:[-+][\w.-]{1,64})?"
    r"|\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|[0-9a-f]{8,128}"
    rf"|[\w-]{{1,64}}={_PLACEHOLDER}"
)
# Characters an identifier uses; anything else non-alphanumeric is a symbol.
_IDENTIFIER_PUNCTUATION = frozenset("_-.")


def _char_class(ch: str) -> str:
    if ch.isdigit():
        return "digit"
    if ch.islower():
        return "lower"
    if ch.isupper():
        return "upper"
    return "" if ch in _IDENTIFIER_PUNCTUATION else "symbol"


def is_bare_token(text: str) -> bool:
    """Whether the whole draft is one password- or token-like word, such as a vault password
    left on the clipboard: no whitespace, 8-200 characters, a digit and at least three
    character classes (lower, upper, digit, symbol). A single word is never a prompt, so a
    mixed-case identifier with a digit (getUser2FA) is flagged too; URLs, paths, emails,
    UUIDs, hashes, versions, dates and lower-case slugs and file names are not."""
    token = text.strip()
    if not 8 <= len(token) <= 200 or any(ch.isspace() for ch in token):
        return False
    if _NOT_A_TOKEN.fullmatch(token):
        return False
    classes = {c for c in map(_char_class, token) if c}
    return "digit" in classes and len(classes) >= 3


def scan(
    text: str, extra: tuple[re.Pattern[str], ...] = (), packs: Collection[str] = GATE_PACKS
) -> list[str]:
    """Return the names of any sensitive patterns found in text.

    Both the raw and the normalized text are scanned, so normalization can only add
    findings. User-defined ``extra`` patterns are reported as custom_1, custom_2, ... so
    the pattern text never appears in the output. ``packs`` names the gate packs whose
    patterns apply besides the built-in ones: every pack unless the caller passes the
    user's PROMPT_GATE_PACKS (the gate does), so a check that hides a value errs towards
    hiding it.
    """
    unknown = set(packs) - set(GATE_PACKS)
    if unknown:
        raise ValueError(f"unknown gate pack: {', '.join(sorted(unknown))}")
    texts = dict.fromkeys((text, _normalize(text)))

    def found(pattern: re.Pattern[str], validate: Callable[[re.Match[str]], bool] | None) -> bool:
        if validate is None:
            return any(pattern.search(t) for t in texts)
        return any(validate(m) for t in texts for m in pattern.finditer(t))

    on = [rule for rule in _RULES if not rule.pack or rule.pack in packs]
    findings = dict.fromkeys(
        rule.name for rule in on if found(rule.pattern, _VALIDATORS.get(rule.name))
    )
    return [*findings, *(f"custom_{i}" for i, p in enumerate(extra, 1) if found(p, None))]


# Findings a user may send once with --allow-flagged (-iok-): labels and identifiers that are
# often harmless in context. Everything else (keys, tokens, passwords, cards, private keys,
# bare_token and the user's own patterns) is never sent that way.
SOFT_FINDINGS = frozenset({"confidential_label", "vietnam_id_12", "vietnam_id_9", "email", "iban"})


def scan_draft(
    text: str, extra: tuple[re.Pattern[str], ...] = (), packs: Collection[str] = GATE_PACKS
) -> list[str]:
    """scan(), plus `bare_token` when the whole draft is one secret-like word. Only the gate
    uses it: safe_repr() must still quote a short single-word setting value as-is."""
    return scan(text, extra, packs) + (["bare_token"] if is_bare_token(text) else [])


_LABELS = {rule.name: rule.label for rule in _RULES} | {"bare_token": "a single password-like word"}
_CUSTOM = re.compile(r"custom_(\d{1,9})")


def describe(name: str) -> str:
    """The plain words a marker uses for a finding name from scan_draft(): "an email
    address", "your pattern 2" for custom_2. The names themselves stay the stable form
    (SOFT_FINDINGS, doctor, config validate); an unknown name is returned as it is."""
    custom = _CUSTOM.fullmatch(name)
    if custom:
        return f"your pattern {custom.group(1)}"
    return _LABELS.get(name, name)
