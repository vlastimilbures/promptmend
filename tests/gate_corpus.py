"""Drafts the gate must flag and must let through, for test_redaction.py and
test_gate_packs.py."""

import base64

import pytest

# Gate corpus (#20, #21). Every value is fake; anything key-shaped is assembled at runtime, so no
# key-shaped literal sits in the repo for secret scanners to flag.
_BODY = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
_B64_JSON = "eyJ" + "a1B2" * 5
_B64_KEY = base64.b64encode(b"not-a-real-storage-account-key").decode()
_BASIC = base64.b64encode(b"admin:" + b"Winter2026").decode()
_PW = "Winter" + "2026!"
_FAKE = "Zq81" + "Lm0Pw9x2"
_GROUPS = "tuxgo7" + "-xopfYq-" + "vandoc"
# Kept apart so a secret scanner does not read the test commands as real credentials.
_HTTP_CLI = "curl"

# Secret shapes that the gate must flag, with the finding each must produce.
MUST_DETECT = [
    pytest.param(f"SECRET_KEY = 'django-insecure-{_FAKE}'", "secret_assignment", id="django"),
    pytest.param(f"secret_key_base: {_FAKE}", "secret_assignment", id="rails"),
    pytest.param(f'{{"clientSecret": "Xy7~{_FAKE}"}}', "secret_assignment", id="json-camel"),
    pytest.param(f'{{"accessToken": "{_FAKE}"}}', "secret_assignment", id="access-token"),
    pytest.param(f"refreshToken={_FAKE}", "secret_assignment", id="refresh-token-camel"),
    pytest.param(f"const dbPassword = '{_FAKE}';", "secret_assignment", id="js-camel"),
    pytest.param(f"PRIVATE_KEY=0x{_FAKE}", "secret_assignment", id="private-key"),
    pytest.param(f"ENCRYPTION_KEY={_FAKE}", "secret_assignment", id="encryption-key"),
    pytest.param(f"signingKey: '{_FAKE}'", "secret_assignment", id="signing-key"),
    pytest.param("password: hunter2", "secret_assignment", id="short-password"),
    pytest.param('{"pwd": "abc123x"}', "secret_assignment", id="json-pwd"),
    pytest.param("//registry.npmjs.org/:_authToken=" + "npm_" + _BODY, "npm_token", id="npmrc"),
    pytest.param(f"//registry.npmjs.org/:_authToken={_FAKE}", "secret_assignment", id="auth"),
    pytest.param(f"the admin password is {_PW}", "password_value", id="prose-password"),
    pytest.param("password was abc123def", "password_value", id="prose-password-was"),
    pytest.param("mật khẩu: Hanoi2026x", "password_value", id="vn-password"),
    pytest.param("mật khẩu là Saigon2026", "password_value", id="vn-password-la"),
    pytest.param("aws_access_key_id = " + "ASIA" + "Z7EXAMPLE1234567", "aws_access_key", id="asia"),
    pytest.param(f"Authorization: Basic {_BASIC}", "basic_auth", id="basic-auth"),
    pytest.param(
        f"{_HTTP_CLI} -u admin:{_PW} https://api.example.com",
        "curl_user",
        id="dash-u-user-password",
    ),
    pytest.param(
        f"{_HTTP_CLI} -X POST --user=deploy:{_FAKE} https://x.example.com", "curl_user", id="curl"
    ),
    pytest.param(
        f"DefaultEndpointsProtocol=https;AccountName=x;AccountKey={_B64_KEY};",
        "azure_key",
        id="azure-connection-string",
    ),
    pytest.param(f"Endpoint=sb://x/;SharedAccessKey={_B64_KEY}", "azure_key", id="service-bus"),
    pytest.param("https://x.blob.core.windows.net/c?sv=2022&sig=" + _BODY, "azure_key", id="sas"),
    pytest.param("4111  1111  1111  1111", "payment_card", id="card-double-space"),
    pytest.param("4111\u20131111\u20131111\u20131111", "payment_card", id="card-en-dash"),
    pytest.param("4111\t1111\t1111\t1111", "payment_card", id="card-tab"),
    pytest.param("4111 1111\n1111 1111", "payment_card", id="card-wrapped"),
    pytest.param("card 4111 1111 1111 1111\n2. next item", "payment_card", id="card-then-list"),
    pytest.param("ref 12 4111 1111 1111 1111", "payment_card", id="card-after-number"),
    pytest.param("CZ65 0800 0000 1920 0014 5399", "iban", id="iban-cz"),
    pytest.param("DE89 3704 0044 0532 0130 00", "iban", id="iban-de"),
    pytest.param("pay to GB29NWBK60161331926819 today", "iban", id="iban-gb-compact"),
    pytest.param(_PW + "x", "bare_token", id="bare-password"),
    pytest.param("xK9mQ2vL8pR4tW7nB3cF6hJ1", "bare_token", id="bare-token"),
    pytest.param("P@ss" + "w0rd", "bare_token", id="bare-short-password"),
    pytest.param("  " + _PW + "x\n", "bare_token", id="bare-password-padded"),
    pytest.param("Winter" + "2026", "bare_token", id="bare-word-and-year"),
    pytest.param("Passw" + "0rd", "bare_token", id="bare-leet"),
    pytest.param("Tiger-Lily-" + "2026", "bare_token", id="bare-dashed-words"),
    pytest.param("Blue_Moon_" + "77", "bare_token", id="bare-underscored-words"),
    pytest.param(
        "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY", "bare_token", id="bare-aws-secret"
    ),
    pytest.param("/Summer" + "2026x!", "bare_token", id="bare-leading-slash"),
    pytest.param("xK9mQ2vL8pR4." + "tW", "bare_token", id="bare-dotted"),
    pytest.param("P@ss!." + "word1", "bare_token", id="bare-at-sign"),
    # Config shapes: PHP, Go, WordPress, Python, compound env names, aligned values.
    pytest.param(f"'password' => '{_FAKE}',", "secret_assignment", id="php-arrow"),
    pytest.param(f"'api_key' => '{_FAKE}',", "secret_assignment", id="php-arrow-key"),
    pytest.param(f'password := "{_FAKE}"', "secret_assignment", id="go-walrus"),
    pytest.param(f"define( 'DB_PASSWORD', '{_FAKE}' );", "secret_assignment", id="wp-define"),
    pytest.param(f'os.environ["API_KEY"] = "{_FAKE}"', "secret_assignment", id="py-environ"),
    pytest.param(f"PGPASSWORD={_FAKE} psql -h db", "secret_assignment", id="pgpassword"),
    pytest.param(f"set dbpassword={_FAKE} in the file", "secret_assignment", id="lower-compound"),
    pytest.param(f"password:{' ' * 20}{_FAKE}", "secret_assignment", id="aligned-value"),
    pytest.param(f"password is: {_FAKE}", "password_value", id="prose-is-colon"),
    pytest.param(
        f"the password for the admin account is {_FAKE}", "password_value", id="prose-words"
    ),
    pytest.param("mật khẩu đăng nhập: Hanoi2026", "password_value", id="vn-login-password"),
    pytest.param("mật khẩu wifi là Hanoi2026", "password_value", id="vn-wifi-password"),
    pytest.param("mật khẩu của tôi là Hanoi2026", "password_value", id="vn-my-password"),
    pytest.param(
        f"{_HTTP_CLI} https://x.example.com \\\n  -u admin:{_FAKE}", "curl_user", id="continued"
    ),
    pytest.param("cz65 0800 0000 1920 0014 5399", "iban", id="iban-lower"),
    pytest.param("CZ65-0800-0000-1920-0014-5399", "iban", id="iban-dashes"),
    pytest.param(
        "CZ65 0800 0000 1920 0014 5398 DE89 3704 0044 0532 0130 00", "iban", id="iban-after-bad"
    ),
    pytest.param("RU02 0445 2560 0407 0281 0412 3456 7890 1", "iban", id="iban-ru"),
    pytest.param("4111/1111/1111/1111", "payment_card", id="card-slash"),
    pytest.param("4111\u22121111\u22121111\u22121111", "payment_card", id="card-minus"),
    pytest.param("3782 822463 10005", "payment_card", id="card-amex"),
    pytest.param(
        "Basic " + base64.b64encode("jos\u00e9:contrase\u00f1a1".encode()).decode(),
        "basic_auth",
        id="basic-utf8",
    ),
    pytest.param("Basic " + base64.b64encode(b"a:b").decode(), "basic_auth", id="basic-short"),
    # Labels and IDs that stay flagged after #21 narrowed them.
    pytest.param("CONFIDENTIAL: Q3 forecast", "confidential_label", id="label-upper"),
    pytest.param("Confidential: Q3 forecast", "confidential_label", id="label-line-start"),
    pytest.param("> Restricted - board only", "confidential_label", id="label-quoted-dash"),
    pytest.param("[restricted] Q3 forecast", "confidential_label", id="label-bracketed"),
    pytest.param("Strictly confidential, do not forward", "confidential_label", id="strictly"),
    pytest.param("Please do not distribute this deck", "confidential_label", id="no-distribution"),
    pytest.param("Đây là tài liệu tối mật của công ty", "confidential_label", id="vn-top-secret"),
    pytest.param("Thông tin mật: kế hoạch sáp nhập", "confidential_label", id="vn-secret-info"),
    pytest.param("MẬT\nKế hoạch quý 4", "confidential_label", id="vn-header"),
    pytest.param("Tài liệu lưu hành nội bộ", "confidential_label", id="vn-internal"),
    pytest.param("CCCD: 001099012345", "vietnam_id_12", id="cccd"),
    pytest.param("079203001234 là số của tôi", "vietnam_id_12", id="cccd-bare"),
    pytest.param("Số CMND 123456789 của anh ấy", "vietnam_id_9", id="cmnd"),
    pytest.param("hộ chiếu số 012345678", "vietnam_id_9", id="vn-passport"),
    pytest.param("Số CMT 123456789", "vietnam_id_9", id="cmt"),
    pytest.param("Confidential\nQ3 forecast", "confidential_label", id="label-alone"),
    pytest.param("# Confidential", "confidential_label", id="label-heading"),
    pytest.param("**Confidential**: Q3 forecast", "confidential_label", id="label-markdown"),
    pytest.param("Highly confidential \u2013 board", "confidential_label", id="highly"),
    pytest.param("Company Confidential", "confidential_label", id="company"),
    pytest.param("Proprietary and Confidential", "confidential_label", id="proprietary"),
    pytest.param("Classification: Restricted", "confidential_label", id="classification"),
    pytest.param("Sensitivity: Internal", "confidential_label", id="sensitivity"),
    pytest.param("see the [confidential] notes", "confidential_label", id="bracket-mid-line"),
    pytest.param("Độ mật: Mật", "confidential_label", id="vn-field"),
    pytest.param("Tiêu đề: MẬT - Kế hoạch", "confidential_label", id="vn-upper-mid-line"),
    pytest.param("Kế hoạch (MẬT)", "confidential_label", id="vn-upper-paren"),
    pytest.param("Mật: thông tin sáp nhập", "confidential_label", id="vn-line-start"),
    pytest.param("Nội bộ\nKế hoạch", "confidential_label", id="vn-internal-alone"),
    pytest.param("Yarn: install deps\n079203001234: A", "vietnam_id_12", id="cccd-after-yarn"),
    # An email next to a password: hard, so -iok- cannot send it as just "email".
    pytest.param(f"jane@example.com:{_FAKE}!", "credential_pair", id="email-colon-password"),
    pytest.param(f"smtp login jane@example.com / {_FAKE}", "credential_pair", id="email-slash"),
    pytest.param(f"redis://:{_FAKE}@cache.example.com:6379", "url_credentials", id="url-no-user"),
    pytest.param(f"Tài khoản: jane@example.com, mk: {_FAKE}", "password_value", id="vn-mk"),
    # Token formats of single services, inside a sentence (#474).
    *(
        pytest.param(f"Why does {token} fail?", name, id=token[:9].strip("-_."))
        for token, name in [
            ("ghs_" + "123456_eyJ" + "hbGciOi." + _BODY, "github_token"),
            ("AQ" + ".Ab8" + _BODY, "google_api_key"),
            *(
                (f"gl{kind}-" + _BODY[:20], "gitlab_token")
                for kind in ("oas", "dt", "rt", "rtr", "cbt", "ptt", "ft", "agent")
            ),
            ("xapp" + "-1-A0123ABCDEF-" + _BODY, "slack_token"),
            ("xoxe" + "-1-" + _BODY, "slack_token"),
            ("xwfp" + "-" + _BODY, "slack_token"),
            ("GOCSPX" + "-" + _BODY[:28], "service_token"),
            ("ya29" + ".a0" + _BODY, "service_token"),
            *((f"hv{kind}." + _BODY, "service_token") for kind in "bsr"),
            ("whsec" + "_" + _BODY[:32], "service_token"),
            *(
                (f"shp{kind}_" + "0a1b2c3d" * 4, "service_token")
                for kind in ("at", "ca", "pa", "rt", "ss")
            ),
            ("ATATT3" + "xFf" + _BODY, "service_token"),
            *((f"do{kind}_v1_" + "0a1b2c3d" * 8, "service_token") for kind in "opr"),
            *((f"sntry{kind}_" + "0a1b2c3d" * 8, "service_token") for kind in "chmsu"),
            ("pypi" + "-AgE" + _BODY * 3, "service_token"),
            ("ntn" + "_" + _BODY + "0123456789", "service_token"),
            ("lin_api" + "_" + _BODY + "0123", "service_token"),
            ("dp" + ".pt." + _BODY + "0123", "service_token"),
            ("dp" + ".st.dev_eu." + _BODY + "0123", "service_token"),
            ("SG" + "." + _BODY[:22] + "." + _BODY + "0123456", "service_token"),
            ("dapi" + "0a1b2c3d" * 4, "service_token"),
            ("r8" + "_" + _BODY + "0", "service_token"),
            ("pplx" + "-" + _BODY + "0123", "service_token"),
        ]
    ),
    pytest.param(
        "Post to https://hooks.slack" + ".com/services/T0123/B0123/" + _BODY[:24] + " daily",
        "service_token",
        id="slack-webhook",
    ),
    pytest.param(
        "Post to https://discord" + ".com/api/webhooks/123456789012345678/" + _BODY + " daily",
        "service_token",
        id="discord-webhook",
    ),
    # Markdown, JSON inside a string, XML and PASS names.
    pytest.param(f"Log in with **Password:** {_FAKE} today", "secret_assignment", id="md-bold"),
    pytest.param(f"Log in with **Password**: {_FAKE}", "secret_assignment", id="md-bold-name"),
    pytest.param(
        f'the body is "{{\\"password\\":\\"{_FAKE}\\"}}"', "secret_assignment", id="json-escaped"
    ),
    pytest.param(
        f"set <password>{_FAKE}</password><user-name>x</user-name>", "secret_assignment", id="xml"
    ),
    pytest.param(
        "<password>" + "a1" * 200 + "</password>", "secret_assignment", id="xml-past-the-bound"
    ),
    pytest.param(
        f"in <ns:clientSecret>{_FAKE}</ns:clientSecret>", "secret_assignment", id="xml-key"
    ),
    pytest.param(f"run it with DB_PASS={_FAKE}", "secret_assignment", id="env-pass"),
    pytest.param(f"smtp_pass: {_FAKE}", "secret_assignment", id="yaml-pass"),
    pytest.param(f"PASS={_FAKE} ./deploy.sh", "secret_assignment", id="bare-pass"),
    pytest.param(f"*Password:* {_FAKE}", "secret_assignment", id="slack-bold"),
    pytest.param(f"set `DB_PASS`: {_FAKE}", "secret_assignment", id="backticks"),
    # Close to the placeholders, code and addresses that pass (#475).
    pytest.param(f"DB_PASSWORD=${{DB_PW:-{_FAKE}}}", "secret_assignment", id="shell-default"),
    pytest.param(f"password=${{DB_PW_1}}{_FAKE}", "secret_assignment", id="placeholder-prefix"),
    pytest.param("password=$ummer" + "2026", "secret_assignment", id="dollar-lower"),
    pytest.param(f"API_KEY=<{_FAKE}>", "secret_assignment", id="key-in-brackets"),
    pytest.param("password = 'Winter" + "2026(x'", "secret_assignment", id="quoted-parenthesis"),
    pytest.param("password = Winter." + "2026!(x", "secret_assignment", id="dotted-password"),
    pytest.param(f"token = jwt.decode({_B64_JSON}.{_B64_JSON}.x)", "jwt", id="jwt-in-call"),
    pytest.param(f"key = os.getenv(ghp_{_BODY})", "github_token", id="github-token-in-call"),
    pytest.param(
        "<password>Winter" + "2026(x</password>", "secret_assignment", id="xml-parenthesis"
    ),
    pytest.param("jane@example.com hunter2x!", "credential_pair", id="email-space-password"),
    pytest.param(f"jane@example.com. {_FAKE}", "credential_pair", id="email-dot-password"),
    pytest.param("jane@example.com:aB3/" + _FAKE, "credential_pair", id="password-with-slash"),
    pytest.param(f"root@10.0.0.5 {_FAKE}", "credential_pair", id="ip-password"),
    pytest.param(f"root@db.srv1:{_PW}", "credential_pair", id="host-digit-colon"),
    pytest.param(f"admin@vps.lab2 / {_PW}", "credential_pair", id="host-digit-slash"),
    pytest.param(f"root@pve.lan1\t{_PW}", "credential_pair", id="host-digit-tab"),
    pytest.param(
        "jane@example.com Winter" + "2026@home.net!", "credential_pair", id="password-with-at"
    ),
    pytest.param(f"jane@пример.рф:{_FAKE}", "credential_pair", id="idn-password"),
    pytest.param(
        f"jane@example.com, bob2@example.com:{_FAKE}", "credential_pair", id="list-then-password"
    ),
    pytest.param(
        f"clone https://jane@example.com:{_FAKE}@git.example.com/app",
        "credential_pair",
        id="url-email-user",
    ),
    pytest.param(f"ftp://deploy:{_FAKE}@example.com", "url_credentials", id="ftp-url"),
    # Hyphenated generated passwords, and values close to a description of a password (#540).
    pytest.param(f"Login: admin, password: {_GROUPS}", "secret_assignment", id="groups"),
    pytest.param(f"the password is {_GROUPS}", "password_value", id="groups-prose"),
    pytest.param(f"mật khẩu là {_GROUPS}", "password_value", id="groups-vn"),
    pytest.param(f"**Password:** {_GROUPS}", "secret_assignment", id="groups-markdown"),
    pytest.param(f"jane@example.com:{_GROUPS}", "credential_pair", id="groups-email"),
    pytest.param(f"jane@example.com / {_GROUPS}", "credential_pair", id="groups-email-slash"),
    pytest.param('{"password": "x7K9' + '-prod"}', "secret_assignment", id="hyphen-json"),
    pytest.param("password: hunter2" + "-secret!", "secret_assignment", id="hyphen-secret"),
    pytest.param("password: hunter2" + "-Encoded", "secret_assignment", id="ending-capital"),
    pytest.param("password: hunter2" + "-digit", "secret_assignment", id="word-then-unit"),
    pytest.param("password is 6-digit" + "!Xk9", "password_value", id="ending-then-more"),
    pytest.param("password=hunter2" + "-protected", "secret_assignment", id="ending-after-equals"),
    pytest.param(
        "password = hunter2" + "-protected", "secret_assignment", id="ending-after-equals-sp"
    ),
    pytest.param(
        "'password' => hunter2" + "-protected", "secret_assignment", id="ending-after-arrow"
    ),
    pytest.param(
        'password: "hunter2' + '-protected"', "secret_assignment", id="ending-after-quote"
    ),
    pytest.param(
        'password is "hunter2' + '-protected"', "password_value", id="ending-quoted-prose"
    ),
    pytest.param("password: Acme-2026" + "-only", "secret_assignment", id="other-ending"),
    pytest.param("password: 2026" + "-user", "secret_assignment", id="other-unit"),
    pytest.param("jane@example.com:hunter2" + "-protected", "credential_pair", id="ending-email"),
    pytest.param("mail _jane@example.com_ today", "email", id="email-markdown"),
    pytest.param("mail jane@example.xn--p1ai today", "email", id="email-punycode"),
    pytest.param("mail jane@example.भारत today", "email", id="email-devanagari"),
]

