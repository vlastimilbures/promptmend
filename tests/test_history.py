import contextlib
import csv
import dataclasses
import errno
import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from promptmend import history, history_spool
from promptmend.config import Settings
from promptmend.history import HistoryError, HistoryStore
from promptmend.paths import user_data_dir

SRC = Path(history.__file__).resolve().parents[1]

# The allowlist, written out here on purpose: a column added to the schema without being
# added to this list (after a privacy review) fails test_schema_matches_allowlist.
ALLOWED = {
    "operations": [
        "id",
        "occurred_at_utc",
        "origin",
        "trigger_id",
        "kind",
        "profile_id",
        "outcome",
        "latency_ms",
        "app_version",
    ],
    "attempts": [
        "operation_id",
        "seq",
        "provider",
        "requested_model",
        "endpoint",
        "attempt",
        "status",
        "error_kind",
        "latency_ms",
        "cost_state",
        "returned_model",
        "returned_provider",
        "generation_id",
        "input_uncached",
        "cache_read",
        "cache_write",
        "output",
        "reasoning",
        "charged_amount",
        "charged_unit",
        "upstream_cost",
        "upstream_unit",
        "server_total_ms",
        "server_load_ms",
        "server_input_ms",
        "server_output_ms",
        "estimated_amount",
        "estimated_unit",
        "price_table_version",
    ],
}


_REAL_BUDGET = (history._BUDGET, history._WRITE_BUDGET)


@pytest.fixture(autouse=True)
def _generous_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    # The real ~0.25 s bound drops writes on a loaded CI runner (the first write also creates
    # the database), which made tests that only check what was stored flaky.
    monkeypatch.setattr(history, "_BUDGET", 2.25)
    monkeypatch.setattr(history, "_WRITE_BUDGET", 2.0)


def _use_real_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """For a test that checks a blocked write gives up: call after its set-up writes."""
    monkeypatch.setattr(history, "_BUDGET", _REAL_BUDGET[0])
    monkeypatch.setattr(history, "_WRITE_BUDGET", _REAL_BUDGET[1])


@pytest.fixture
def store(tmp_path: Path) -> HistoryStore:
    return HistoryStore(tmp_path / "data" / "promptmend" / history.DB_NAME)


def _op(**changes: Any) -> dict[str, Any]:
    return {
        "id": history.new_operation_id(),
        "origin": "espanso_managed",
        "trigger_id": "-i-",
        "kind": "improve",
        "profile_id": "default",
        "outcome": "ok",
        "latency_ms": 1234.5,
        **changes,
    }


def _attempt(**changes: Any) -> dict[str, Any]:
    return {
        "provider": "openrouter",
        "requested_model": "google/gemini-3.5-flash-lite",
        "endpoint": "remote",
        "attempt": 1,
        "status": 200,
        "error_kind": None,
        "latency_ms": 800.0,
        "cost_state": "reported",
        "input_uncached": 900,
        "cache_read": 100,
        "output": 300,
        "charged_amount": Decimal("0.000123456789012345678901"),
        "charged_unit": "credits",
        **changes,
    }


def _rows(store: HistoryStore, table: str) -> list[dict[str, Any]]:
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]  # noqa: S608


def _lost(store: HistoryStore) -> int:
    return store.health().lost_writes


# -- settings and paths --------------------------------------------------------------------


def test_history_is_on_by_default_with_a_year_of_retention() -> None:
    cfg = Settings.load()
    assert cfg.history is True
    assert cfg.history_retention_days == 365


def test_history_settings_parse_strictly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_HISTORY", "off")
    with pytest.raises(ValueError, match="PROMPT_HISTORY must be true or false"):
        Settings.load()
    monkeypatch.setenv("PROMPT_HISTORY", "false")
    monkeypatch.setenv("PROMPT_HISTORY_RETENTION_DAYS", "0")
    with pytest.raises(ValueError, match="PROMPT_HISTORY_RETENTION_DAYS"):
        Settings.load()


def test_data_dir_is_per_device(tmp_path: Path) -> None:
    if os.name == "nt":
        assert user_data_dir({"LOCALAPPDATA": str(tmp_path)}) == tmp_path / "promptmend"
        assert user_data_dir({}).parent.name == "Local"
    else:
        assert user_data_dir({"XDG_DATA_HOME": str(tmp_path)}) == tmp_path / "promptmend"
        assert user_data_dir({}) == Path.home() / ".local" / "share" / "promptmend"


def test_from_settings_uses_the_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_HISTORY", "false")
    monkeypatch.setenv("PROMPT_HISTORY_RETENTION_DAYS", "30")
    store = HistoryStore.from_settings(Settings.load())
    assert store.path == tmp_path / "data" / "promptmend" / history.DB_NAME
    assert (store.enabled, store.retention_days) == (False, 30)


def test_disabled_history_records_nothing(store: HistoryStore) -> None:
    store.enabled = False
    assert store.record(_op(), [_attempt()]) is True
    assert not store.path.parent.exists()


def test_importing_the_cli_or_history_loads_no_sqlite() -> None:
    code = (
        "import sys, promptmend.cli; bad = {'sqlite3', 'promptmend.history'}; "
        "print(sorted(bad & sys.modules.keys()))\n"
        "import promptmend.history; bad = {'sqlite3', 'tomllib', 'decimal'}; "
        "print(sorted(bad & sys.modules.keys()))"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60
    )
    assert result.stdout.split() == ["[]", "[]"], result.stderr


# -- schema and round trip -----------------------------------------------------------------


