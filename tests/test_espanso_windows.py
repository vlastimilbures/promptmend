"""espanso_windows answers `espanso ...` on Windows without reading Espanso's output (#209,
#210, #211). Every probe is a fake, so these run on any OS."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from promptmend import deploy, doctor, espanso_windows, setup_guide
from promptmend.deploy import CommandFailure
from promptmend.espanso_windows import System

# Kept at import, before conftest refuses it in every test.
REAL_RUN_COMMAND = deploy.run_command


class FakeProcess:
    def __init__(self, code: int | None) -> None:
        self.code = code

    def wait(self, timeout: float) -> int:
        if self.code is None:
            raise subprocess.TimeoutExpired("cmd", timeout)
        return self.code


class Fakes:
    """A Windows box: files under tmp_path, a pipe list and a process list we control."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.pipes: list[str] | None = []
        self.images: list[str] | None = []
        self.on_path: dict[str, str] = {}
        self.registry: list[Path] = []
        self.launched: list[tuple[str, dict[str, Any]]] = []
        self.exit_code: int | None = 0
        self.starts_daemon = True
        self.now = 0.0
        self.environ = {
            "LOCALAPPDATA": str(tmp_path / "local"),
            "APPDATA": str(tmp_path / "roaming"),
            "USERPROFILE": str(tmp_path / "home"),
            "SystemRoot": str(tmp_path / "Windows"),
        }
        self.saved: dict[str, str] | None = {}
        self.dll_folders: list[str | None] = []

    def exe(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "espansod.exe"
        path.write_bytes(b"")
        return path

    def _pipes(self) -> list[str]:
        if self.pipes is None:
            raise espanso_windows.Unreadable("no listing")
        return self.pipes

    def _images(self) -> list[str]:
        if self.images is None:
            raise OSError("no process list")
        return self.images

    def _saved(self) -> dict[str, str]:
        if self.saved is None:
            raise OSError("no registry")
        return self.saved

    def _popen(self, command: str, **kwargs: Any) -> FakeProcess:
        self.launched.append((command, kwargs))
        if self.starts_daemon and self.pipes is not None:
            self.pipes.append(espanso_windows.PIPE_NAME)
        return FakeProcess(self.exit_code)

    def _sleep(self, seconds: float) -> None:
        self.now += seconds

    def system(self) -> System:
        return System(
            environ=self.environ,
            which=self.on_path.get,
            registry=lambda: self.registry,
            saved_environ=self._saved,
            set_dll_folder=self.dll_folders.append,
            images=self._images,
            pipes=self._pipes,
            popen=self._popen,
            sleep=self._sleep,
            clock=lambda: self.now,
        )

    def run(self, *args: str) -> Any:
        return espanso_windows.run(["espanso", *args], self.system())


@pytest.fixture
def box(tmp_path: Path) -> Fakes:
    return Fakes(tmp_path)


def test_not_found_anywhere(box: Fakes) -> None:
    assert box.run("path", "config") == CommandFailure()
    assert box.run("status") == CommandFailure()


# #211: a stale PATH (Windows Terminal) still finds the per-user install.
def test_finds_the_per_user_install_without_path(box: Fakes) -> None:
    box.exe(box.tmp / "local" / "Programs" / "Espanso")
    assert box.run("path", "config") == f"{box.tmp / 'roaming' / 'espanso'}\n"


def test_finds_it_next_to_espanso_cmd_and_in_the_registry(box: Fakes) -> None:
    on_path = box.exe(box.tmp / "path")
    box.on_path["espanso"] = str(on_path.with_name("espanso.cmd"))
    assert espanso_windows.find_daemon(box.system()) == on_path
    box.on_path.clear()
    installed = box.exe(box.tmp / "registry")
    box.registry = [installed.parent]
    assert espanso_windows.find_daemon(box.system()) == installed

    def broken() -> list[Path]:
        raise OSError("no registry")

    assert (
        espanso_windows.find_daemon(
            System(environ={}, which=lambda _: None, registry=broken, images=list)
        )
        is None
    )


# #210: a portable Espanso keeps its config in `.espanso` next to the executable, and the
# running one wins over another install.
def test_portable_config_of_the_running_daemon(box: Fakes) -> None:
    box.exe(box.tmp / "local" / "Programs" / "Espanso")
    portable = box.exe(box.tmp / "portable")
    (portable.parent / ".espanso").mkdir()
    box.images = [r"C:\Windows\explorer.exe", str(portable)]
    assert box.run("path", "config") == f"{portable.parent / '.espanso'}\n"
    box.images = None
    assert box.run("path", "config") == f"{box.tmp / 'roaming' / 'espanso'}\n"


# #542: every folder Espanso 2.4.1 looks at before %APPDATA%, in its order.
def test_config_dir_in_espansos_order(box: Fakes) -> None:
    exe = box.exe(box.tmp / "local" / "Programs" / "Espanso")
    home = box.tmp / "home"
    forced = box.tmp / "forced"
    expected = box.tmp / "roaming" / "espanso"
    for folder in (home / ".config" / "espanso", home / ".espanso", exe.parent / ".espanso"):
        assert box.run("path", "config") == f"{expected}\n"
        folder.parent.mkdir(parents=True, exist_ok=True)
        folder.write_text("a file is not a config folder")
        assert box.run("path", "config") == f"{expected}\n"
        folder.unlink()
        folder.mkdir()
        expected = folder
    assert box.run("path", "config") == f"{expected}\n"
    # Espanso trims it, and refuses to start when it is not a folder.
    box.environ["ESPANSO_CONFIG_DIR"] = f" {forced} "
    assert box.run("path", "config") == CommandFailure(
        found=True, path=str(exe), error="ESPANSO_CONFIG_DIR does not name a folder"
    )
    forced.mkdir()
    assert box.run("path", "config") == f"{forced}\n"


# #210: running is the daemon's pipe, never "the command printed something".
def test_status_from_the_pipe_then_the_process_list(box: Fakes) -> None:
    exe = box.exe(box.tmp / "local" / "Programs" / "Espanso")
    stopped = box.run("status")
    assert stopped == CommandFailure(
        found=True, path=str(exe), returncode=1, error="espanso is not running"
    )
    box.pipes = ["other", espanso_windows.PIPE_NAME]
    assert box.run("status") == "espanso is running\n"
    box.pipes = None
    box.images = [str(exe).upper()]
    assert box.run("status") == "espanso is running\n"
    box.images = None
    assert box.run("status") == CommandFailure(
        found=True, path=str(exe), error="neither its pipe nor the process list can be read"
    )
    check, _ = doctor.espanso_check(lambda argv: box.run(*argv[1:]), None)
    assert (check.status, check.data["running"]) == (doctor.WARN, None)
    assert setup_guide.espanso_row(check).status == setup_guide.UNKNOWN


# #209: started behind a hidden cmd.exe console, every stdio handle the null device.
def test_start_is_detached_and_waits_for_the_pipe(box: Fakes) -> None:
    exe = box.exe(box.tmp / "local" / "Programs" / "Espanso")
    assert box.run("restart") == ""
    ((command, kwargs),) = box.launched
    cmd = box.tmp / "Windows" / "System32" / "cmd.exe"
    assert command == f'"{cmd}" /d /v:off /s /c ""%PROMPTMEND_ESPANSOD%" start"'
    assert kwargs["env"]["PROMPTMEND_ESPANSOD"] == str(exe)
    assert kwargs["cwd"] == exe.parent  # never ours, which could then not be deleted
    assert kwargs["stdin"] is kwargs["stdout"] is kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["close_fds"] is True
    assert kwargs["creationflags"] == (
        espanso_windows.CREATE_NO_WINDOW | espanso_windows.CREATE_NEW_PROCESS_GROUP
    )
    assert box.run("restart") == ""
    assert box.launched[-1][0].endswith('" restart"')


# #542: Espanso hands its environment to every trigger, so it gets the settings Windows has
# saved, not those of this shell, and nothing of PyInstaller's.
def test_espanso_gets_the_saved_settings_not_the_shells(box: Fakes) -> None:
    box.exe(box.tmp / "local" / "Programs" / "Espanso")
    shell = {
        "PROMPT_GATE_OVERRIDE": "true",
        "ALLOW_CLOUD_OVERRIDE": "true",
        "PROMPTMEND_ENV": "C:/shell.env",
        "PROMPT_LOCAL_ONLY": "false",
        "_PYI_ARCHIVE_FILE": "x",
        "_MEIPASS2": "x",
    }
    box.environ |= {**shell, "HTTPS_PROXY": "http://proxy"}
    box.saved = {"PROMPT_LOCAL_ONLY": "true", "PROMPT_PERSONA": "me", "PATH": "saved"}
    assert box.run("start") == ""
    env = box.launched[-1][1]["env"]
    assert (env["PROMPT_LOCAL_ONLY"], env["PROMPT_PERSONA"]) == ("true", "me")
    assert not (shell.keys() - {"PROMPT_LOCAL_ONLY"}) & env.keys()
    assert env["HTTPS_PROXY"] == "http://proxy"
    assert "PATH" not in env  # only promptmend's settings come from the registry
    # Unknown saved settings: ours are kept rather than lost.
    box.saved = None
    assert box.run("start") == ""
    env = box.launched[-1][1]["env"]
    assert env["PROMPT_LOCAL_ONLY"] == "false"
    assert "_PYI_ARCHIVE_FILE" not in env


def test_a_frozen_build_resets_its_dll_folder_for_the_start(
    box: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    box.exe(box.tmp / "local" / "Programs" / "Espanso")
    assert box.run("start") == ""
    assert box.dll_folders == []
    monkeypatch.setattr(sys, "_MEIPASS", "bundle", raising=False)
    assert box.run("start") == ""
    assert box.dll_folders == [None, "bundle"]


# The real cmd.exe, with a copy of itself as espansod.exe: `/c exit 7` as the verb proves that
# the copy ran, whatever characters cmd.exe treats specially are in its path.
@pytest.mark.skipif(sys.platform != "win32", reason="needs cmd.exe")
@pytest.mark.parametrize("folder", ["plain", "a & b (x) [y]", "a^b & 50%OS% !c!"])
def test_launch_runs_any_path_on_windows(tmp_path: Path, folder: str) -> None:
    daemon = tmp_path / folder / "espansod.exe"
    daemon.parent.mkdir()
    shutil.copy(espanso_windows._cmd_exe(os.environ), daemon)
    assert espanso_windows.launch(daemon, "/c exit 7", System()) == 7


def test_saved_environ_prefers_the_user_and_expands(monkeypatch: pytest.MonkeyPatch) -> None:
    """Over a fake registry; kinds 1 and 2 are text and text with %VAR%, 4 a number."""
    values = {
        "machine": [("Prompt_Persona", "machine", 1), ("PROMPT_PROFILE", "general", 1)],
        "user": [("PROMPT_PERSONA", "user", 1), ("PROMPTMEND_ENV", "%X%/a", 2), ("N", 1, 4)],
    }
    fake = SimpleNamespace(
        HKEY_LOCAL_MACHINE="machine",
        HKEY_CURRENT_USER="user",
        REG_SZ=1,
        REG_EXPAND_SZ=2,
        OpenKey=lambda hive, key: contextlib.nullcontext(values[hive]),
        QueryInfoKey=lambda root: (0, len(root), 0),
        EnumValue=lambda root, index: root[index],
        ExpandEnvironmentStrings=lambda text: text.replace("%X%", "C:"),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert espanso_windows._saved_environ() == {
        "PROMPT_PERSONA": "user",
        "PROMPT_PROFILE": "general",
        "PROMPTMEND_ENV": "C:/a",
    }


@pytest.mark.skipif(sys.platform != "win32", reason="needs the Windows registry")
def test_saved_environ_reads_the_registry() -> None:
    assert espanso_windows._saved_environ()["PATH"]


def test_start_failures(box: Fakes) -> None:
    exe = str(box.exe(box.tmp / "local" / "Programs" / "Espanso"))
    box.exit_code, box.starts_daemon = 3, False
    assert box.run("start") == CommandFailure(found=True, path=exe, returncode=3)
    box.exit_code = None
    assert box.run("start") == CommandFailure(found=True, path=exe, error="Espanso did not start")
    assert box.now >= espanso_windows.READY_TIMEOUT

    def refused(argv: Sequence[str], **kwargs: Any) -> Any:
        raise PermissionError("access denied")

    system = System(
        environ=box.environ,
        which=lambda _: None,
        registry=list,
        saved_environ=dict,
        images=list,
        pipes=list,
        popen=refused,
    )
    failed = espanso_windows.run(["espanso", "start"], system)
    assert failed == CommandFailure(found=True, path=exe, error="access denied")
    assert box.run("edit").error == "not run on Windows"


def test_default_config_without_appdata(box: Fakes, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = box.exe(box.tmp / "x")
    monkeypatch.setattr(Path, "home", lambda: box.tmp / "home")
    got = espanso_windows.config_dir(exe, System(environ={}))
    assert got == box.tmp / "home" / "AppData" / "Roaming" / "espanso"
    assert espanso_windows._cmd_exe({}) == str(Path("C:\\Windows") / "System32" / "cmd.exe")


def test_pipe_listing_error_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(path: str) -> list[str]:
        raise FileNotFoundError(path)

    monkeypatch.setattr(os, "listdir", fail)
    with pytest.raises(espanso_windows.Unreadable):
        espanso_windows._pipes()
    monkeypatch.setattr(os, "listdir", lambda path: ["a"])
    assert espanso_windows._pipes() == ["a"]


def test_run_command_hands_espanso_to_it_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Sequence[str]] = []

    def fake(argv: Sequence[str]) -> str:
        seen.append(argv)
        return "C:/espanso\n"

    monkeypatch.setattr(deploy, "WINDOWS_ESPANSO", True)
    monkeypatch.setattr(espanso_windows, "run", fake)
    assert REAL_RUN_COMMAND(deploy.PATH_CONFIG) == "C:/espanso\n"
    assert seen == [deploy.PATH_CONFIG]


def test_not_found_names_where_it_looked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy, "WINDOWS_ESPANSO", True)
    assert CommandFailure().describe(deploy.PATH_CONFIG) == (
        "espanso was not found (PATH, %LOCALAPPDATA%\\Programs\\Espanso, registry)"
    )
    assert CommandFailure().describe(["uv"]) == "uv was not found on PATH"


# --- one look per reload (#315) -------------------------------------------------------------


def test_the_registry_is_walked_only_when_nothing_earlier_is_found(box: Fakes) -> None:
    walks: list[int] = []

    def registry() -> list[Path]:
        walks.append(1)
        return box.registry

    on_path = box.exe(box.tmp / "path")
    box.on_path["espansod"] = str(on_path)
    system = dataclasses.replace(box.system(), registry=registry)
    assert espanso_windows.find_daemon(system) == on_path
    assert walks == []
    box.on_path.clear()
    installed = box.exe(box.tmp / "registry")
    box.registry = [installed.parent]
    assert espanso_windows.find_daemon(system) == installed
    assert walks == [1]


def test_once_remembers_each_probe_and_its_failure(box: Fakes) -> None:
    looks = {"images": 0, "registry": 0}

    def images() -> list[str]:
        looks["images"] += 1
        raise OSError("no process list")

    def registry() -> list[Path]:
        looks["registry"] += 1
        return []

    system = dataclasses.replace(box.system(), images=images, registry=registry).once()
    box.pipes = None  # so status would fall back to the process list
    for _ in range(2):
        assert espanso_windows.run(["espanso", "path", "config"], system) == CommandFailure()
        assert espanso_windows.run(["espanso", "status"], system) == CommandFailure()
        assert espanso_windows.is_running(system) is None
    assert looks == {"images": 1, "registry": 1}


def test_one_look_shares_the_process_list_between_queries(
    box: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside one_look(), `path config` and `status` enumerate the processes once; a start
    looks again (it polls for the daemon), and so does a query after the look."""
    daemon = box.exe(box.tmp / "running")
    box.pipes = None
    enumerations: list[int] = []

    def images() -> list[str]:
        enumerations.append(1)
        return [str(daemon)]

    fake = dataclasses.replace(box.system(), images=images)
    monkeypatch.setattr(espanso_windows, "System", lambda: fake)
    with espanso_windows.one_look():
        with espanso_windows.one_look():  # a nested one keeps the outer look
            assert espanso_windows.run(["espanso", "path", "config"]) == (
                f"{box.tmp / 'roaming' / 'espanso'}\n"
            )
        assert espanso_windows.run(["espanso", "status"]) == "espanso is running\n"
        assert len(enumerations) == 1
        assert espanso_windows.run(["espanso", "start"]) == ""
        assert len(enumerations) > 1
    before = len(enumerations)
    assert espanso_windows.run(["espanso", "status"]) == "espanso is running\n"
    assert len(enumerations) == before + 2  # find_daemon, then is_running


def test_a_doctor_run_enumerates_the_processes_once(
    box: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    daemon = box.exe(box.tmp / "running")
    box.pipes = None  # so status falls back to the process list
    enumerations: list[int] = []

    def images() -> list[str]:
        enumerations.append(1)
        return [str(daemon)]

    fake = dataclasses.replace(box.system(), images=images)
    monkeypatch.setattr(espanso_windows, "System", lambda: fake)
    report = doctor.run(
        clipboard=False,
        runner=lambda argv: espanso_windows.run(argv) if argv[0] == "espanso" else None,
    )
    check = report.check("espanso")
    assert check is not None
    assert check.data["running"] is True
    assert len(enumerations) == 1
