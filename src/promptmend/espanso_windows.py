"""Espanso on Windows, without reading its output.

`espansod.exe` is a GUI-subsystem program that attaches to its parent's console and writes
there, not to a pipe: `espanso path config` and `espanso status` return nothing to us, while
their answer lands in the user's terminal. A daemon it starts inherits our pipes (so a
worker never sees EOF and blocks the interface's exit) and our console (so Ctrl+C or closing
the terminal kills Espanso). So on Windows nothing here reads Espanso's output:

- the executable is found where Espanso puts it, not only on PATH, which a long-lived
  Windows Terminal keeps stale: the running daemon, PATH, the per-user install
  folder, the uninstall registry entry;
- the config folder is worked out as Espanso does (config_dir());
- "running" means Espanso's named pipe exists (listing the pipes connects to none);
- start and restart go through `cmd.exe` in a console of its own with no window, every stdio
  handle the null device: Espanso attaches to that hidden console, never ours. It gets the
  promptmend settings Windows has saved, not our shell's (_launch_environ()).

deploy.run_command() hands every `espanso ...` call here on Windows and keeps the answer's
shape (stdout, or a CommandFailure), so its callers do not change. Inside one_look() (an
interface reload, doctor's espanso check) `path config` and `status` share one process enumeration
and one registry walk, and the registry is walked only when no earlier candidate is a file.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import config
from .deploy import CommandFailure, which
from .paths import ENV_FILE_VAR

DAEMON = "espansod.exe"
PIPE_NAME = "espansodaemonv2"
PIPE_DIR = "\\\\.\\pipe\\"
PORTABLE_DIR = ".espanso"
CONFIG_DIR_VAR = "ESPANSO_CONFIG_DIR"
# Holds the executable's path for launch()'s cmd.exe.
_LAUNCH_VAR = "PROMPTMEND_ESPANSOD"
_UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
_MACHINE_ENVIRON = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
# subprocess's names exist only on Windows; the values are the Win32 ones.
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
# How long a start or restart may take before we look at the pipe, and then how long the
# daemon gets to open it.
START_TIMEOUT = 20.0
READY_TIMEOUT = 5.0
POLL_INTERVAL = 0.25


class Unreadable(Exception):
    """A probe that could not answer (no pipe listing, no process list)."""


def _registry_locations() -> list[Path]:  # pragma: no cover - Windows registry only
    """Espanso's InstallLocation from the per-user, then the machine uninstall entries."""
    try:
        import winreg
    except ImportError:
        return []
    found: list[Path] = []
    reg: Any = winreg
    for hive in (reg.HKEY_CURRENT_USER, reg.HKEY_LOCAL_MACHINE):
        with contextlib.suppress(OSError), reg.OpenKey(hive, _UNINSTALL) as root:
            for index in range(reg.QueryInfoKey(root)[0]):
                with (
                    contextlib.suppress(OSError),
                    reg.OpenKey(root, reg.EnumKey(root, index)) as sub,
                ):
                    name = str(reg.QueryValueEx(sub, "DisplayName")[0])
                    if name.lower().startswith("espanso"):
                        location = str(reg.QueryValueEx(sub, "InstallLocation")[0])
                        if location:
                            found.append(Path(location))
    return found


def _saved_environ() -> dict[str, str]:  # pragma: no cover - Windows registry only
    """The environment variables Windows has saved for the machine and the user (whose value
    wins), names in upper case: what a program started from the Start menu gets."""
    import winreg

    reg: Any = winreg
    saved: dict[str, str] = {}
    for hive, key in (
        (reg.HKEY_LOCAL_MACHINE, _MACHINE_ENVIRON),
        (reg.HKEY_CURRENT_USER, "Environment"),
    ):
        with reg.OpenKey(hive, key) as root:
            for index in range(reg.QueryInfoKey(root)[1]):
                name, value, kind = reg.EnumValue(root, index)
                if kind == reg.REG_EXPAND_SZ:
                    value = reg.ExpandEnvironmentStrings(value)
                if kind in (reg.REG_SZ, reg.REG_EXPAND_SZ):
                    saved[name.upper()] = value
    return saved


def _set_dll_folder(folder: str | None) -> None:  # pragma: no cover - Win32 only
    import ctypes

    kernel32 = getattr(ctypes, "WinDLL")("kernel32")  # noqa: B009 - absent off Windows
    kernel32.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
    kernel32.SetDllDirectoryW(folder)