# Ordinary drafts the gate must let through.
MUST_PASS = [
    pytest.param("Output restricted to 5 bullets.", id="restricted"),
    pytest.param(
        "Draft an NDA template that defines what counts as confidential information.", id="nda"
    ),
    pytest.param(
        "Write a script that deduplicates customer data from two CRMs.", id="customer-data"
    ),
    pytest.param("Viết hướng dẫn bảo mật cho nhân viên mới.", id="vn-security"),
    pytest.param("Phân tích mật độ dân số Hà Nội.", id="vn-density"),
    pytest.param("Công thức trà mật ong gừng.", id="vn-honey"),
    pytest.param("Viết email nhắc nhân viên đổi mật khẩu mỗi 90 ngày.", id="vn-password-prose"),
    pytest.param("Fix this policy for arn:aws:iam::123456789012:role/Deploy", id="arn"),
    pytest.param("Customer asks about order 202410041234, draft a reply.", id="order-12"),
    pytest.param("Bug ID: ticket 123456789 crashes on login", id="bug-id-9"),
    pytest.param("Tóm tắt hợp đồng số 123456789 cho sếp.", id="vn-contract-9"),
    pytest.param("123e4567-e89b-12d3-a456-426614174000", id="uuid"),
    pytest.param("the model has a token count of 128000 tokens", id="token-count"),
    pytest.param("Write a policy explaining why passwords must be 12 characters.", id="pw-policy"),
    pytest.param("Explain how password: hashing with bcrypt works", id="pw-colon-prose"),
    pytest.param("password is at least 12 characters long", id="pw-rule"),
    pytest.param("Basic understanding of Kubernetes is enough", id="basic-prose"),
    pytest.param("Basic authentication should be replaced by OAuth2", id="basic-auth-prose"),
    pytest.param("curl -u admin https://api.example.com", id="curl-prompts-for-password"),
    pytest.param('curl -u "$USER:$PASS" https://api.example.com', id="curl-env-vars"),
    pytest.param("set maxTokens=24000000 in the config", id="max-tokens-camel"),
    pytest.param("tokenCount: 12345678", id="token-count-camel"),
    pytest.param("api_key_v2_rotation", id="snake-case"),
    pytest.param("9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", id="hash"),
    pytest.param("https://example.com/path?q=1", id="url"),
    pytest.param("~/Projects/app/src/main.py", id="path"),
    pytest.param("C:\\Users\\me\\report2026.docx", id="windows-path"),
    pytest.param("openai/gpt-4o-mini", id="slug"),
    pytest.param("v2.10.3-rc1", id="semver"),
    pytest.param("2026-10-04T12:00:00Z", id="iso-date"),
    pytest.param("report2026.xlsx", id="file-name"),
    pytest.param("db01.internal:5432", id="host-port"),
    pytest.param("Summarize!", id="one-word"),
    pytest.param("call +420 777 123 456 tomorrow", id="phone"),
    pytest.param("2021\n2022\n2023\n2024", id="years-on-lines"),
    # Luhn-valid only when read across three line breaks: a card wraps over one at most.
    pytest.param("4111\n1111\n1111\n1111", id="digit-groups-on-lines"),
    pytest.param("ISBN 978-3-16-148410-0", id="isbn"),
    pytest.param("PL2024Q3 budget review", id="code-like-word"),
    pytest.param("Contacts:\n0927 138 188\n0955 528 171", id="phone-list"),
    pytest.param("Gọi:\n0912 345 678\n0987 654 321\n0903 111 222", id="vn-phone-list"),
    pytest.param("Deadlines: 4.10.2024 5.11.2024 6.12.2025", id="dates"),
    pytest.param("Sprints: 1.10.2025 15.10.2025 29.10.2025", id="sprint-dates"),
    pytest.param("Explain why the password is base64-encoded in the Basic header.", id="pw-b64"),
    pytest.param("Write docs: the password is SHA256-hashed with a salt.", id="pw-hashed"),
    pytest.param("The new password is 6-digit, numeric only.", id="pw-6-digit"),
    pytest.param("The password was bcrypt2-hashed before 2020.", id="pw-bcrypt"),
    # The same as other people write it (#540).
    pytest.param("Explain why the password is **base64-encoded**.", id="pw-b64-bold"),
    pytest.param("**Password:** 6-digit, numeric only", id="md-pw-6-digit"),
    pytest.param("- password: `bcrypt2-hashed`", id="md-pw-bcrypt"),
    pytest.param("The password is 12-character.", id="pw-12-character"),
    pytest.param("The password is 8-64-characters-long", id="pw-range"),
    pytest.param("The password was 8-to-64-character before", id="pw-range-to"),
    pytest.param("The password is 12+-character", id="pw-minimum"),
    pytest.param("passphrase: 4-word", id="pw-4-word"),
    pytest.param("The password is AES-256-encrypted (at rest)", id="pw-aes"),
    pytest.param("The password is AES-256-GCM-encrypted", id="pw-aes-gcm"),
    pytest.param("The password is hmac-sha256-signed", id="pw-hmac"),
    pytest.param("The password is MD5/SHA1-hashed", id="pw-two-hashes"),
    pytest.param("The password is 256-bit-encrypted", id="pw-bits"),
    pytest.param("The password is PBKDF2-derived", id="pw-pbkdf2"),
    pytest.param("The password is OAuth2-based", id="pw-oauth2"),
    pytest.param("The passphrase is 90-day-old", id="pw-90-day"),
    pytest.param("Hướng dẫn đổi mật khẩu Office365 cho nhân viên mới.", id="vn-pw-product"),
    pytest.param("maxToken: 16384000", id="max-token-count"),
    pytest.param("Rename variable masterKeyId: 12345678", id="key-id"),
    pytest.param("jwks signing_key_id: kid-2024-10-04", id="signing-key-id"),
    pytest.param("meta-llama/llama-3.1-8b-instruct", id="model-slug"),
    pytest.param("notes2026.md", id="file-name-lower"),
    pytest.param("Prepare an FAQ; access is restricted: admins only", id="restricted-colon-prose"),
    pytest.param("Gửi thông tin mật khẩu mới cho nhân viên", id="vn-password-info"),
    pytest.param("Kiểm tra thông tin mật độ xây dựng", id="vn-density-info"),
    pytest.param("account 123456789012 owns the bucket", id="aws-account-id"),
    # An account ID that happens to be CCCD-shaped is still not an ID inside an ARN.
    pytest.param("Grant arn:aws:iam::001099012345:role/Deploy read access", id="arn-cccd-shaped"),
    pytest.param("Use the CCCD format 0790xxxxxxxx in the form", id="cccd-placeholder"),
    pytest.param("Order 001499123456 shipped", id="cccd-bad-century"),
    pytest.param("Ticket 003012345678 closed", id="cccd-bad-province"),
    pytest.param("Read arn:aws:s3:::bucket/001099012345.json", id="arn-resource"),
    pytest.param("Mật ong có tốt không?", id="vn-honey-line-start"),
    pytest.param("Confidential computing explained for managers", id="confidential-computing"),
    pytest.param("Restricted-access endpoints need review", id="restricted-hyphen"),
    pytest.param("Giữ thông tin mật thiết với khách hàng", id="vn-close"),
    pytest.param("Viết tài liệu mật thư cho trò chơi", id="vn-cipher"),
    pytest.param("chứng minh rằng 100000007 là số nguyên tố", id="vn-prove"),
    pytest.param("cmt line 123456789", id="cmt-lower"),
    pytest.param("labels: internal-api", id="k8s-label"),
    # Prefixes, placeholders and names close to the token formats above (#474).
    pytest.param("Which services use GOCSPX-, ya29., whsec_ and shpat_ prefixes?", id="prefixes"),
    pytest.param("Is ghs_<app id>_eyJ... the new GitHub token format?", id="ghs-placeholder"),
    pytest.param("kubectl logs xapp-1-frontend-7d9f8b6c5-x2k9p", id="xapp-pod"),
    pytest.param("POST https://discord.com/api/webhooks/{id}/{token}", id="discord-placeholder"),
    pytest.param("pip install pypi-attestations pypi-simple==1.8.0", id="pypi-package"),
    pytest.param("Compare perplexity/pplx-70b-online with llama-3.3-70b", id="pplx-model"),
    pytest.param("--- PASS: TestLogin2 (0.00s)", id="test-result"),
    pytest.param("Why does PASS=$((PASS+1)) fail in sh?", id="pass-shell-counter"),
    pytest.param(r"Explain PASS='\033[0;32mOK\033[0m'", id="pass-escape-code"),
    pytest.param("Results: PASS=12,FAIL=3,SKIP=1", id="pass-count"),
    pytest.param("Define TEST_PASS = 0x0001", id="pass-constant"),
    pytest.param("Set proxy_pass = 'http://backend1:3000' here", id="proxy-pass"),
    pytest.param("Epoch log: forward_pass: 12.53ms, num_pass=1432,num_fail=3", id="pass-metrics"),
    pytest.param("FAIL_TO_PASS: tests/test_x1.py::test_a", id="fail-to-pass"),
    pytest.param("**Password:** at least 12 characters", id="md-password-rule"),
    pytest.param("Explain <password>changeme</password><port>5432</port>", id="xml-no-digit"),
    pytest.param("Explain <maxToken>16384000</maxToken>", id="xml-count"),
    pytest.param("if password>minimum2 then fail", id="password-comparison"),
    # Version pins, git and scp addresses, placeholders and code (#475).
    pytest.param("npm i react@18.2.0 typescript@5.4.2 fails", id="version-pins"),
    pytest.param("Clone git@github.com:acme/app2.git and list the branches", id="git-address"),
    pytest.param("Clone `git@git.example.com:Acme/App2.git`.", id="git-address-mixed-case"),
    pytest.param("Clone git@github.com:acme/app2 here", id="git-address-no-suffix"),
    pytest.param("npm i git+ssh://git@github.com/acme/app2.git", id="git-ssh-url"),
    pytest.param("Pin git@github.com:acme/app2.git#v1.2 in pip", id="git-address-ref"),
    pytest.param("scp a.txt deploy@web1.example.com:/srv/App2", id="scp-address"),
    pytest.param("git clone ssh://git@example.com:2222/acme/app2.git", id="ssh-url-port"),
    pytest.param("password=${DB_PASSWORD_1}", id="placeholder-braces"),
    pytest.param('Use DB_PASS="$DB_PASS_1", then deploy', id="placeholder-quoted"),
    pytest.param('Fix {"password":"${DB_PASS_1}","port":1}', id="placeholder-json"),
    pytest.param("Set API_KEY=<your-key-1> in .env", id="placeholder-brackets"),
    pytest.param("Explain <password>${DB_PASS_1}</password>", id="placeholder-xml"),
    pytest.param("Explain <apiKey>${API_KEY_1}</apiKey>", id="placeholder-xml-key"),
    pytest.param("password = hash_password(pw1)", id="code-call"),
    pytest.param("Why does token:=parse_token(raw1) fail?", id="code-go"),
    pytest.param("token = tokens[0].strip()", id="code-index"),
    pytest.param("token = secrets.token_hex(32)", id="code-dotted-call"),
    pytest.param('password = os.environ["DB_PASS_1"]', id="code-environ"),
    pytest.param("api_key = config.keys[0]", id="code-dotted-index"),
]