def test_schema_matches_allowlist(store: HistoryStore) -> None:
    assert store.record(_op(), [_attempt()])
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        tables = {
            name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert tables == ALLOWED.keys()
        for table, columns in ALLOWED.items():
            found = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            assert found == columns, table
        assert conn.execute("PRAGMA user_version").fetchone()[0] == history.SCHEMA_VERSION
        mode = "wal" if history.wal_is_safe(sqlite3.sqlite_version) else "delete"
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == mode
    assert list(history.OPERATION_COLUMNS) == ALLOWED["operations"]
    assert list(history.ATTEMPT_COLUMNS) == ALLOWED["attempts"]


@pytest.mark.parametrize(
    ("version", "safe"),
    [
        ("unknown", None),
        ("", None),
        ("3.50.4", False),
        ("3.51.2", False),
        ("3.51.3", True),
        ("3.52.0", True),
        ("4.0", True),
    ],
)
def test_wal_is_safe(version: str, safe: bool | None) -> None:
    assert history.wal_is_safe(version) is safe


def _journal(store: HistoryStore) -> str:
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        return str(conn.execute("PRAGMA journal_mode").fetchone()[0])


@pytest.mark.parametrize(("version", "mode"), [("3.50.4", "delete"), ("3.51.3", "wal")])
def test_journal_mode_follows_the_library(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch, version: str, mode: str
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version", version)
    assert store.record(_op())
    assert _journal(store) == mode
    assert store.health().journal_mode == mode


def test_old_library_switches_a_wal_database_back(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.51.3")
    assert store.record(_op())
    assert _journal(store) == "wal"
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.50.4")
    assert store.record(_op())
    assert _journal(store) == "delete"
    assert not Path(f"{store.path}-wal").exists()
    assert len(_rows(store, "operations")) == 2


def test_blocked_switch_still_records(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.51.3")
    assert store.record(_op())
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.50.4")
    # Another connection holds the WAL database open, so leaving WAL fails.
    with contextlib.closing(sqlite3.connect(store.path)) as other:
        other.execute("SELECT COUNT(*) FROM operations").fetchone()
        assert store.record(_op())
        assert store.health().journal_mode == "wal"
    assert store.health().lost_writes == 0
    assert len(_rows(store, "operations")) == 2
    assert store.record(_op())
    assert _journal(store) == "delete"


def test_money_round_trips_exactly_with_its_unit(store: HistoryStore) -> None:
    amount = Decimal("0.000123456789012345678901")
    upstream = Decimal("1E-9")
    assert store.record(
        _op(), [_attempt(upstream_cost=upstream, upstream_unit="USD"), _attempt(attempt=2)]
    )
    rows = _rows(store, "attempts")
    assert rows[0]["charged_amount"] == "0.000123456789012345678901"
    assert Decimal(rows[0]["charged_amount"]) == amount
    assert rows[0]["charged_unit"] == "credits"
    assert rows[0]["upstream_cost"] == "0.000000001"
    assert rows[0]["upstream_unit"] == "USD"
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        types = set(conn.execute("SELECT typeof(charged_amount) FROM attempts"))
    assert types == {("text",)}
    exported = io.StringIO()
    store.export(exported, "json")
    attempt = json.loads(exported.getvalue())["attempts"][0]
    assert (attempt["charged_amount"], attempt["charged_unit"]) == (str(amount), "credits")


def test_a_reported_zero_stays_zero_and_a_missing_cost_stays_unknown(store: HistoryStore) -> None:
    free = _attempt(charged_amount=Decimal(0))
    missing = _attempt(charged_amount=None, charged_unit=None, cost_state="unknown")
    assert store.record(_op(), [free, missing])
    rows = _rows(store, "attempts")
    assert (rows[0]["charged_amount"], rows[0]["cost_state"]) == ("0", "reported")
    assert (rows[1]["charged_amount"], rows[1]["cost_state"]) == (None, "unknown")


def test_a_retried_write_never_duplicates(store: HistoryStore) -> None:
    op = _op()
    attempts = [_attempt(), _attempt(attempt=2)]
    assert store.record(op, attempts)
    assert store.record(op, attempts)
    assert len(_rows(store, "operations")) == 1
    assert [(r["operation_id"], r["seq"]) for r in _rows(store, "attempts")] == [
        (op["id"], 1),
        (op["id"], 2),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"id": "not-a-random-id"},
        {"origin": "somewhere"},
        {"kind": "rewrite"},
        {"outcome": "Failed with a long message"},
        {"occurred_at_utc": "2026-10-04"},
        {"occurred_at_utc": datetime(2026, 10, 4)},  # naive on purpose
    ],
)
def test_an_invalid_record_is_dropped_and_counted(
    store: HistoryStore, change: dict[str, object]
) -> None:
    assert store.record(_op(**change)) is False
    assert _lost(store) == 1


@pytest.mark.parametrize("change", [{"endpoint": "cloud"}, {"provider": "open router"}])
def test_an_invalid_attempt_drops_the_whole_record(
    store: HistoryStore, change: dict[str, str]
) -> None:
    assert store.record(_op(), [_attempt(), _attempt(**change)]) is False
    assert not store.path.exists() or _rows(store, "operations") == []


@pytest.mark.parametrize(
    "change",
    [
        {"charged_unit": None},
        {"charged_unit": "EUR"},
        {"charged_amount": Decimal(-1)},
        {"charged_amount": Decimal("NaN")},
        {"charged_amount": "lots"},
        {"charged_amount": [1]},
    ],
)
def test_a_bad_cost_is_unknown_and_the_record_is_kept(
    store: HistoryStore, change: dict[str, object]
) -> None:
    assert store.record(_op(), [_attempt(**change)])
    row = _rows(store, "attempts")[0]
    assert (row["charged_amount"], row["charged_unit"], row["cost_state"]) == (
        None,
        None,
        "unknown",
    )
    assert row["output"] == 300


def test_a_negative_zero_is_stored_as_zero(store: HistoryStore) -> None:
    assert store.record(_op(), [_attempt(charged_amount=Decimal("-0.000"))])
    row = _rows(store, "attempts")[0]
    assert (row["charged_amount"], row["cost_state"]) == ("0.000", "reported")


# -- privacy -------------------------------------------------------------------------------

KEY = "sk-or-v1-" + "0123456789abcdef" * 4
# Values that must never be stored in any identifier column.
HOSTILE = [
    "SENTINEL draft about the merger",
    "I am SENTINEL Head of Data",
    "/Users/SENTINEL/secret.txt",
    "C:\\Users\\SENTINEL\\secret.txt",
    "SENTINEL:p4ss@host",
    "SENTINEL@example.com",
    "SENTINEL" + "aB3xY9" * 6,  # a bare token
    "x/SENTINEL" + "Q7z!K2" * 4,  # one inside a model-like path
    '{"choices": "SENTINEL body"}',
    KEY,
]
OPERATION_IDENTS = ("trigger_id", "profile_id", "app_version")
ATTEMPT_IDENTS = (
    "provider",
    "requested_model",
    "returned_model",
    "returned_provider",
    "generation_id",
    "error_kind",
)


def _assert_nothing_leaked(store: HistoryStore, *needles: Any) -> None:
    stored = b"".join(p.read_bytes() for p in store.path.parent.iterdir() if p.is_file())
    as_json, as_csv = io.StringIO(), io.StringIO()
    store.export(as_json, "json")
    store.export(as_csv, "csv")
    texts = [as_json.getvalue(), as_csv.getvalue(), repr(store.health())]
    for needle in needles:
        assert needle.encode() not in stored
        assert all(needle not in text for text in texts)


def test_sentinels_never_reach_any_column_exports_or_health(store: HistoryStore) -> None:
    unlisted = {
        "prompt": "SENTINEL draft",
        "output": "SENTINEL rewrite",
        "persona": "SENTINEL persona",
        "form": "SENTINEL-form-pick",
        "raw_body": "SENTINEL body",
        "api_key": KEY,
    }
    assert store.record(_op(**unlisted), [_attempt(**unlisted)])
    for value in HOSTILE:
        for column in OPERATION_IDENTS:
            assert store.record(_op(**{column: value}), [_attempt()]), (column, value)
        for column in ATTEMPT_IDENTS:
            stored = store.record(_op(), [_attempt(**{column: value})])
            assert stored is (column != "provider"), (column, value)
    assert store.record(_op(latency_ms="SENTINEL"), [_attempt(latency_ms="SENTINEL")])
    _assert_nothing_leaked(store, "SENTINEL", KEY)
    for row in _rows(store, "operations")[1:]:
        assert {row["trigger_id"], row["profile_id"]} <= {"-i-", "default", None}


def test_extra_patterns_keep_a_slug_shaped_sentinel_out(store: HistoryStore) -> None:
    # A slug is indistinguishable from a model or provider name by shape; the user's own
    # PROMPT_EXTRA_PATTERNS catch it, and an invalid pattern drops the write instead.
    store.extra_patterns = "sentinel"
    for column in (*OPERATION_IDENTS, *ATTEMPT_IDENTS):
        op = _op(**{column: "SENTINEL-form-pick"} if column in OPERATION_IDENTS else {})
        attempt = _attempt(**{column: "SENTINEL-form-pick"} if column in ATTEMPT_IDENTS else {})
        assert store.record(op, [attempt]) is (column != "provider")
    _assert_nothing_leaked(store, "SENTINEL")
    store.extra_patterns = "("
    assert store.record(_op(), [_attempt()]) is False


def test_real_identifiers_are_kept(store: HistoryStore) -> None:
    models = [
        "google/gemini-3.5-flash-lite",
        "meta-llama/Llama-3.3-70B-Instruct:free",
        "hf.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M",
        "qwen3:8b",
        "claude-sonnet-5",
    ]
    for model in models:
        assert store.record(
            _op(trigger_id="-iok-", profile_id="my-profile_2"),
            [
                _attempt(
                    requested_model=model,
                    returned_model=model,
                    returned_provider="Google",
                    generation_id="gen-1759-AbC123xyz",
                    error_kind="timeout",
                ),
                _attempt(provider="anthropic", generation_id="msg_01ABCdefGHI"),
            ],
        )
    rows = _rows(store, "attempts")
    assert [r["requested_model"] for r in rows[::2]] == models
    assert [r["returned_model"] for r in rows[::2]] == models
    assert {r["generation_id"] for r in rows} == {"gen-1759-AbC123xyz", "msg_01ABCdefGHI"}
    assert {r["error_kind"] for r in rows} == {"timeout", None}
    assert {r["returned_provider"] for r in rows} == {"Google", None}
    ops = _rows(store, "operations")
    assert {(r["trigger_id"], r["profile_id"]) for r in ops} == {("-iok-", "my-profile_2")}


# -- fail-open writer ----------------------------------------------------------------------


def test_a_locked_database_spools_the_write_within_the_budget(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert store.record(_op())
    with contextlib.closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        _use_real_budget(monkeypatch)
        started = time.monotonic()
        assert store.record(_op()) is False
        # Generous bound: the budget is 0.25 s; this only catches a writer that blocks.
        assert time.monotonic() - started < 5
        other.execute("ROLLBACK")
    assert not store.lost_path.exists()
    health = store.health()
    assert (health.lost_writes, health.spooled, health.operations) == (0, 1, 1)
    assert not health.tracking_incomplete


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores modes")
def test_a_read_only_database_never_raises(store: HistoryStore) -> None:
    assert store.record(_op())
    store.path.chmod(stat.S_IREAD)
    try:
        assert store.record(_op()) is False
    finally:
        # SQLite gives a -wal/-shm it creates the database's mode, so restore those too.
        for suffix in ("", "-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                Path(f"{store.path}{suffix}").chmod(stat.S_IREAD | stat.S_IWRITE)
    assert store.health().spooled == 1
    assert store.replay() == 1
    assert store.health().operations == 2


def test_a_corrupt_database_never_raises_and_reset_recovers(store: HistoryStore) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(b"this is not an sqlite database, just junk " * 200)
    assert store.record(_op()) is False
    health = store.health()
    assert health.error == "corrupt"
    assert (health.lost_writes, health.spooled) == (0, 1)
    with pytest.raises(HistoryError, match="corrupt"):
        store.stats()
    store._mark_lost()
    store.reset()
    assert not store.lost_path.exists()
    assert store._spool_files() == []
    assert store.record(_op())
    assert store.health().operations == 1


def test_when_database_and_sidecar_both_fail_nothing_raises(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    store = HistoryStore(blocker / "promptmend" / history.DB_NAME)
    assert store.record(_op(), [_attempt()]) is False
    assert store._mark_lost() is False
    health = store.health()
    assert (health.exists, health.tracking_incomplete) == (False, True)


# -- spool (#213) ---------------------------------------------------------------------------


def _spool_one(store: HistoryStore, monkeypatch: pytest.MonkeyPatch, **op: Any) -> str:
    """Spools one record (with an attempt) behind an exclusive lock; returns its id."""
    assert store.record(_op())
    record = _op(**op)
    with contextlib.closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with monkeypatch.context() as patch:
            patch.setattr(history, "_WRITE_BUDGET", 0.05)
            assert store.record(record, [_attempt()]) is False
        other.execute("ROLLBACK")
    op_id: str = record["id"]
    return op_id


def _spool(store: HistoryStore) -> dict[str, Any]:
    spool: dict[str, Any] = json.loads(store._spool_files()[0].read_text("utf-8"))
    return spool


def _entry(op_id: str) -> dict[str, Any]:
    """A valid record as a waiting file holds it, with one attempt."""
    return {
        "operation": {**_op(id=op_id), "occurred_at_utc": "2026-10-07T13:40:59.566218Z"},
        "attempts": [_attempt(charged_amount="0.001")],
    }


def _wait(store: HistoryStore, *entries: object, name: str = "") -> Path:
    """Writes a waiting file holding ``entries``, under ``name`` or a new id's name."""
    name = name or f"{history_spool.SPOOL_NAME}.{history.new_operation_id()}.json"
    store.path.parent.mkdir(parents=True, exist_ok=True)
    path = store.path.with_name(name)
    path.write_text(json.dumps({"version": 1, "records": entries}), "utf-8")
    return path


def _ids(count: int) -> list[str]:
    return [f"{n:032x}" for n in range(count)]


def _stored(store: HistoryStore) -> list[str]:
    """The ids in the database, each with its one attempt."""
    ids = sorted(r["id"] for r in _rows(store, "operations"))
    assert sorted(r["operation_id"] for r in _rows(store, "attempts")) == ids
    return ids


def test_a_spooled_record_is_stored_by_the_next_write(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    spooled = _spool_one(store, monkeypatch)
    assert store.health().spooled == 1
    assert store.record(_op())
    assert store._spool_files() == []
    assert not store.lost_path.exists()
    ops = {r["id"] for r in _rows(store, "operations")}
    assert spooled in ops
    assert len(ops) == 3
    attempts = _rows(store, "attempts")
    assert [(a["operation_id"], a["charged_amount"]) for a in attempts] == [
        (spooled, "0.000123456789012345678901")
    ]
    # A second replay of the same record never duplicates a row.
    assert store.record(_op())
    assert len(_rows(store, "attempts")) == 1


# SQLite holds signed 64-bit integers: a count outside them is not stored, the run is.
def test_a_count_sqlite_cannot_hold_is_left_out(store: HistoryStore) -> None:
    attempt = _attempt(output=2**63, input_uncached=2**63 - 1, cache_read=-(2**63) - 1)
    assert store.record(_op(), [attempt])
    (row,) = _rows(store, "attempts")
    assert (row["output"], row["input_uncached"], row["cache_read"]) == (None, 2**63 - 1, None)
    # Nor does a waiting record that holds one stop a later write.
    entry = _entry(_ids(1)[0])
    entry["attempts"][0]["output"] = 2**63
    _wait(store, entry)
    assert store.record(_op())
    assert (store.health().spooled, _lost(store)) == (0, 0)


def _wait_refused(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Three waiting files, the middle one with a record that passes validation and that SQLite
    refuses; returns their ids."""
    ids = _ids(3)
    for op_id in ids:
        entry = _entry(op_id)
        if op_id == ids[1]:
            entry["attempts"][0]["output"] = 2**63
        _wait(store, entry, name=f"{history_spool.SPOOL_NAME}.{op_id}.json")
    monkeypatch.setattr(history, "_int", lambda value: value)
    return ids


# A waiting record SQLite refuses costs neither the new record nor, at the next replay, the
# other waiting ones; it is counted as lost once and not tried again.
def test_a_refused_waiting_record_blocks_nothing(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _wait_refused(store, monkeypatch)
    new = _op()
    assert store.record(new, [_attempt()])
    assert _stored(store) == [new["id"]]
    assert (store.health().spooled, _lost(store)) == (3, 0)
    assert store.replay() == 2
    assert _stored(store) == sorted([ids[0], ids[2], new["id"]])
    assert (store.health().spooled, _lost(store)) == (0, 1)
    assert store.replay() == 0
    assert _lost(store) == 1


# The one spool file of 0.27.0 holds many records: only the refused one is lost.
def test_a_refused_record_leaves_the_others_of_its_file(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _ids(3)
    entries = [_entry(op_id) for op_id in ids]
    entries[1]["attempts"][0]["output"] = 2**63
    _wait(store, *entries)
    monkeypatch.setattr(history, "_int", lambda value: value)
    assert store.replay() == 2
    assert _stored(store) == sorted([ids[0], ids[2]])
    assert (store.health().spooled, _lost(store)) == (0, 1)


# A lock met while the files are stored one by one ends the replay: what is left waits, uncounted.
def test_a_lock_while_storing_each_file_loses_nothing(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wait_refused(store, monkeypatch)
    real, calls = store._write, []

    def write(records: list[history_spool.Record], *args: Any) -> None:
        calls.append(len(records))
        if len(calls) == 2:
            raise sqlite3.OperationalError("database is locked")
        real(records, *args)

    monkeypatch.setattr(store, "_write", write)
    assert store.replay() == 0
    assert calls == [3, 1]
    assert (store.health().spooled, _lost(store)) == (3, 0)


def test_the_spool_holds_only_the_allowlisted_columns(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _spool_one(store, monkeypatch)
    spool = _spool(store)
    assert set(spool) == {"version", "records"}
    (entry,) = spool["records"]
    assert set(entry) == {"operation", "attempts"}
    assert set(entry["operation"]) == set(history.OPERATION_COLUMNS)
    assert {key for at in entry["attempts"] for key in at} == set(history.ATTEMPT_COLUMNS)
    # Planted keys are never read back.
    entry["draft"] = "SENTINEL draft text"
    entry["operation"]["draft"] = "SENTINEL draft text"
    entry["attempts"][0]["response"] = "SENTINEL reply text"
    store._spool_files()[0].write_text(json.dumps(spool), "utf-8")
    assert store.replay() == 1
    assert b"SENTINEL" not in store.path.read_bytes()
    assert store._spool_files() == []


def test_a_secret_planted_in_the_spool_is_rejected_on_replay(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep = _spool_one(store, monkeypatch)
    spool = _spool(store)
    bad = json.loads(json.dumps(spool["records"][0]))
    bad["operation"]["id"] = planted = history.new_operation_id()
    bad["attempts"][0]["provider"] = KEY
    spool["records"].insert(0, bad)
    store._spool_files()[0].write_text(json.dumps(spool), "utf-8")
    assert store.record(_op())
    ids = {r["id"] for r in _rows(store, "operations")}
    assert keep in ids
    assert planted not in ids
    assert KEY.encode() not in store.path.read_bytes()
    assert _lost(store) == 1
    assert store._spool_files() == []


@pytest.mark.parametrize("model", ["WizardLM2:8x22b", "MiniCPM4.1-8B", KEY])
def test_a_run_whose_model_name_looks_like_a_secret_is_kept_without_the_name(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    at = _attempt(requested_model=model, returned_model=model)
    assert store.record(_op(), [at])
    with monkeypatch.context() as patch:
        patch.setattr(HistoryStore, "_write", _timeout)
        assert store.record(_op(), [at]) is False
    (entry,) = _spool(store)["records"]
    assert entry["attempts"][0]["requested_model"] == "not-recorded"
    _assert_nothing_leaked(store, model)  # its export replays the spool
    assert [run.requested_model for run in store.last()] == ["not-recorded"] * 2
    assert [(row.key, row.operations) for row in store.stats("model")] == [("not-recorded", 2)]
    assert store.health().lost_writes == 0


@pytest.mark.parametrize(("days", "incomplete"), [(29, True), (31, False)])
def test_an_old_loss_does_not_leave_the_tracking_incomplete(
    store: HistoryStore, days: int, incomplete: bool
) -> None:
    assert store.record(_op())
    last = store.cutoff(timedelta(days=days))
    store.lost_path.write_text(json.dumps({"lost_writes": 2, "last_lost_utc": last}), "utf-8")
    health = store.health()
    assert (health.lost_writes, health.tracking_incomplete) == (2, incomplete)


@pytest.mark.parametrize(
    "content",
    [
        b"\x00 not json at all",
        b"[1, 2, 3]",
        json.dumps({"version": 99, "records": []}).encode(),
        json.dumps({"version": 1, "records": "nope"}).encode(),
        b" " * (512 * 1024 + 1),
    ],
    ids=["junk", "list", "version", "records", "oversize"],
)
def test_a_corrupt_spool_is_ignored_and_counted(store: HistoryStore, content: bytes) -> None:
    store.path.parent.mkdir(parents=True)
    store.spool_path.write_bytes(content)
    assert store.health().tracking_incomplete
    assert store.record(_op())
    assert _lost(store) == 1
    assert store._spool_files() == []
    assert store.health().operations == 1


def test_bad_spool_entries_are_skipped_and_counted(store: HistoryStore) -> None:
    good = {
        "operation": {**_op(), "occurred_at_utc": "2026-10-07T13:40:59.566218Z"},
        "attempts": [],
    }
    bad_time = {"operation": {**_op(), "occurred_at_utc": "yesterday"}, "attempts": []}
    store.path.parent.mkdir(parents=True)
    records = [good, "text", {"operation": [], "attempts": []}, bad_time, {**good, "attempts": [1]}]
    store.spool_path.write_text(json.dumps({"version": 1, "records": records}), "utf-8")
    assert store.replay() == 1
    assert _lost(store) == 4
    assert [r["occurred_at_utc"] for r in _rows(store, "operations")] == [
        "2026-10-07T13:40:59.566218Z"
    ]


def test_a_full_spool_counts_the_record_as_lost(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history_spool, "_SPOOL_LIMIT", 2)
    assert store.record(_op())
    with contextlib.closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        monkeypatch.setattr(history, "_WRITE_BUDGET", 0.05)
        for _ in range(3):
            assert store.record(_op()) is False
        other.execute("ROLLBACK")
    health = store.health()
    assert (health.spooled, health.lost_writes) == (2, 1)


def _timeout(*args: Any, **kwargs: Any) -> None:
    raise TimeoutError("history write budget spent")


def test_a_full_disk_counts_the_record_as_lost(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(self: Path, text: str, *args: Any, **kwargs: Any) -> int:
        self.write_bytes(text.encode()[:20])
        raise OSError(errno.ENOSPC, "disk full")

    def no_file(*args: Any, **kwargs: Any) -> int:
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(HistoryStore, "_write", _timeout)
    monkeypatch.setattr(Path, "write_text", full)
    assert store.record(_op()) is False
    # Half a file is not left behind: a disk that stays full would collect one per trigger.
    assert [p for p in store.path.parent.iterdir() if p.name.startswith("history.spool")] == []
    # An empty file still fits: it counts the loss, holds nothing, and reset() removes it.
    (drop,) = store._drop_files()
    assert drop.read_bytes() == b""
    health = store.health()
    assert (health.spooled, health.lost_writes, health.tracking_incomplete) == (0, 1, True)
    with monkeypatch.context() as patch:
        patch.setattr(os, "open", no_file)
        assert store.record(_op()) is False  # not even that one: nothing raises
    store.reset()
    assert list(store.path.parent.iterdir()) == []


@pytest.mark.parametrize("op_id", ["../../outside", "A" * 32, "a" * 31, "a" * 32 + "\n", 5])
def test_only_our_own_ids_reach_a_file_name(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, op_id: object
) -> None:
    monkeypatch.setattr(HistoryStore, "_write", _timeout)
    assert store.record(_op(id=op_id)) is False
    written = {path for path in tmp_path.rglob("*") if path.is_file()}
    assert written == {tmp_path / ".env", *store._drop_files()}  # .env: conftest's
    assert _lost(store) == 1


# Each step at which a process can be killed, in a real process that ends there (os._exit).
_KILLED = """
import os, sys
from pathlib import Path
from promptmend.history import HistoryStore
store, step, op_id = HistoryStore(Path(sys.argv[1])), sys.argv[2], sys.argv[3]

def timeout(*args, **kwargs):
    raise TimeoutError

def die_in(owner, name, first=None):
    def killed(*args, **kwargs):
        if first:
            first(*args, **kwargs)
        os._exit(9)
    setattr(owner, name, killed)

if step == "file written":
    die_in(os, "replace")
elif step == "file in place":
    die_in(os, "replace", os.replace)
elif step == "taken over":
    die_in(HistoryStore, "_load_spool")
elif step == "committed":
    die_in(HistoryStore, "_settle_spool")
elif step == "loss counted":
    die_in(Path, "unlink")
elif step == "removed":
    die_in(Path, "unlink", Path.unlink)
if step.startswith("file "):
    HistoryStore._write = timeout
    at = {"provider": "ollama", "requested_model": "m", "endpoint": "loopback", "latency_ms": 1.0}
    store.record({"id": op_id, "origin": "direct", "kind": "improve", "outcome": "ok"}, [at])
else:
    store.replay()
"""


@pytest.mark.parametrize(
    ("step", "waiting"),
    [
        ("file written", None),
        ("file in place", None),
        ("taken over", history_spool.SPOOL_NAME),
        ("committed", ""),
        ("loss counted", ""),
        ("removed", ""),
    ],
)
def test_a_kill_at_any_step_leaves_a_record_whole_or_absent(
    store: HistoryStore, step: str, waiting: str | None
) -> None:
    op_id = history.new_operation_id()
    if waiting is not None:
        _wait(store, _entry(op_id), "not a record", name=waiting)
    proc = subprocess.run(
        [sys.executable, "-c", _KILLED, str(store.path), step, op_id],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 9, proc.stderr
    store.replay()
    assert store.record(_op(id="f" * 32), [_attempt()])
    # Killed before the file is in place, record() never returned: the record is not there.
    assert _stored(store) == sorted([*([] if step == "file written" else [op_id]), "f" * 32])
    assert store.health().spooled == 0
    assert _lost(store) == (0 if waiting is None else 1)  # the entry that is not valid
    temps = list(store.path.parent.glob("*.tmp"))
    assert len(temps) == (1 if step == "file written" else 0)


# A 0.27.0 process that still runs during an upgrade adds a record to `history.spool` between
# our read of it and our delete: it replaces the file with what it read plus its own.
def test_a_record_an_old_process_adds_meanwhile_is_kept(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _ids(2)
    _wait(store, _entry(first), name=history_spool.SPOOL_NAME)
    real_write = HistoryStore._write

    def write(self: HistoryStore, *args: Any, **kwargs: Any) -> None:
        _wait(store, _entry(first), _entry(second), name=history_spool.SPOOL_NAME)
        real_write(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(HistoryStore, "_write", write)
        store.replay()
    store.replay()
    assert _stored(store) == [first, second]
    assert (store.health().spooled, store.health().lost_writes) == (0, 0)


def test_the_files_of_an_earlier_release_are_read(store: HistoryStore) -> None:
    ids = _ids(3)
    _wait(store, _entry(ids[0]), _entry(ids[1]), name=history_spool.SPOOL_NAME)
    marker = json.dumps({"lost_writes": 3, "last_lost_utc": "2026-10-01T09:00:00.000000Z"})
    store.lost_path.write_text(marker, "utf-8")
    health = store.health()
    assert (health.spooled, health.lost_writes) == (2, 3)
    assert store.record(_op(id=ids[2]), [_attempt()])
    assert _stored(store) == ids
    assert store._spool_files() == []
    assert store._mark_lost()
    assert _lost(store) == 4
    assert store.lost_path.read_text("utf-8") == marker  # read, never written


@pytest.mark.parametrize("refused", ["open", "replace"])
def test_a_waiting_file_in_use_is_left_for_later(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch, refused: str
) -> None:
    ids = _ids(2)
    path = _wait(store, _entry(ids[0]), name=history_spool.SPOOL_NAME)

    def in_use(*args: Any, **kwargs: Any) -> None:
        raise PermissionError(errno.EACCES, "open elsewhere (Windows)")

    with monkeypatch.context() as patch:
        patch.setattr(Path, refused, in_use)
        assert store.record(_op(id=ids[1]), [_attempt()])
    assert _stored(store) == ids[1:]
    assert path.exists() is (refused == "replace")
    assert store.replay() == 1
    assert _stored(store) == ids
    assert _lost(store) == 0


def test_a_waiting_file_that_cannot_be_deleted_is_stored_and_counted_once(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _ids(3)
    _wait(store, _entry(ids[0]), "not a record")

    def held_open(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(errno.EACCES, "open elsewhere (Windows)")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", held_open)
        assert store.record(_op(id=ids[1]), [_attempt()])
        assert store.record(_op(id=ids[2]), [_attempt()])
        assert len(store._spool_files()) == 1
        assert _lost(store) == 1
    store.replay()
    assert _stored(store) == ids
    assert store._spool_files() == []
    assert _lost(store) == 1


def _slow_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """A clock for record() that a test moves by hand, with the real budgets."""
    _use_real_budget(monkeypatch)
    now = [100.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], time=time.time, sleep=time.sleep)
    monkeypatch.setattr(history, "time", clock)
    monkeypatch.setattr(history_spool, "time", clock)
    return now


@pytest.mark.parametrize(("seconds", "taken"), [(0.0, 12), (0.03, 2), (0.06, 1)])
def test_a_trigger_reads_waiting_files_for_a_limited_time(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch, seconds: float, taken: int
) -> None:
    assert store.record(_op(id="f" * 32), [_attempt()])
    for op_id in _ids(12):
        _wait(store, _entry(op_id))
    real_load = HistoryStore._load_spool
    with monkeypatch.context() as patch:
        now = _slow_clock(patch)

        def load(self: HistoryStore, path: Path) -> list[object]:
            now[0] += seconds
            return real_load(self, path)

        patch.setattr(HistoryStore, "_load_spool", load)
        assert store.record(_op(id="e" * 32), [_attempt()])
    assert len(store._spool_files()) == 12 - taken
    assert len(_stored(store)) == 2 + taken
    assert store.replay() == 12 - taken  # a management command takes all
    assert _stored(store) == [*_ids(12), "e" * 32, "f" * 32]


def test_record_stays_within_its_budget_when_every_file_is_slow(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert store.record(_op(id="f" * 32), [_attempt()])
    for op_id in _ids(200):
        _wait(store, _entry(op_id))
    real_load, real_unlink = HistoryStore._load_spool, Path.unlink
    with monkeypatch.context() as patch:
        now = _slow_clock(patch)

        def load(self: HistoryStore, path: Path) -> list[object]:
            now[0] += 0.01
            return real_load(self, path)

        def unlink(self: Path, missing_ok: bool = False) -> None:
            now[0] += 0.06
            real_unlink(self, missing_ok)

        patch.setattr(HistoryStore, "_load_spool", load)
        patch.setattr(Path, "unlink", unlink)
        assert store.record(_op(id="e" * 32), [_attempt()])
        assert now[0] - 100.0 <= history._BUDGET + 0.06  # the delete under way ends
    assert 190 < len(store._spool_files()) < 200
    store.replay()  # storing the rest again changes nothing
    assert _stored(store) == [*_ids(200), "e" * 32, "f" * 32]
    assert store._spool_files() == []


def test_health_combines_the_marker_and_the_drop_files(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.path.parent.mkdir(parents=True)
    store.lost_path.write_text(
        json.dumps({"lost_writes": 2, "last_lost_utc": "2026-10-01T09:00:00.000000Z"}), "utf-8"
    )
    assert store._mark_lost(2)
    health = store.health()
    assert health.lost_writes == 4
    assert health.last_lost_utc is not None
    assert health.last_lost_utc > "2026-10-01T09:00:00.000000Z"

    def unlistable(self: HistoryStore) -> list[Path]:
        raise PermissionError("cannot list the folder")

    monkeypatch.setattr(HistoryStore, "_drop_files", unlistable)
    health = store.health()
    assert (health.lost_writes, health.tracking_incomplete) == (2, True)


def test_many_invalid_entries_take_one_drop_file(store: HistoryStore) -> None:
    _wait(store, *[0] * 5000)
    assert store.replay() == 0
    (drop,) = store._drop_files()
    assert drop.name.endswith(".5000.drop")
    assert store._spool_files() == []
    assert _lost(store) == 5000


def test_past_the_limit_a_loss_only_renews_the_time_of_the_last_one(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history_spool, "_DROP_LIMIT", 3)
    store.path.parent.mkdir(parents=True)
    for _ in range(3):
        assert store._mark_lost()
    old = time.time() - timedelta(days=40).total_seconds()
    for drop in store._drop_files():
        os.utime(drop, (old, old))
    assert not store.health().tracking_incomplete
    assert store._mark_lost()
    assert len(store._drop_files()) == 3
    health = store.health()
    assert (health.lost_writes, health.tracking_incomplete) == (3, True)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_drop_file_is_owner_only(store: HistoryStore) -> None:
    store.path.parent.mkdir(parents=True)
    assert store._mark_lost(1)
    (drop,) = store._drop_files()
    assert stat.S_IMODE(drop.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "name",
    [
        "history.lost.x.drop",
        f"history.lost.{'a' * 32}.0.drop",
        f"history.lost.{'a' * 32}.01.drop",
        f"history.lost.{'a' * 32}.-3.drop",
        f"history.lost.{'a' * 32}.².drop",
        f"history.lost.{'a' * 32}.drop",
    ],
)
def test_a_drop_file_of_another_shape_counts_once_and_is_reported(
    store: HistoryStore, name: str
) -> None:
    store.path.parent.mkdir(parents=True)
    (store.path.parent / name).touch()
    health = store.health()
    assert (health.lost_writes, health.tracking_incomplete) == (1, True)


def test_a_drop_file_removed_while_health_reads_is_skipped(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert store.record(_op())
    gone = store.lost_path.with_name(f"{history_spool.LOST_NAME}.{'b' * 32}.4.drop")
    monkeypatch.setattr(HistoryStore, "_drop_files", lambda self: [gone])
    health = store.health()  # a concurrent reset() removed it between the listing and stat
    assert (health.lost_writes, health.tracking_incomplete) == (0, False)


def test_a_waiting_file_that_is_not_valid_is_counted_once(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.path.parent.mkdir(parents=True)
    store.spool_path.write_text("{not json", "utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(HistoryStore, "_write", _timeout)
        assert store.record(_op()) is False
    assert len(store._spool_files()) == 2  # nothing is dropped before a write succeeds
    assert store.replay() == 1
    assert store._spool_files() == []
    assert _lost(store) == 1


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX directory modes, which root ignores",
)
def test_a_folder_that_cannot_be_listed_never_hides_the_drop_files(store: HistoryStore) -> None:
    store.path.parent.mkdir(parents=True)
    for _ in range(3):
        assert store._mark_lost(1)
    # Write and search but no read (Windows: an ACL denying List Folder): Path.glob would
    # return [] here and hide all three.
    store.path.parent.chmod(0o300)
    try:
        health = store.health()
        with pytest.raises(HistoryError, match="cannot clear"):
            store.reset()
    finally:
        store.path.parent.chmod(stat.S_IRWXU)
    assert health.tracking_incomplete
    assert store.health().lost_writes == 3
    store.reset()
    assert store.health().lost_writes == 0


def test_a_drop_file_with_an_odd_time_is_still_counted(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.path.parent.mkdir(parents=True)
    assert store._mark_lost(2)
    assert store._mark_lost(3)

    class OddTime(datetime):
        @classmethod
        def fromtimestamp(cls, t: float, tz: Any = None) -> Any:
            raise OverflowError("timestamp out of range")

    monkeypatch.setattr(history, "datetime", OddTime)
    health = store.health()
    assert (health.lost_writes, health.last_lost_utc) == (5, None)


def test_a_drop_file_that_cannot_be_created_is_reported(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert HistoryStore(blocker / history.DB_NAME)._mark_lost(1) is False


# #213: the first write on a slow machine (endpoint scanning) ran past its budget and was lost.
def test_a_first_write_that_times_out_is_replayed_by_stats(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_real_budget(monkeypatch)
    real_write = HistoryStore._write
    calls: list[float] = []

    def slow_first(self: HistoryStore, *args: Any, **kwargs: Any) -> None:
        calls.append(args[1])
        if len(calls) == 1:
            raise TimeoutError("history write budget spent")
        real_write(self, *args, **kwargs)

    monkeypatch.setattr(HistoryStore, "_write", slow_first)
    assert store.record(_op(trigger_id="-i-"), [_attempt()]) is False
    assert store.health().spooled == 1
    (row,) = store.stats()
    assert (row.key, row.operations, row.attempts) == ("-i-", 1, 1)
    health = store.health()
    assert (health.spooled, health.lost_writes) == (0, 0)


def test_an_empty_database_file_still_gets_the_creating_budget(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    deadlines: list[float] = []
    monkeypatch.setattr(
        HistoryStore, "_write", lambda self, records, deadline, *a, **k: deadlines.append(deadline)
    )
    clock = SimpleNamespace(monotonic=lambda: 100.0, time=time.time, sleep=time.sleep)
    monkeypatch.setattr(history, "time", clock)
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(b"")
    assert store.record(_op())
    assert deadlines == [100.0 + history._WRITE_BUDGET + history._CREATE_EXTRA]


def test_export_replays_the_spool(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    spooled = _spool_one(store, monkeypatch)
    out = io.StringIO()
    assert store.export(out) == 2
    assert spooled in out.getvalue()


# -- last (#400) ----------------------------------------------------------------------------


def test_last_lists_the_newest_first_with_the_last_attempt(store: HistoryStore) -> None:
    start = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
    persona = _op(
        occurred_at_utc=start, kind="persona", trigger_id="-p-", profile_id=None, latency_ms=None
    )
    retried = _op(occurred_at_utc=start + timedelta(seconds=2), outcome="error_marker")
    single = _op(occurred_at_utc=start + timedelta(seconds=1))
    assert store.record(persona)
    assert store.record(
        retried,
        [
            _attempt(status=503, error_kind="non_2xx"),
            _attempt(
                attempt=2,
                provider="ollama",
                requested_model="qwen3:8b",
                endpoint="loopback",
                status=None,
                error_kind="timeout",
            ),
        ],
    )
    assert store.record(single, [_attempt()])
    runs = store.last(10)
    assert [run.occurred_at_utc for run in runs] == [
        "2026-11-28T09:00:02.000000Z",
        "2026-11-28T09:00:01.000000Z",
        "2026-11-28T09:00:00.000000Z",
    ]
    assert runs[0] == history.LastRun(
        occurred_at_utc="2026-11-28T09:00:02.000000Z",
        origin="espanso_managed",
        trigger_id="-i-",
        kind="improve",
        profile_id="default",
        outcome="error_marker",
        latency_ms=1234.5,
        attempts=2,
        provider="ollama",
        requested_model="qwen3:8b",
        error_kind="timeout",
    )
    assert (runs[1].attempts, runs[1].provider, runs[1].error_kind) == (1, "openrouter", None)
    # An operation with no attempt is listed too.
    assert (runs[2].kind, runs[2].attempts, runs[2].provider, runs[2].latency_ms) == (
        "persona",
        0,
        None,
        None,
    )
    assert store.last(1) == runs[:1]
    # Only the operation's own and the attempts' allowlisted columns reach a run.
    names = {f.name for f in dataclasses.fields(history.LastRun)} - {"attempts"}
    assert names <= set(history.OPERATION_COLUMNS) | set(history.ATTEMPT_COLUMNS)


def test_last_replays_the_spool(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    _spool_one(store, monkeypatch, outcome="gate_blocked")
    assert store._spool_files()
    runs = store.last(5)
    assert store._spool_files() == []
    assert sorted(run.outcome for run in runs) == ["gate_blocked", "ok"]


def test_last_of_no_history_is_empty_and_creates_nothing(store: HistoryStore) -> None:
    assert store.last() == []
    assert not store.path.exists()
    with pytest.raises(ValueError, match="at least 1"):
        store.last(0)


def test_last_of_an_unusable_database_raises_a_history_error(store: HistoryStore) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(b"garbage" * 2000)
    with pytest.raises(history.UnusableHistory, match="corrupt"):
        store.last()
    store.path.unlink()
    assert store.record(_op())
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    with pytest.raises(HistoryError, match="newer"):
        store.last()


def test_last_of_a_file_without_a_schema_is_empty(store: HistoryStore) -> None:
    # A first write that ran out of time can leave an empty file; stats and export read it.
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(b"")
    assert store.last() == []


def test_a_database_from_a_newer_version_is_never_written(store: HistoryStore) -> None:
    assert store.record(_op())
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    assert store.record(_op()) is False
    with pytest.raises(HistoryError, match="newer"):
        store.stats()
    assert store.health().schema_version == 99


def test_migrations_run_forward(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    assert store.record(_op())
    step = ("CREATE INDEX attempts_model ON attempts (requested_model)",)
    monkeypatch.setattr(history, "_MIGRATIONS", (*history._MIGRATIONS, step))
    monkeypatch.setattr(history, "SCHEMA_VERSION", history.SCHEMA_VERSION + 1)
    assert store.record(_op())
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == history.SCHEMA_VERSION
        indexes = {r[1] for r in conn.execute("PRAGMA index_list(attempts)")}
    assert "attempts_model" in indexes
    assert len(_rows(store, "operations")) == 2


def test_health_reports_without_creating_the_database(store: HistoryStore) -> None:
    health = store.health()
    assert health.sqlite_version == sqlite3.sqlite_version
    assert (health.exists, health.schema_version, health.operations) == (False, None, None)
    assert health.journal_mode is None
    assert not store.path.parent.exists()
    assert store.record(_op(), [_attempt(), _attempt(attempt=2)])
    health = store.health()
    assert (health.exists, health.schema_version) == (True, history.SCHEMA_VERSION)
    assert (health.operations, health.attempts, health.lost_writes) == (1, 2, 0)
    assert health.path == str(store.path)
    assert health.tracking_incomplete is False


def test_an_unreadable_sidecar_marks_tracking_incomplete(store: HistoryStore) -> None:
    store.lost_path.parent.mkdir(parents=True)
    store.lost_path.write_text("{half a file", "utf-8")
    assert store.health().tracking_incomplete is True


# -- concurrency (separate processes, as Espanso runs one CLI per trigger) -----------------

_WRITER = """
import json, sys
from pathlib import Path
from promptmend.history import HistoryStore
store = HistoryStore(Path(sys.argv[1]))
worker = int(sys.argv[2])
stored = []
for n in range({count}):
    op = {{"id": f"{{worker:016x}}{{n:016x}}", "origin": "direct", "kind": "improve",
          "outcome": "ok", "latency_ms": 1.0}}
    attempts = [{{"provider": "ollama", "requested_model": "qwen3:8b", "endpoint": "loopback",
                 "latency_ms": 1.0, "cost_state": "not_applicable"}}] * 2
    # The second write is a retry of the first: it must never add a row.
    if any([store.record(op, attempts), store.record(op, attempts)]):
        stored.append(op["id"])
print(json.dumps(stored))
"""


def _run_workers(
    tmp_path: Path, script: str, args_for: Callable[[int], list[str]], workers: int = 4
) -> list[Any]:
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script, *args_for(worker)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for worker in range(workers)
    ]
    outputs = []
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err
        outputs.append(json.loads(out))
    return outputs


def test_concurrent_writers_complete_or_drop_without_duplicates(
    store: HistoryStore, tmp_path: Path
) -> None:
    count = 15
    outputs = _run_workers(
        tmp_path,
        _WRITER.format(count=count),
        lambda worker: [str(store.path), str(worker)],
    )
    stored = {op_id for out in outputs for op_id in out}
    # A write that lost the race waits in the spool (#213) and is stored by a later one.
    store.replay()
    ops = _rows(store, "operations")
    ids = {row["id"] for row in ops}
    assert stored <= ids
    assert ids <= {f"{worker:016x}{n:016x}" for worker in range(4) for n in range(count)}
    assert len(ops) == len(ids)
    assert store.health().spooled == 0
    keys = [(row["operation_id"], row["seq"]) for row in _rows(store, "attempts")]
    assert len(keys) == len(set(keys)) == 2 * len(ids)
    # Each write is one transaction: no operation without its attempts.
    assert {op_id for op_id, _ in keys} == ids
    # Most writes get through; the rest waited (and are stored now) or were counted as lost
    # (#335). An operation that is missing had both of its calls fail (any() gets a list, so
    # both run) and neither waits any more, so each of the two was counted.
    assert len(stored) > count
    health = store.health()
    files = sorted(p.name for p in store.path.parent.iterdir())
    assert health.lost_writes >= 2 * (4 * count - len(ids)), (health, files)


_MARKER = """
import sys
from pathlib import Path
from promptmend.history import HistoryStore
store = HistoryStore(Path(sys.argv[1]))
print(sum(store._mark_lost() for _ in range(25)))
"""


def test_concurrent_losses_are_each_counted(store: HistoryStore, tmp_path: Path) -> None:
    outputs = _run_workers(tmp_path, _MARKER, lambda worker: [str(store.path)])
    assert sum(outputs) == store.health().lost_writes == 4 * 25
    assert set(store.path.parent.iterdir()) == set(store._drop_files())


# Four processes meet at every round and then store the same waiting files at once: a valid
# record is stored once and an invalid file is counted once, also where unlink() succeeds in more
# than one of them (macOS).
_REPLAYER = """
import json, sys, time
from pathlib import Path
from promptmend.history import HistoryStore
store, worker, meeting = HistoryStore(Path(sys.argv[1])), sys.argv[2], Path(sys.argv[3])
waiting = json.loads((meeting / "waiting.json").read_text("utf-8"))

def meet(name):
    (meeting / f"{name}.{worker}").touch()
    until = time.monotonic() + 60
    while len(list(meeting.glob(f"{name}.*"))) < 4:
        assert time.monotonic() < until, name
        time.sleep(0.001)

for n, files in enumerate(waiting):
    meet(f"before{n}")
    if worker == "0":
        for name, records in files.items():
            text = json.dumps({"version": 1, "records": records})
            store.path.with_name(name).write_text(text, "utf-8")
    meet(f"ready{n}")
    store.replay()
print("null")
"""


def test_replays_at_once_store_and_count_each_file_once(
    store: HistoryStore, tmp_path: Path
) -> None:
    ids = _ids(400)
    names = [f"{history_spool.SPOOL_NAME}.{op_id}.json" for op_id in ids]
    # Three files of four hold no valid record.
    records = [[_entry(op_id)] if n % 4 == 0 else ["bad"] for n, op_id in enumerate(ids)]
    files = list(zip(names, records, strict=True))
    waiting = [dict(files[n : n + 20]) for n in range(0, 400, 20)]
    meeting = tmp_path / "meeting"
    meeting.mkdir()
    (meeting / "waiting.json").write_text(json.dumps(waiting), "utf-8")
    store.path.parent.mkdir(parents=True)
    _run_workers(tmp_path, _REPLAYER, lambda worker: [str(store.path), str(worker), str(meeting)])
    store.replay()  # what stayed because another process had it open (Windows)
    assert _stored(store) == ids[::4]
    assert store._spool_files() == []
    assert _lost(store) == 300


# -- services ------------------------------------------------------------------------------


def _seed(store: HistoryStore) -> None:
    day1 = datetime(2026, 10, 1, 9, tzinfo=UTC)
    day2 = datetime(2026, 10, 2, 9, tzinfo=UTC)
    assert store.record(
        _op(occurred_at_utc=day1, latency_ms=100.0),
        [
            _attempt(status=503, error_kind="non_2xx", charged_amount=None, charged_unit=None),
            _attempt(attempt=2, charged_amount=Decimal("0.001")),
        ],
    )
    assert store.record(
        _op(occurred_at_utc=day2, latency_ms=300.0),
        [_attempt(charged_amount=Decimal("0.002"), cache_read=None)],
    )
    assert store.record(
        _op(occurred_at_utc=day2, trigger_id="-ic-", latency_ms=200.0),
        [
            _attempt(
                provider="anthropic",
                requested_model="claude-sonnet-5",
                charged_amount=None,
                charged_unit=None,
                cost_state="unknown",
                cache_read=None,
            )
        ],
    )
    assert store.record(_op(occurred_at_utc=day2, trigger_id="-p-", kind="persona"))


def test_stats_by_trigger_keep_costs_apart(store: HistoryStore) -> None:
    _seed(store)
    rows = {row.key: row for row in store.stats("trigger")}
    i = rows["-i-"]
    assert (i.operations, i.attempts) == (2, 3)
    assert i.reported == {"credits": Decimal("0.003")}
    assert i.estimated == {}
    assert i.unknown_cost_attempts == 1  # the 503 reported no cost: unknown, never 0
    assert (i.latency_p50_ms, i.latency_p95_ms) == (100.0, 300.0)
    assert i.tokens["output"] == 900
    assert i.tokens["cache_read"] == 200
    assert i.tokens["cache_write"] is None  # never reported: unknown, not 0
    assert i.last_used_utc.startswith("2026-10-02T09:00:00")
    ic = rows["-ic-"]
    assert (ic.reported, ic.unknown_cost_attempts) == ({}, 1)
    assert ic.tokens["cache_read"] is None
    p = rows["-p-"]
    assert (p.operations, p.attempts, p.tokens["output"]) == (1, 0, None)


def test_stats_by_provider_model_and_day(store: HistoryStore) -> None:
    _seed(store)
    providers = {row.key: row for row in store.stats("provider")}
    assert set(providers) == {"openrouter", "anthropic"}  # persona made no request
    assert (providers["openrouter"].operations, providers["openrouter"].attempts) == (2, 3)
    assert providers["openrouter"].latency_p50_ms == 800.0
    models = {row.key for row in store.stats("model")}
    assert models == {"google/gemini-3.5-flash-lite", "claude-sonnet-5"}
    days = store.stats("day")
    assert [row.key for row in days] == ["2026-10-02", "2026-10-01"]
    assert days[0].operations == 3
    with pytest.raises(ValueError, match="group_by"):
        store.stats("profile")


def test_stats_and_export_of_no_history_are_empty(store: HistoryStore) -> None:
    assert store.stats() == []
    out = io.StringIO()
    assert store.export(out, "json") == 0
    assert json.loads(out.getvalue())["operations"] == []
    assert store.prune() == 0
    assert not store.path.exists()


def test_export_csv_is_one_row_per_attempt(store: HistoryStore) -> None:
    _seed(store)
    out = io.StringIO()
    assert store.export(out, "csv") == 4
    rows = list(csv.DictReader(io.StringIO(out.getvalue())))
    assert len(rows) == 5  # 2 + 1 + 1 attempts, and the persona with none
    assert rows[0]["operation_trigger_id"] == "-i-"
    assert rows[1]["charged_amount"] == "0.001"
    assert rows[1]["charged_unit"] == "credits"
    persona = [row for row in rows if row["operation_kind"] == "persona"]
    assert [row["provider"] for row in persona] == [""]
    assert set(rows[0]) == {
        *(f"operation_{c}" for c in ALLOWED["operations"]),
        *ALLOWED["attempts"][1:],
    }
    with pytest.raises(ValueError, match="csv or json"):
        store.export(io.StringIO(), "xml")  # type: ignore[arg-type]


def test_prune_deletes_old_operations_and_their_attempts(store: HistoryStore) -> None:
    now = datetime.now(UTC)
    old = _op(occurred_at_utc=now - timedelta(days=400))
    assert store.record(old, [_attempt()])
    assert store.record(_op(occurred_at_utc=now - timedelta(days=10)), [_attempt()])
    assert store.prune() == 1  # retention_days defaults to 365
    assert [r["operation_id"] for r in _rows(store, "attempts")] != [old["id"]]
    assert len(_rows(store, "attempts")) == 1
    assert store.prune(older_than=timedelta(days=5)) == 1
    assert store.health().operations == 0
    with pytest.raises(ValueError, match="negative"):
        store.prune(older_than=timedelta(days=-1))


# A waiting record older than the limit goes too, instead of coming back at the next replay;
# also when no database exists yet.
def test_prune_deletes_old_waiting_records(store: HistoryStore) -> None:
    _wait(store, _entry(_ids(1)[0]))
    assert store.prune(older_than=timedelta(0)) == 1
    assert store.replay() == 0
    assert store.health().operations == 0


# record(prune=True), the trigger recorder's write, also deletes a batch of old operations,
# oldest first; a plain record() never prunes.
def test_record_can_prune_a_batch(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history, "_PRUNE_BATCH", 2)
    now = datetime.now(UTC)
    old = [_op(occurred_at_utc=now - timedelta(days=400 + n)) for n in range(3)]
    for op in old:
        assert store.record(op, [_attempt()])
    assert store.health().operations == 3
    assert store.record(_op(), [_attempt()], prune=True)
    left = {r["id"] for r in _rows(store, "operations")}
    assert old[0]["id"] in left  # the newest of the old ones waits for the next write
    assert len(left) == 2
    assert len(_rows(store, "attempts")) == 2


# A prune that fails is rolled back on its own: the record it rode along with is kept.
def test_failed_prune_keeps_the_record(store: HistoryStore) -> None:
    old = _op(occurred_at_utc=datetime.now(UTC) - timedelta(days=400))
    assert store.record(old)
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        conn.execute(
            "CREATE TRIGGER no_delete BEFORE DELETE ON operations "
            "BEGIN SELECT RAISE(ABORT, 'no'); END"
        )
        conn.commit()
    new = _op()
    assert store.record(new, [_attempt()], prune=True)
    assert {r["id"] for r in _rows(store, "operations")} == {old["id"], new["id"]}
    assert store.health().lost_writes == 0


# A prune the time budget interrupts is rolled back (SQLite rolls back its whole transaction
# on an interrupt), and the record, already committed, stays. No clock: the prune is handed a
# deadline already past and checks it at every VM step.
def test_interrupted_prune_keeps_the_record(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = [_op(occurred_at_utc=datetime.now(UTC) - timedelta(days=400)) for _ in range(5)]
    for op in old:
        assert store.record(op, [_attempt()])
    real_prune = history._prune_batch
    calls: list[str] = []

    def past_deadline(conn: sqlite3.Connection, cutoff: str, deadline: float) -> None:
        calls.append(cutoff)
        real_prune(conn, cutoff, float("-inf"))

    monkeypatch.setattr(history, "_prune_batch", past_deadline)
    monkeypatch.setattr(history, "_PROGRESS_STEPS", 1)
    new = _op()
    assert store.record(new, [_attempt()], prune=True)
    assert calls
    ids = {r["id"] for r in _rows(store, "operations")}
    assert ids == {new["id"], *(op["id"] for op in old)}
    assert len(_rows(store, "attempts")) == 6
    assert store.health().lost_writes == 0
    # The connection was left usable: the next write and prune go through.
    monkeypatch.setattr(history, "_prune_batch", real_prune)
    assert store.record(_op(), prune=True)
    assert store.health().operations == 2


# The write that creates the database gets _CREATE_EXTRA on top of the budget; later ones not.
def test_creating_write_gets_extra_time(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    deadlines: list[float] = []
    real_write = HistoryStore._write

    def spy(
        self: HistoryStore,
        records: Any,
        deadline: float,
        prune_before: str | None = None,
        **kwargs: Any,
    ) -> None:
        deadlines.append(deadline)
        return real_write(self, records, deadline, prune_before, **kwargs)

    monkeypatch.setattr(HistoryStore, "_write", spy)
    _use_real_budget(monkeypatch)
    # A clock that stands still, so the deadlines are exact rather than timed.
    clock = SimpleNamespace(monotonic=lambda: 100.0, time=time.time, sleep=time.sleep)
    monkeypatch.setattr(history, "time", clock)
    assert store.record(_op())
    assert store.record(_op())
    assert deadlines == [
        100.0 + history._WRITE_BUDGET + history._CREATE_EXTRA,
        100.0 + history._WRITE_BUDGET,
    ]


def _leftover_temp_files(store: HistoryStore, age: float) -> list[Path]:
    """The temp files a write killed between its write and its os.replace leaves (#413)."""
    temps = [
        store.lost_path.with_name(f"{history_spool.LOST_NAME}.4242.tmp"),
        store.spool_path.with_name(f"{history_spool.SPOOL_NAME}.4243.tmp"),
    ]
    when = time.time() - age
    for temp in temps:
        temp.write_text("{}", "utf-8")
        os.utime(temp, (when, when))
    return temps


def test_reset_deletes_every_record_and_the_marker(store: HistoryStore) -> None:
    _seed(store)
    store._mark_lost()
    _leftover_temp_files(store, -5)  # even one a little ahead of the clock
    store.reset()
    health = store.health()
    assert (health.operations, health.attempts, health.lost_writes) == (0, 0, 0)
    store.reset()  # nothing left to reset
    assert list(store.path.parent.glob("history.*.tmp")) == []
    # Every connection is closed: the files can be deleted (Windows refuses an open one).
    for path in store.path.parent.iterdir():
        path.unlink()


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("operations", "occurred_at_utc", b"2026-10-02T09:00:00.000000Z"),
        ("operations", "trigger_id", b"-i-"),
        ("operations", "latency_ms", "soon"),
        ("attempts", "provider", b"openrouter"),
        ("attempts", "requested_model", b"m"),
        ("attempts", "latency_ms", "soon"),
        ("attempts", "output", 1.5),
        ("attempts", "charged_amount", "lots"),
        ("attempts", "charged_amount", "NaN"),
        ("attempts", "charged_amount", b"0.001"),
        # With the schema's checks switched off (below), as another tool can.
        ("attempts", "charged_unit", None),
        ("attempts", "charged_unit", "EUR"),
        ("attempts", "estimated_amount", "0.1"),  # its unit is NULL
        ("operations", "latency_ms", float("inf")),
        ("operations", "latency_ms", -1.0),
        ("operations", "latency_ms", history.LATENCY_MAX_MS + 1),
        ("attempts", "latency_ms", float("-inf")),
    ],
)
@pytest.mark.parametrize("group_by", history.GROUP_BY)
def test_stats_leave_out_an_unreadable_operation_whole(
    store: HistoryStore, group_by: str, table: str, column: str, value: object
) -> None:
    # #455: a value of a type history.py never writes (a row another tool edited) raised a
    # TypeError (or a decimal error) out of stats(); the operation is now left out, with its
    # attempts, and counted. So is a latency `history last` shows as a stand-in (outside
    # 0..LATENCY_MAX_MS: inf would print as `Infinity`, not JSON) and a cost with no unit.
    # (A NaN latency cannot be stored: SQLite keeps NULL instead.)
    _seed(store)
    clean = store.stats(group_by)
    sql = f"UPDATE {table} SET {column} = ? WHERE rowid = (SELECT MAX(rowid) FROM {table})"  # noqa: S608
    with contextlib.closing(sqlite3.connect(store.path)) as conn, conn:
        conn.execute("PRAGMA ignore_check_constraints = ON")
        if table == "attempts":
            # The first operation's second attempt (charged): its first goes with it.
            sql = sql.replace("(SELECT MAX(rowid) FROM attempts)", "2")
        conn.execute(sql, (value,))
    found = store.stored_stats(group_by)
    assert found.unreadable_operations == 1
    assert store.stats(group_by) == found.rows
    if group_by in ("trigger", "day"):
        assert sum(r.operations for r in found.rows) == sum(r.operations for r in clean) - 1
    left_out = 2 if table == "attempts" else 0  # the edited operation is the persona run
    assert sum(r.attempts for r in found.rows) == sum(r.attempts for r in clean) - left_out
    assert all(isinstance(row.last_used_utc, str) for row in found.rows)
    assert all(row.key is None or isinstance(row.key, str) for row in found.rows)
    assert store.stored_stats(group_by).unreadable_operations == 1
    assert HistoryStore(store.path.with_name("none.db")).stored_stats() == history.Stats([], 0)


def test_reset_leaves_none_of_the_history_files_behind(store: HistoryStore) -> None:
    # The files of 0.27.0 and earlier too: its lock and a lock it moved aside, left by killed
    # processes (#455).
    _seed(store)
    _wait(store, _entry("a" * 32))
    _wait(store, _entry("b" * 32), name=history_spool.SPOOL_NAME)
    assert store._mark_lost()
    store.lost_path.write_text('{"lost_writes": 1}', "utf-8")
    lock = store.lost_path.with_name(f"{history_spool.LOST_NAME}.lock")
    for suffix in ("", f".{'0' * 32}.stale"):
        lock.with_name(f"{lock.name}{suffix}").touch()
    fresh_claim_like = store.path.with_name("notes.break")  # not ours
    fresh_claim_like.touch()
    other_stale = lock.with_name(f"{lock.name}.not-hex.stale")  # not of our shape
    other_stale.touch()
    store.reset()
    names = sorted(p.name for p in store.path.parent.iterdir())
    assert names == sorted([store.path.name, "notes.break", other_stale.name])


# -- estimated costs (recorded by 0.27.0 and earlier) --------------------------------------


def test_an_estimate_of_an_earlier_release_is_kept(store: HistoryStore) -> None:
    estimate = {
        "cost_state": "estimated",
        "estimated_amount": "0.0111",
        "estimated_unit": "USD",
        "price_table_version": "2026-10-01",
    }
    unknown = _attempt(charged_amount=None, charged_unit=None, cost_state="unknown")
    assert store.record(_op(), [unknown, _attempt(charged_amount="0.001")])
    with contextlib.closing(sqlite3.connect(store.path)) as conn, conn:
        conn.execute(
            "UPDATE attempts SET cost_state = :cost_state, estimated_amount = :estimated_amount, "
            "estimated_unit = :estimated_unit, price_table_version = :price_table_version "
            "WHERE seq = 1",
            estimate,
        )
    (row,) = store.stats()
    assert row.estimated == {"USD": Decimal("0.0111")}
    assert row.reported == {"credits": Decimal("0.001")}
    assert row.unknown_cost_attempts == 0
    out = io.StringIO()
    store.export(out)
    exported = json.loads(out.getvalue())["attempts"][0]
    assert {name: exported[name] for name in estimate} == estimate


def test_a_service_migrates_an_empty_database(store: HistoryStore) -> None:
    store.path.parent.mkdir(parents=True)
    with contextlib.closing(sqlite3.connect(store.path)) as conn:
        conn.execute("PRAGMA user_version = 0")
    assert store.stats() == []
    assert store.health().schema_version == history.SCHEMA_VERSION


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("file is not a database", "corrupt"),
        ("database disk image is malformed", "corrupt"),
        ("database is locked", "locked"),
        ("attempt to write a readonly database", "read-only"),
        ("disk I/O error", "unreadable"),
    ],
)
def test_database_errors_become_fixed_words(message: str, kind: str) -> None:
    assert history._error_kind(sqlite3.DatabaseError(message)) == kind


def test_reset_never_deletes_a_database_that_is_only_locked(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "_SERVICE_TIMEOUT", 0.05)
    assert store.record(_op())
    with contextlib.closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(HistoryError, match="locked") as caught:
            store.reset()
        assert not isinstance(caught.value, history.UnusableHistory)
        other.execute("ROLLBACK")
    assert store.path.exists()
    assert store.health().operations == 1


@pytest.mark.parametrize("text", ["[]", "5", '"x"', '{"lost_writes": true}', "\xff"])
def test_a_malformed_count_of_an_earlier_release_stays_reported_until_reset(
    store: HistoryStore, text: str
) -> None:
    store.lost_path.parent.mkdir(parents=True)
    store.lost_path.write_text(text, "latin-1")
    assert store._mark_lost() is True
    health = store.health()
    assert (health.lost_writes, health.tracking_incomplete) == (1, True)
    store.reset()
    assert (_lost(store), store.health().tracking_incomplete) == (0, False)


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX directory modes, which root ignores",
)
def test_health_shows_a_store_that_cannot_be_written(store: HistoryStore) -> None:
    assert store.record(_op())
    assert store.health().writable is True
    store.path.chmod(stat.S_IREAD)
    store.path.parent.chmod(stat.S_IREAD | stat.S_IEXEC)
    try:
        assert store.record(_op()) is False  # and the sidecar cannot be written either
        health = store.health()
    finally:
        store.path.parent.chmod(stat.S_IRWXU)
        store.path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert not store.lost_path.exists()
    assert (health.writable, health.tracking_incomplete, health.lost_writes) == (False, True, 0)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores modes")
def test_health_shows_a_read_only_database(store: HistoryStore) -> None:
    assert store.record(_op())
    store.path.chmod(stat.S_IREAD)
    try:
        health = store.health()
    finally:
        store.path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert (health.writable, health.tracking_incomplete) == (False, True)


def test_retention_is_capped_and_prune_never_overflows(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMPT_HISTORY_RETENTION_DAYS", "36501")
    with pytest.raises(ValueError, match="PROMPT_HISTORY_RETENTION_DAYS must be a whole number"):
        Settings.load()
    monkeypatch.setenv("PROMPT_HISTORY_RETENTION_DAYS", "36500")
    assert Settings.load().history_retention_days == 36500
    assert store.record(_op())
    assert store.prune(older_than=timedelta(days=10**8)) == 0
    store.retention_days = 10**8
    assert store.prune() == 0


def test_replay_removes_only_old_temp_files(store: HistoryStore) -> None:
    store.path.parent.mkdir(parents=True)
    old = _leftover_temp_files(store, history_spool._STALE_TEMP + 5)
    fresh = store.lost_path.with_name(f"{history_spool.LOST_NAME}.4244.tmp")
    fresh.write_text("{}", "utf-8")  # a live write's, about to be replaced
    other = store.path.with_name("notes.tmp")
    other.write_text("", "utf-8")  # not ours
    assert store.replay() == 0
    assert [path.exists() for path in old] == [False, False]
    assert fresh.exists()
    assert other.exists()


def test_record_never_sweeps_temp_files(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Counted, not raised: record()'s helpers swallow every Exception, an AssertionError too.
    swept: list[float | None] = []

    def sweep(self: HistoryStore, older_than: float | None = None) -> None:
        swept.append(older_than)

    monkeypatch.setattr(HistoryStore, "_sweep_temp", sweep)
    assert store.record(_op())
    assert swept == []


def test_a_write_that_cannot_wait_either_gives_up_and_is_counted(
    store: HistoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert store.record(_op())
    for op_id in _ids(history_spool._SPOOL_LIMIT):
        _wait(store, _entry(op_id))
    with contextlib.closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        _use_real_budget(monkeypatch)
        started = time.monotonic()
        assert store.record(_op()) is False
        # Generous bound; the test of slow files holds _BUDGET itself.
        assert time.monotonic() - started < 5
        other.execute("ROLLBACK")
    health = store.health()
    assert (health.operations, health.spooled, health.lost_writes) == (
        1,
        history_spool._SPOOL_LIMIT,
        1,
    )
    assert health.tracking_incomplete
    assert health.last_lost_utc is not None
