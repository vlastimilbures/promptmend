"""The usage history's side files next to the database: one file per waiting record, and one
empty file per loss.

A record whose write missed its budget waits in a file of its own
(`history.spool.<operation id>.json`), written under a temporary name and then renamed, so a
reader finds it whole or not at all. Any number of processes may store it: the insert is keyed
by the operation id, and the file goes only after the commit. A record that is truly dropped is
an empty `history.lost.<id>.<n>.drop` file. No process ever rewrites another's file, so none
needs a lock.

SpoolFiles holds these as methods of history.HistoryStore, its only subclass, which provides
``_from_spool()`` (validates a waiting record as record() validates a new one). This module
never imports history or sqlite3.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

# 0.27.0 and earlier counted losses in this file (JSON: count and last time) and kept up to 100
# waiting records in the one named SPOOL_NAME, in the same format; both are still read.
LOST_NAME = "history.lost"
SPOOL_NAME = "history.spool"
_SPOOL_VERSION = 1
# Most records that wait; one past it is dropped and counted as lost.
_SPOOL_LIMIT = 200
# Most drop files; a loss past it renews the time of one instead of adding another, so a
# database that stays broken does not fill the folder every trigger lists.
_DROP_LIMIT = 1000
# Largest waiting file read; a larger one counts as corrupt.
_SPOOL_BYTES = 512 * 1024
# How long one trigger's write reads waiting files (one is always read, so a slow disk still
# makes progress); a management command takes all.
_TRIGGER_READ = 0.05
# A temp file lives for milliseconds; an older one was left by a killed write.
_STALE_TEMP = 60.0

_SPOOL_FILE = re.compile(re.escape(SPOOL_NAME) + r"(?:\.[0-9a-f]{32}\.json)?")
_DROP_NAME = re.compile(re.escape(LOST_NAME) + r"\.[0-9a-f]{32}\.([1-9][0-9]{0,9})\.drop")
# The lock files of 0.27.0 and earlier.
_OLD_LOCK = re.compile(re.escape(LOST_NAME) + r"\.lock(?:\.[0-9a-f]{32}\.stale)?")

# One record as database rows: the operation row and its attempt rows.
Record = tuple[tuple[object, ...], list[tuple[object, ...]]]


class Waiting(NamedTuple):
    """One waiting file: its valid records, and how many entries are not valid."""

    path: Path
    records: list[Record]
    invalid: int


def _drop_count(name: str) -> int | None:
    """The count in a drop file's name (``history.lost.<32 hex>.<n>.drop``, n > 0), None
    when the name is not of that shape."""
    match = _DROP_NAME.fullmatch(name)
    return int(match[1]) if match else None


class SpoolFiles:
    """The waiting files and the drop files of a history.HistoryStore."""

    path: Path
    _from_spool: Callable[[object, tuple[re.Pattern[str], ...]], Record]

    def _side_files(self) -> list[Path]:
        """Everything in the data folder, [] with no folder; OSError when it cannot be listed
        (Path.glob would hide that error, and every drop file with it)."""
        folder = self.path.parent
        try:
            return [folder / name for name in os.listdir(folder)]
        except FileNotFoundError:
            return []

    def _spool_files(self) -> list[Path]:
        return [p for p in self._side_files() if _SPOOL_FILE.fullmatch(p.name)]

    def _drop_files(self) -> list[Path]:
        return [
            p
            for p in self._side_files()
            if p.name.startswith(f"{LOST_NAME}.") and p.suffix == ".drop"
        ]

    def _mark_lost(self, dropped: int = 1, loss_id: str = "") -> bool:
        """Count ``dropped`` writes in one new empty, owner-only file named by ``loss_id`` (one
        already counted is not counted again) or a random id; past _DROP_LIMIT files only the
        time of the last loss is kept. False when neither was done. Never raises."""
        with contextlib.suppress(OSError):  # a folder that cannot be listed may take a file
            drops = self._drop_files()
            if len(drops) >= _DROP_LIMIT:
                os.utime(drops[0])
                return True
        name = f"{LOST_NAME}.{loss_id or uuid.uuid4().hex}.{dropped}.drop"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            os.close(os.open(self.path.with_name(name), flags, 0o600))
        except Exception:
            return False
        return True

    def _sweep_temp(self, older_than: float) -> None:
        """Remove the temp files older than ``older_than`` seconds that killed writes left: a
        management command's step, never record()'s. Never raises."""
        with contextlib.suppress(OSError):
            for temp in self._side_files():
                if not (temp.name.startswith((LOST_NAME, SPOOL_NAME)) and temp.suffix == ".tmp"):
                    continue
                with contextlib.suppress(OSError):
                    if time.time() - temp.stat().st_mtime >= older_than:
                        temp.unlink()

    def _save_spool(self, op_id: str, entry: object) -> None:
        """Keep one record in a file of its own; ValueError when _SPOOL_LIMIT already wait."""
        if len(self._spool_files()) >= _SPOOL_LIMIT:
            raise ValueError("history spool is full")
        # Not config_files.write_atomic(): its fsync does not fit record()'s budget.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(f"{SPOOL_NAME}.{op_id}.tmp")
        text = json.dumps({"version": _SPOOL_VERSION, "records": [entry]})
        try:
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, temp.with_suffix(".json"))
        except BaseException:
            with contextlib.suppress(OSError):
                temp.unlink()
            raise

    def _load_spool(self, path: Path) -> list[object]:
        """A waiting file's entries as written; OSError when it cannot be read, ValueError when
        it is not valid (too large, not JSON, unknown version)."""
        with path.open("rb") as handle:
            data = handle.read(_SPOOL_BYTES + 1)
        if len(data) > _SPOOL_BYTES:
            raise ValueError("history spool is too large")
        spool = json.loads(data)
        if not isinstance(spool, dict) or spool.get("version") != _SPOOL_VERSION:
            raise ValueError("not a history spool")
        records = spool.get("records")
        if not isinstance(records, list):
            raise ValueError("not a history spool")
        return records

    def _replayable(
        self, extra: tuple[re.Pattern[str], ...], *, trigger: bool = False
    ) -> list[Waiting]:
        """The waiting files, all or a ``trigger``'s share. One that cannot be read now, or that
        another process just stored, is left out. Never raises."""
        found: list[Waiting] = []
        until = time.monotonic() + _TRIGGER_READ
        with contextlib.suppress(OSError):
            for n, path in enumerate(self._spool_files()):
                if trigger and n and time.monotonic() > until:
                    break
                try:
                    if path.name == SPOOL_NAME:
                        # A 0.27.0 process still running may add to this name after it is read:
                        # out of its reach, the file is a waiting file like the others.
                        path = path.replace(path.with_name(f"{SPOOL_NAME}.{uuid.uuid4().hex}.json"))
                    entries = self._load_spool(path)
                except OSError:
                    continue
                except Exception:
                    found.append(Waiting(path, [], 1))
                    continue
                records = []
                for entry in entries:
                    with contextlib.suppress(Exception):
                        records.append(self._from_spool(entry, extra))
                found.append(Waiting(path, records, len(entries) - len(records)))
        return found

    def _settle_spool(self, stored: list[Waiting], deadline: float) -> None:
        """After the commit: count the entries that were not valid and remove the files, until
        ``deadline``. The count's file is named by the waiting file's id, so it is counted once
        however many processes get here (on macOS, unlink() can succeed in several of them at
        once). A file that stays (no time left, or held open elsewhere on Windows) is stored
        again later, which changes nothing. Never raises."""
        for waiting in stored:
            if time.monotonic() > deadline:
                return
            if waiting.invalid:
                self._mark_lost(waiting.invalid, waiting.path.name.split(".")[2])
            with contextlib.suppress(OSError):
                waiting.path.unlink()