def _process_images() -> list[str]:  # pragma: no cover - Win32 only
    """The full executable path of every process we may query."""
    import ctypes
    from ctypes import wintypes

    win_dll = getattr(ctypes, "WinDLL")  # noqa: B009 - absent from ctypes off Windows
    psapi, kernel32 = win_dll("psapi"), win_dll("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    size = 4096
    pids = (wintypes.DWORD * size)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
        raise Unreadable("EnumProcesses failed")
    images: list[str] = []
    for pid in pids[: needed.value // ctypes.sizeof(wintypes.DWORD)]:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(buffer))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
                images.append(buffer.value)
        finally:
            kernel32.CloseHandle(handle)
    return images


def _pipes() -> list[str]:
    try:
        return os.listdir(PIPE_DIR)
    except OSError as exc:
        raise Unreadable(str(exc)) from exc


def _cmd_exe(environ: Mapping[str, str]) -> str:
    """cmd.exe from the system folder, never one found through PATH or the cwd."""
    return str(Path(environ.get("SystemRoot") or "C:\\Windows") / "System32" / "cmd.exe")


@dataclass(frozen=True)
class System:
    """What the probes read and start; tests pass fakes."""

    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    which: Callable[[str], str | None] = which
    registry: Callable[[], list[Path]] = _registry_locations
    saved_environ: Callable[[], Mapping[str, str]] = _saved_environ
    set_dll_folder: Callable[[str | None], None] = _set_dll_folder
    images: Callable[[], list[str]] = _process_images
    pipes: Callable[[], list[str]] = _pipes
    popen: Callable[..., Any] = subprocess.Popen
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic

    def once(self) -> System:
        """This system, enumerating the processes and walking the registry at most once each
        (a failure is remembered too): for read-only queries only, since a start polls for the
        daemon and must see it appear."""
        return replace(self, images=_remembered(self.images), registry=_remembered(self.registry))


def _remembered[T](probe: Callable[[], T]) -> Callable[[], T]:
    answer: list[T] = []
    failed: list[Exception] = []

    def ask() -> T:
        if not answer and not failed:
            try:
                answer.append(probe())
            except Exception as exc:
                failed.append(exc)
        if failed:
            raise failed[0]
        return answer[0]

    return ask


# The read-only queries one_look() answers from one look at the system.
QUERIES = (("path", "config"), ("status",))
_shared: contextvars.ContextVar[System | None] = contextvars.ContextVar(
    "promptmend_espanso_look", default=None
)


@contextlib.contextmanager
def one_look() -> Iterator[None]:
    """While it is open, in this thread, run()'s QUERIES share one System.once(); a nested one
    keeps the outer look."""
    if _shared.get() is not None:
        yield
        return
    token = _shared.set(System().once())
    try:
        yield
    finally:
        _shared.reset(token)


def _running_daemons(system: System) -> list[Path]:
    try:
        images = system.images()
    except Exception:
        return []
    return [Path(image) for image in images if Path(image).name.lower() == DAEMON]


def _candidates(system: System) -> Iterator[Path]:
    """Where espansod.exe may be, best first: the running one (the right install when a
    portable and an installed Espanso coexist), then PATH (`espanso.cmd` sits next to
    `espansod.exe`), the per-user install folder, the uninstall registry entry."""
    yield from _running_daemons(system)
    for name in ("espansod", "espanso"):
        hit = system.which(name)
        if hit:
            yield Path(hit).with_name(DAEMON)
    local = system.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "Programs" / "Espanso" / DAEMON
    # Last and only when asked for: walking the uninstall keys is the slowest probe.
    try:
        locations = system.registry()
    except Exception:
        return
    yield from (location / DAEMON for location in locations)


def find_daemon(system: System) -> Path | None:
    """The first candidate that is a file; the later ones (the registry) are not looked up."""
    return next((path for path in _candidates(system) if path.is_file()), None)


def config_dir(daemon: Path, system: System) -> Path | None:
    """The first folder in Espanso's own order: ESPANSO_CONFIG_DIR, a portable `.espanso` next
    to the executable, `.espanso` and `.config\\espanso` in the user's home, else
    `%APPDATA%\\espanso` (its default, even before it exists). None when ESPANSO_CONFIG_DIR
    is not a folder: Espanso does not start then. Only our own ESPANSO_CONFIG_DIR is seen; a
    running Espanso may have been started with another one."""
    forced = system.environ.get(CONFIG_DIR_VAR)
    if forced is not None:
        folder = Path(forced.strip())
        return folder.absolute() if forced.strip() and folder.is_dir() else None
    home = Path(system.environ.get("USERPROFILE") or Path.home())
    for folder in (daemon.parent / PORTABLE_DIR, home / ".espanso", home / ".config" / "espanso"):
        if folder.is_dir():
            return folder
    appdata = system.environ.get("APPDATA")
    return Path(appdata or Path.home() / "AppData" / "Roaming") / "espanso"


def is_running(system: System) -> bool | None:
    """True while Espanso's daemon pipe exists; None when neither the pipes nor the process
    list can be read."""
    try:
        return PIPE_NAME in system.pipes()
    except Unreadable:
        pass
    try:
        images = system.images()
    except Exception:
        return None
    return any(Path(image).name.lower() == DAEMON for image in images)


def _launch_environ(system: System) -> dict[str, str]:
    """Our environment for an Espanso that outlives us and hands it to every trigger: without
    PyInstaller's own variables, and with promptmend's settings as Windows has them saved
    (as a start from the Start menu would), so one set only in this shell does not reach
    the triggers and one set for the user stays. When the saved ones cannot be read, ours are
    kept: dropping a PROMPT_LOCAL_ONLY would be worse."""
    environ = {
        name: value
        for name, value in system.environ.items()
        if not name.upper().startswith(("_PYI_", "_MEIPASS"))
    }
    try:
        saved = system.saved_environ()
    except OSError:
        return environ
    ours = {*config.env_names(), *config.ALIASES, ENV_FILE_VAR}
    kept = {name: value for name, value in environ.items() if name.upper() not in ours}
    return kept | {name: value for name, value in saved.items() if name in ours}


@contextlib.contextmanager
def _default_dll_folder(system: System) -> Iterator[None]:
    """A frozen build's DLL folder (set by PyInstaller's bootloader) is inherited by the
    programs it starts: reset it while Espanso starts."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle is None:
        yield
        return
    system.set_dll_folder(None)
    try:
        yield
    finally:
        system.set_dll_folder(bundle)


def launch(daemon: Path, verb: str, system: System) -> int | None:
    """Run `espansod.exe <verb>` behind a cmd.exe with its own hidden console: no pipe, no
    console, no Ctrl+C group and no working folder shared with us. The exit code, or None when
    it is still running after START_TIMEOUT (it is left alone: it may be the daemon itself).

    cmd.exe reads the path from a variable: it fills one in once, so a `%` in the path stays,
    and inside the quotes `&`, `^` and brackets are plain text. /s drops only the outer quotes,
    /v:off keeps a `!`. A string, since a list would escape the inner quotes."""
    command = f'"{_cmd_exe(system.environ)}" /d /v:off /s /c ""%{_LAUNCH_VAR}%" {verb}"'
    environ = {**_launch_environ(system), _LAUNCH_VAR: str(daemon)}
    with _default_dll_folder(system):
        process = system.popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
            cwd=daemon.parent,
            env=environ,
        )
    try:
        return int(process.wait(timeout=START_TIMEOUT))
    except subprocess.TimeoutExpired:
        return None


def _wait_running(system: System) -> bool:
    deadline = system.clock() + READY_TIMEOUT
    while True:
        if is_running(system):
            return True
        if system.clock() >= deadline:
            return False
        system.sleep(POLL_INTERVAL)


def run(argv: Sequence[str], system: System | None = None) -> Any:
    """deploy.run_command() for an `espanso ...` argv on Windows: stdout as a string, or a
    deploy.CommandFailure, answered without reading Espanso's output."""
    args = tuple(argv[1:])
    if system is None:
        shared = _shared.get() if args in QUERIES else None
        system = shared or System()
    daemon = find_daemon(system)
    if daemon is None:
        return CommandFailure()
    path = str(daemon)
    if args == ("path", "config"):
        folder = config_dir(daemon, system)
        if folder is None:
            error = f"{CONFIG_DIR_VAR} does not name a folder"
            return CommandFailure(found=True, path=path, error=error)
        return f"{folder}\n"
    if args == ("status",):
        running = is_running(system)
        if running:
            return "espanso is running\n"
        if running is None:  # no exit code: nobody knows
            error = "neither its pipe nor the process list can be read"
            return CommandFailure(found=True, path=path, error=error)
        return CommandFailure(found=True, path=path, returncode=1, error="espanso is not running")
    if args in (("start",), ("restart",)):
        # `restart` fails when Espanso is not running: start it then.
        verb = "restart" if is_running(system) else "start"
        try:
            code = launch(daemon, verb, system)
        except (OSError, subprocess.SubprocessError) as exc:
            return CommandFailure(found=True, path=path, error=str(exc))
        if code not in (0, None):
            return CommandFailure(found=True, path=path, returncode=code)
        if _wait_running(system):
            return ""
        return CommandFailure(found=True, path=path, error="Espanso did not start")
    return CommandFailure(found=True, path=path, error="not run on Windows")
