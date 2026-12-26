"""Windows end to end: types PromptMend's triggers into a text window with the real Espanso and
the built promptmend.exe, against a stub provider on 127.0.0.1 (#541).

Run only by .github/workflows/e2e-windows.yml, on a throwaway runner: it writes Espanso's and
PromptMend's settings, deploys, detaches, types and uses the clipboard. It refuses to start
anywhere else.

    uv run python scripts/e2e_windows.py --exe <promptmend.exe> --evidence <folder>

No request leaves the machine: timing.timing_env() points every provider at the stub and sets
placeholder keys. Each case ends in one mode:

- typed: the keys were sent with SendInput and Espanso expanded the trigger;
- match-exec: the runner cannot type (the control match did not expand either), so the trigger
  text was put into the window and `espansod match exec` expanded it;
- command: no trigger is involved;
- failed. A trigger that did not react to typing while the control match did is a failure,
  whatever match exec makes of it.

What it relies on, read in the source of Espanso 2.4.1:

- keys without a hardware source, as SendInput's are, are dropped unless config/default.yml has
  `win32_exclude_orphan_events: false`, and always while Espanso erases a trigger;
- Escape clears Espanso's key buffer, so the next trigger counts as the start of a word;
- `match exec` returns before the expansion, and erases as many characters as the trigger has;
- the first-run windows stay away when the kvs/ files below hold `true`;
- a clipboard without text is not restored after an expansion: the pasted text stays on it.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from promptmend import assets, deploy, espanso_windows, smoke, timing

TYPED, MATCH_EXEC, COMMAND, FAILED = "typed", "match-exec", "command", "failed"

CONTROL, CONTROL_REPLY = ":e2e", "e2e control: expanded"
CONTROL_FILE = "e2e-control.yml"
CONTROL_MATCH = f"""matches:
  - trigger: "{CONTROL}"
    replace: "{CONTROL_REPLY}"
    force_mode: clipboard
"""
ESPANSO_CONFIG = "win32_exclude_orphan_events: false\nshow_notifications: false\n"
# Espanso's own preferences, in its runtime folder: no wizard, welcome or warning window.
ESPANSO_PREFERENCES = {
    "has_completed_wizard": "true",
    "has_selected_auto_start_option": "true",
    "has_displayed_welcome": "true",
    "should_display_troubleshoot_for_non_fatal_errors": "false",
}
WORKER_PIPE = "espansoworkerv2"

DRAFT = "Write a short note to the team about the new release."
PERSONA = "Jsem analytik, píšu česky: příliš žluťoučký kůň. Tôi sống ở Hà Nội, Việt Nam 🚀👩‍💻"
UNICODE_DRAFT = (
    "Řekni týmu, že nová verze vyšla. 🚀\n\n- čeština: příliš žluťoučký kůň\n"
    "- tiếng Việt: phiên bản mới đã sẵn sàng\n\tindented 👩‍💻"
)
# With every section of the `default` profile, so improve adds no "does not follow" note.
UNICODE_REPLY = "\n\n".join(
    f"<{name}>\n{line}\n</{name}>"
    for name, line in (
        ("CONTEXT", "Jsem analytik: žluťoučký kůň 🚀"),
        ("GOAL", "Thông báo phiên bản mới cho cả nhóm"),
        ("INSTRUCTIONS", "1/ první krok\n2/ bước thứ hai\n\n3/ 👩‍💻"),
        ("CONSTRAINTS", "- nejvýš 100 slov"),
        ("INPUTS", "- không có"),
        ("OUTPUTS", "krátká zpráva"),
    )
)
CONCEALED = "e2e concealed item, never to be sent"

# Seconds. No case starts after BUDGET, so the evidence is written well inside the step's limit.
BUDGET = 330.0
EXPAND_TIMEOUT = 25.0
# A trigger still in the window after this long, with no request, was not detected (Espanso
# erases it only once the CLI has answered).
REACT_TIMEOUT = 12.0
# A wrong text that has not changed for this long is final.
SETTLED = 3.0
KEY_PAUSE = 0.04

_started = time.monotonic()


def log(message: str) -> None:
    print(f"[{time.monotonic() - _started:6.1f}s] {message}", flush=True)


# --- Pure parts (tests/test_e2e_windows.py) ------------------------------------------------


@dataclass
class Result:
    name: str
    mode: str
    detail: str = ""
    seconds: float = 0.0
    # Reported, never counted.
    informational: bool = False


def normalised(text: str) -> str:
    """Line breaks as \\n: the CLI, Espanso and the text box each have their own."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def reacted(trigger: str, text: str, requests: int) -> bool:
    """Whether Espanso expanded something. The trigger, its start (a slow window) and an empty
    window (no key arrived) do not show it."""
    return requests > 0 or not trigger.startswith(text)


def template_text(persona: str) -> str:
    """What -p- pastes: the match file's block with ``persona``, without the last newline."""
    block = assets.read_match("prompts-template.yml").split("replace: |\n", 1)[1]
    return textwrap.dedent(block).replace("{{persona}}", persona).rstrip("\n")


def verdict(results: Sequence[Result], can_type: bool) -> tuple[str, int]:
    """The run's headline and exit code. A run on match exec never reads as a full pass."""
    failed = [r.name for r in results if r.mode == FAILED and not r.informational]
    cannot = "this runner cannot type: the control match did not react to typed keys"
    if failed or not results:
        return f"FAILED: {', '.join(failed) or 'no case ran'}" + (
            "" if can_type else f" ({cannot})"
        ), 1
    if not can_type:
        return f"PARTIAL, not a full pass: {cannot}; triggers ran through match exec", 0
    return "PASSED: every trigger was typed", 0


def summary(results: Sequence[Result], can_type: bool, machine: str) -> str:
    """The job summary, in Markdown."""

    def cell(text: str) -> str:
        return " ".join(text.replace("|", "\\|").replace("`", "'").split())[:400]

    lines = [
        f"### Espanso end to end on {machine}",
        "",
        f"**{verdict(results, can_type)[0]}**",
        "",
        "| Case | Mode | Seconds | Detail |",
        "| --- | --- | ---: | --- |",
    ]
    for r in results:
        name = f"{r.name} (informational)" if r.informational else r.name
        mode = f"**{r.mode}**" if r.mode == FAILED else r.mode
        lines.append(f"| {cell(name)} | {mode} | {r.seconds:.1f} | {cell(r.detail)} |")
    return "\n".join(lines) + "\n"


# --- The stub provider ---------------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    path: str
    model: str
    draft: str


class _Handler(BaseHTTPRequestHandler):
    server: Stub

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw)
            request = Request(self.path, body["model"], body["messages"][-1]["content"])
        except (ValueError, LookupError, TypeError) as exc:
            request = Request(self.path, "", f"unreadable request ({exc!r}): {raw[:200]!r}")
        self.server.requests.append(request)
        log(f"stub: POST {request.path} model={request.model} draft={request.draft!a}")
        reply = {
            "choices": [{"message": {"content": self.server.reply}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
        data = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        return


class Stub(ThreadingHTTPServer):
    """smoke's stub answers one fixed text and keeps only paths; this one, for the
    OpenAI-compatible calls the tested triggers make, has a reply per case and keeps what it
    was sent."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.reply = smoke.REPLY
        self.requests: list[Request] = []


# --- Windows: keys, windows, clipboard -----------------------------------------------------


# Fixed-width types: wintypes' LONG and DWORD have other sizes off Windows, where the layout
# is tested.
class _MouseInput(ctypes.Structure):
    _fields_ = (
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _KeyInput(ctypes.Structure):
    _fields_ = (
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _InputUnion(ctypes.Union):
    _fields_ = (("mi", _MouseInput), ("ki", _KeyInput))


class Input(ctypes.Structure):
    _fields_ = (("type", ctypes.c_uint32), ("u", _InputUnion))


VK_SHIFT, VK_RETURN, VK_ESCAPE = 0x10, 0x0D, 0x1B
_KEYUP = 0x0002
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


class Desktop:
    """The user32/kernel32 calls the driver makes."""

    def __init__(self) -> None:
        win_dll = getattr(ctypes, "WinDLL")  # noqa: B009 - absent from ctypes off Windows
        self._u = u = win_dll("user32", use_last_error=True)
        self._k = k = win_dll("kernel32", use_last_error=True)
        handle, uint = ctypes.c_void_p, ctypes.c_uint
        u.SendInput.argtypes = [uint, ctypes.POINTER(Input), ctypes.c_int]
        u.SendInput.restype = uint
        u.VkKeyScanW.argtypes = [ctypes.c_wchar]
        u.VkKeyScanW.restype = ctypes.c_short
        u.MapVirtualKeyW.argtypes = [uint, uint]
        u.MapVirtualKeyW.restype = uint
        u.GetForegroundWindow.restype = handle
        u.SetForegroundWindow.argtypes = [handle]
        u.GetWindowTextW.argtypes = [handle, ctypes.c_wchar_p, ctypes.c_int]
        u.GetClassNameW.argtypes = [handle, ctypes.c_wchar_p, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [handle, ctypes.POINTER(ctypes.c_uint32)]
        u.GetWindowThreadProcessId.restype = ctypes.c_uint32
        u.GetWindowRect.argtypes = [handle, ctypes.c_void_p]
        u.GetKeyboardLayout.argtypes = [ctypes.c_uint32]
        u.GetKeyboardLayout.restype = handle
        u.OpenClipboard.argtypes = [handle]
        u.GetClipboardData.argtypes = [uint]
        u.GetClipboardData.restype = handle
        u.SetClipboardData.argtypes = [uint, handle]
        u.SetClipboardData.restype = handle
        u.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
        u.RegisterClipboardFormatW.restype = uint
        k.GlobalAlloc.argtypes = [uint, ctypes.c_size_t]
        k.GlobalAlloc.restype = handle
        k.GlobalLock.argtypes = [handle]
        k.GlobalLock.restype = handle
        k.GlobalUnlock.argtypes = [handle]

    def _send(self, *inputs: Input) -> None:
        array = (Input * len(inputs))(*inputs)
        sent = self._u.SendInput(len(inputs), array, ctypes.sizeof(Input))
        if sent != len(inputs):
            error = getattr(ctypes, "get_last_error")()  # noqa: B009 - Windows only
            raise OSError(f"SendInput sent {sent} of {len(inputs)} events (error {error})")

    def key(self, vk: int, *, up: bool) -> None:
        scan = self._u.MapVirtualKeyW(vk, 0)
        self._send(Input(1, _InputUnion(ki=_KeyInput(vk, scan, _KEYUP if up else 0, 0, 0))))
        time.sleep(KEY_PAUSE)

    def tap(self, vk: int) -> None:
        self.key(vk, up=False)
        self.key(vk, up=True)

    def type_text(self, text: str) -> None:
        for char in text:
            scanned = self._u.VkKeyScanW(char)
            vk, shift = scanned & 0xFF, bool(scanned & 0x100)
            if scanned == -1 or scanned & 0x600:
                raise OSError(f"no plain key types {char!r} on this keyboard layout")
            if shift:
                self.key(VK_SHIFT, up=False)
            self.tap(vk)
            if shift:
                self.key(VK_SHIFT, up=True)

    def foreground(self) -> int:
        return int(self._u.GetForegroundWindow() or 0)

    def describe(self, window: int) -> str:
        title, kind = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(200)
        pid = ctypes.c_uint32()
        self._u.GetWindowTextW(window, title, 200)
        self._u.GetClassNameW(window, kind, 200)
        thread = self._u.GetWindowThreadProcessId(window, ctypes.byref(pid))
        layout = self._u.GetKeyboardLayout(thread) or 0
        return (
            f"window {window:#x} title={title.value!r} class={kind.value!r} pid={pid.value} "
            f"layout={layout:#x}"
        )

    def bring_front(self, form: int, box: int) -> bool:
        """The test window in front, by asking and else by a click into its text box (Windows
        lets only the foreground program give the foreground away)."""
        for attempt in range(4):
            if self.foreground() == form:
                return True
            log(f"in front: {self.describe(self.foreground())}; bringing the test window there")
            if attempt % 2 == 0:
                self._u.SetForegroundWindow(form)
            else:
                rect = (ctypes.c_int32 * 4)()
                self._u.GetWindowRect(box, rect)
                self._u.SetCursorPos((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
                self._send(
                    *(Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, f, 0, 0))) for f in (2, 4))
                )
            time.sleep(0.5)
        return self.foreground() == form

    @contextlib.contextmanager
    def _clipboard(self) -> Iterator[None]:
        for _ in range(40):
            if self._u.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            raise OSError("the clipboard stayed held by another program")
        try:
            yield
        finally:
            self._u.CloseClipboard()

    def clipboard(self) -> str | None:
        """The clipboard's text; None when it holds none."""
        with self._clipboard():
            data = self._u.GetClipboardData(_CF_UNICODETEXT)
            pointer = self._k.GlobalLock(data) if data else None
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                self._k.GlobalUnlock(data)

    def _put(self, kind: int, data: bytes) -> None:
        memory = self._k.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        pointer = self._k.GlobalLock(memory)
        ctypes.memmove(pointer, data, len(data))
        self._k.GlobalUnlock(memory)
        if not self._u.SetClipboardData(kind, memory):
            raise OSError(f"SetClipboardData failed for format {kind}")

    def set_clipboard(self, text: str | None, *, concealed: bool = False) -> None:
        """``text`` with Windows line breaks, or an empty clipboard; ``concealed`` adds the
        format password managers mark their items with."""
        with self._clipboard():
            self._u.EmptyClipboard()
            if text is not None:
                data = text.replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
                self._put(_CF_UNICODETEXT, data)
            if concealed:
                name = "ExcludeClipboardContentFromMonitorProcessing"
                self._put(self._u.RegisterClipboardFormatW(name), b"\1\0\0\0")


# --- Programs and the test window ----------------------------------------------------------


def run(argv: Sequence[str], env: Mapping[str, str] | None, timeout: float) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) of ``argv``, logged. The output goes through files: a
    program left running that inherited a pipe would block the read of it for good."""
    log(f"run: {subprocess.list2cmdline(argv)}")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            code = subprocess.run(  # noqa: S603 - fixed programs, no shell
                list(argv),
                env=None if env is None else dict(env),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                timeout=timeout,
                creationflags=espanso_windows.CREATE_NO_WINDOW,
                check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            code = -1
            log(f"  timed out after {timeout:.0f} s")
        texts = []
        for stream in (out, err):
            stream.seek(0)
            texts.append(normalised(stream.read().decode("utf-8", "replace")))
    log(f"  exit code {code}")
    for name, text in zip(("stdout", "stderr"), texts, strict=True):
        for line in text.splitlines()[:60]:
            log(f"  {name}: {line}")
    return code, texts[0], texts[1]


def wait_until(check: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


POWERSHELL = ("powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File")

# The text file ends in a NUL, so a half-written one is recognised. Setting the text deletes
# command.txt last: by then text.txt holds it.
WINDOW_SCRIPT = r"""param([string]$Dir)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$utf8 = New-Object System.Text.UTF8Encoding($false)
$form = New-Object System.Windows.Forms.Form
$form.Text = 'promptmend e2e'
$form.Size = New-Object System.Drawing.Size(900, 600)
$form.StartPosition = 'CenterScreen'
$form.TopMost = $true
$box = New-Object System.Windows.Forms.TextBox
$box.Multiline = $true
$box.AcceptsReturn = $true
$box.AcceptsTab = $true
$box.WordWrap = $false
$box.ScrollBars = 'Both'
$box.MaxLength = 0
$box.Dock = 'Fill'
$box.Font = New-Object System.Drawing.Font('Segoe UI', 11)
$form.Controls.Add($box)
$script:written = $null
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 100
$timer.Add_Tick({
  try {
    $command = "$Dir\command.txt"
    $has = [IO.File]::Exists($command)
    if ($has) {
      $box.Text = [IO.File]::ReadAllText($command, $utf8)
      $box.SelectionStart = $box.TextLength
      [void]$box.Focus()
    }
    if ($has -or ($box.Text -cne $script:written)) {
      $text = $box.Text
      [IO.File]::WriteAllText("$Dir\text.txt", $text + [char]0, $utf8)
      $script:written = $text
    }
    if ($has) { [IO.File]::Delete($command) }
  } catch {
    [IO.File]::AppendAllText("$Dir\window.log", "$_`r`n")
  }
})
$form.Add_Shown({
  $form.Activate()
  [void]$box.Focus()
  [IO.File]::WriteAllText("$Dir\handles.txt", "$($form.Handle) $($box.Handle)" + [char]0)
  $timer.Start()
})
[System.Windows.Forms.Application]::Run($form)
"""

SCREENSHOT_SCRIPT = r"""param([string]$Path)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
$image = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
$graphics = [System.Drawing.Graphics]::FromImage($image)
$graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
$image.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png)
"""


class Window:
    """A topmost WinForms text box in a PowerShell of its own, read and set through files."""

    def __init__(self, folder: Path) -> None:
        self._dir = folder
        script = folder / "window.ps1"
        script.write_text(WINDOW_SCRIPT, "utf-8")
        with (folder / "powershell.log").open("wb") as output:
            self._process = subprocess.Popen(  # noqa: S603 - our script, no shell
                [*POWERSHELL, str(script), "-Dir", str(folder)],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                creationflags=espanso_windows.CREATE_NO_WINDOW,
            )
        if not wait_until(lambda: self._read("handles.txt") is not None, 40):
            raise OSError(f"the test window did not open: {self.errors()}")
        self.form, self.box = (int(h) for h in (self._read("handles.txt") or "").split())
        log(f"test window open: form {self.form:#x}, text box {self.box:#x}")

    def _read(self, name: str) -> str | None:
        try:
            text = (self._dir / name).read_bytes().decode("utf-8", "replace")
        except OSError:
            return None
        return text[:-1] if text.endswith("\0") else None

    def errors(self) -> str:
        found = []
        for name in ("powershell.log", "window.log"):
            with contextlib.suppress(OSError):
                found.append((self._dir / name).read_text("utf-8", "replace"))
        return ascii("".join(found)[-2000:])

    def text(self) -> str:
        found: list[str] = []

        def read() -> bool:
            text = self._read("text.txt")
            found.extend([] if text is None else [text])
            return bool(found)

        if not wait_until(read, 3):
            raise OSError(f"the test window's text cannot be read: {self.errors()}")
        return found[0]

    def set_text(self, text: str) -> None:
        command, new = self._dir / "command.txt", self._dir / "command.new"
        new.write_bytes(text.encode("utf-8"))
        new.replace(command)
        if not wait_until(lambda: not command.exists(), 5):
            raise OSError(f"the test window did not take its text: {self.errors()}")

    def close(self) -> None:
        self._process.kill()


# --- The cases -----------------------------------------------------------------------------


@dataclass
class Driver:
    exe: Path
    evidence: Path
    stub: Stub
    env: dict[str, str]
    desktop: Desktop
    window: Window
    espansod: Path
    can_type: bool = True
    results: list[Result] = field(default_factory=list)

    @property
    def espanso_dir(self) -> Path:
        return Path(os.environ["APPDATA"]) / "espanso"

    @property
    def runtime_dir(self) -> Path:
        return Path(os.environ["LOCALAPPDATA"]) / "espanso"

    # Espanso

    def cli(self, *args: str) -> tuple[int, str, str]:
        return run([str(self.exe), *args], self.env, 60)

    def espanso(self, *args: str, timeout: float = 30) -> int:
        """espansod.exe with the stub's environment. It prints to a console, never to us."""
        return run([str(self.espansod), *args], self.env, timeout)[0]

    def pipes(self) -> set[str]:
        wanted = {espanso_windows.PIPE_NAME, WORKER_PIPE}
        return wanted & set(espanso_windows.System().pipes())

    def processes(self) -> set[str]:
        """The process ids of every espansod.exe."""
        query = ["tasklist.exe", "/FI", "IMAGENAME eq espansod.exe", "/FO", "CSV", "/NH"]
        rows = csv.reader(run(query, None, 20)[1].splitlines())
        return {row[1] for row in rows if len(row) > 1 and row[0].lower() == "espansod.exe"}

    def wait_ready(self) -> None:
        if not wait_until(lambda: len(self.pipes()) == 2, 30):
            raise OSError(f"Espanso did not come up; its pipes: {sorted(self.pipes())}")
        # The worker opens its pipe before it listens to the keyboard.
        time.sleep(2)

    def restart_with_our_environment(self) -> None:
        """Stop Espanso and start it from here, so that it and the CLI it runs have the stub's
        URLs and keys whatever environment deploy started it with."""
        self.espanso("stop")
        if not wait_until(lambda: not self.pipes(), 10) or self.processes():
            log("Espanso did not stop; ending its processes")
            run(["taskkill.exe", "/F", "/T", "/IM", "espansod.exe"], None, 20)
            wait_until(lambda: not self.pipes(), 10)
        self.espanso("start")
        self.wait_ready()

    # One expansion

    def _attempt(self, mode: str, trigger: str, done: Callable[[str], bool]) -> tuple[bool, str]:
        """Expand ``trigger`` once; (done, the window's text at the end)."""
        if not self.desktop.bring_front(self.window.form, self.window.box):
            in_front = self.desktop.describe(self.desktop.foreground())
            log(f"the test window is not in front: {in_front}")
        self.window.set_text("" if mode == TYPED else trigger)
        before = len(self.stub.requests)
        if mode == TYPED:
            self.desktop.tap(VK_ESCAPE)
            self.desktop.type_text(trigger)
        else:
            # One item: `--trigger -i-` would read as two options.
            self.espanso("match", "exec", f"--trigger={trigger}")
        started = changed = time.monotonic()
        last = ""
        while True:
            text = normalised(self.window.text())
            now = time.monotonic()
            if text != last:
                log(f"  window: {text!a}")
                last, changed = text, now
            if text != trigger and done(text):
                return True, text
            requests = len(self.stub.requests) - before
            late = now - started > EXPAND_TIMEOUT
            unseen = text == trigger and not requests and now - started > REACT_TIMEOUT
            wrong = not trigger.startswith(text) and now - changed > SETTLED
            if late or unseen or wrong:
                why = "too late" if late else "no reaction" if unseen else "another text"
                log(f"  {mode} {trigger}: {why}, {requests} request(s)")
                return False, text
            time.sleep(0.1)

    def expand(self, trigger: str, done: Callable[[str], bool]) -> tuple[str, str]:
        """_expand(), then a pause: Espanso puts the clipboard back 0.3 s after its paste, and
        does not try again when another program, as this one, has the clipboard open."""
        try:
            return self._expand(trigger, done)
        finally:
            time.sleep(1)

    def _expand(self, trigger: str, done: Callable[[str], bool]) -> tuple[str, str]:
        """Expand ``trigger`` until ``done(window text)``; (mode, what went wrong or "")."""
        before = len(self.stub.requests)
        if self.can_type:
            ok, text = self._attempt(TYPED, trigger, done)
            if ok:
                return TYPED, ""
            if reacted(trigger, text, len(self.stub.requests) - before):
                return FAILED, f"typed {trigger} gave {text!a}"
            if trigger == CONTROL:
                log("the control match did not react; typing it once more")
                if self._attempt(TYPED, trigger, done)[0]:
                    return TYPED, ""
                log("THIS RUNNER CANNOT TYPE: the control match did not react to typed keys")
                self.can_type = False
        ok, text = self._attempt(MATCH_EXEC, trigger, done)
        if self.can_type:
            also = "works" if ok else f"gave {text!a}"
            return FAILED, f"typed {trigger} expanded nothing (the control did); match exec {also}"
        return (MATCH_EXEC, "") if ok else (FAILED, f"match exec {trigger} gave {text!a}")

    def rewrite(
        self,
        trigger: str,
        draft: str | None,
        expected: Callable[[str], bool],
        *,
        requests: int,
        clipboard: str | None,
        concealed: bool = False,
    ) -> tuple[str, str]:
        """An improve trigger on the clipboard ``draft``: the window's text, the number of
        requests, the draft they carried and what the clipboard holds afterwards (None: only
        logged)."""
        self.desktop.set_clipboard(draft, concealed=concealed)
        before = len(self.stub.requests)

        def done(text: str) -> bool:
            return expected(text) and len(self.stub.requests) - before >= requests

        mode, problem = self.expand(trigger, done)
        problems = [problem] if problem else []
        raw = self.window.text()
        log(f"  window, raw UTF-8: {raw.encode('utf-8')!r}")
        after = self.desktop.clipboard()
        log(f"  clipboard afterwards: {after!a}")
        if clipboard is not None and normalised(after or "") != clipboard:
            problems.append(f"the clipboard holds {after!a}, not {clipboard!a}")
        sent = self.stub.requests[before:]
        if len(sent) != requests:
            problems.append(f"{len(sent)} request(s), expected {requests}")
        problems += [
            f"a request carried {r.draft!a}"
            for r in sent
            if draft is not None and draft not in r.draft
        ]
        if problems:
            return FAILED, "; ".join(problems)
        return mode, f"{len(sent)} request(s)"

    # The cases, in the order they run

    def case_deploy(self) -> tuple[str, str]:
        code, _, _ = self.cli("espanso", "deploy", "--yes")
        problems = [] if code == 0 else [f"deploy exited {code}"]
        if not wait_until(lambda: len(self.pipes()) == 2, 30):
            problems.append(f"deploy left Espanso without its pipes ({sorted(self.pipes())})")
        shutil.copytree(self.espanso_dir, self.evidence / "espanso-config", dirs_exist_ok=True)
        launcher = deploy.launcher_text(self.exe)
        launchers: set[str] = set()
        for name in assets.match_names():
            path = self.espanso_dir / "match" / name
            text = path.read_text("utf-8") if path.is_file() else ""
            called = deploy.launchers_in(text)
            log(f"  {path}: {len(text)} characters, calls {called}")
            launchers |= called
            if not text:
                problems.append(f"{name} was not deployed")
        if launchers != {launcher}:
            problems.append(f"the matches call {launchers}, not {launcher}")
        self.restart_with_our_environment()
        return (FAILED, "; ".join(problems)) if problems else (COMMAND, "Espanso started")

    def case_control(self) -> tuple[str, str]:
        self.desktop.set_clipboard(DRAFT)
        return self.expand(CONTROL, lambda text: text == CONTROL_REPLY)

    def case_i(self) -> tuple[str, str]:
        return self.rewrite("-i-", DRAFT, lambda t: t == smoke.REPLY, requests=1, clipboard=DRAFT)

    def case_ip(self) -> tuple[str, str]:
        return self.rewrite("-ip-", DRAFT, lambda t: t == smoke.REPLY, requests=1, clipboard=DRAFT)

    def case_p(self) -> tuple[str, str]:
        wanted = template_text(PERSONA)
        with self.setting("PROMPT_PERSONA", PERSONA):
            self.desktop.set_clipboard(DRAFT)
            return self.expand("-p-", lambda text: text.rstrip("\n") == wanted)

    def case_unicode(self) -> tuple[str, str]:
        self.stub.reply = UNICODE_REPLY
        try:
            return self.rewrite(
                "-i-",
                UNICODE_DRAFT,
                lambda text: text == UNICODE_REPLY,
                requests=1,
                clipboard=UNICODE_DRAFT,
            )
        finally:
            self.stub.reply = smoke.REPLY

    def case_empty(self) -> tuple[str, str]:
        start = "[promptmend: The clipboard has no text"
        return self.rewrite("-i-", None, lambda t: t.startswith(start), requests=0, clipboard=None)

    def case_concealed(self) -> tuple[str, str]:
        start = "[promptmend: The clipboard held a password-manager item"
        mode, detail = self.rewrite(
            "-i-",
            CONCEALED,
            lambda t: t.startswith(start),
            requests=0,
            clipboard=None,
            concealed=True,
        )
        if CONCEALED in (self.desktop.clipboard() or ""):
            return FAILED, f"{detail}; the concealed item is still on the clipboard"
        return mode, f"{detail}; the item is gone from the clipboard"

    def case_clipboard_output(self) -> tuple[str, str]:
        with self.setting("PROMPT_OUTPUT", "clipboard"):
            return self.rewrite(
                "-i-", DRAFT, lambda text: text == "", requests=1, clipboard=smoke.REPLY
            )

    def case_status(self) -> tuple[str, str]:
        problems = []
        code, out, _ = self.cli("espanso", "status")
        states = {
            line.split()[-1]: line.rsplit(None, 1)[0].strip()
            for line in out.splitlines()
            if line.startswith("  ") and line.split()[-1] in assets.match_names()
        }
        if code != 0 or states != dict.fromkeys(assets.match_names(), deploy.IN_SYNC):
            problems.append(f"status exited {code} with {states}")
        code, out, _ = self.cli("doctor", "--no-clipboard", "--json")
        if code not in (0, 4):
            problems.append(f"doctor exited {code}")
        (self.evidence / "doctor.json").write_text(out, "utf-8")
        checks = json.loads(out)["checks"]
        espanso, matches = checks["espanso"]["data"], checks["match_files"]["data"]
        if not espanso["running"] or Path(espanso["config_dir"]) != self.espanso_dir:
            problems.append(f"doctor's espanso check says {espanso}")
        if {f["name"]: f["state"] for f in matches["files"]} != states:
            problems.append(f"doctor's match_files check says {matches}, status {states}")
        return (FAILED, "; ".join(problems)) if problems else (COMMAND, "both: running, in sync")

    def case_restart(self) -> tuple[str, str]:
        before = self.processes()
        code = self.espanso("restart", timeout=40)
        self.wait_ready()
        if kept := self.processes() & before:
            return FAILED, f"espanso restart (exit code {code}) kept the processes {kept}"
        could_type = self.can_type
        mode, detail = self.case_control()
        if could_type and not self.can_type:
            # The runner did type before: Espanso stopped listening, which match exec would hide.
            self.can_type = True
            return FAILED, "after the restart the control match no longer reacts to typed keys"
        return mode, detail or "pipes back, the control match expands"

    def case_form(self) -> tuple[str, str]:
        """-if- opens Espanso's own form. Enter submits its defaults."""
        self.desktop.set_clipboard(DRAFT)
        before = len(self.stub.requests)
        self.desktop.bring_front(self.window.form, self.window.box)
        mode = TYPED if self.can_type else MATCH_EXEC
        self.window.set_text("" if self.can_type else "-if-")
        if self.can_type:
            self.desktop.tap(VK_ESCAPE)
            self.desktop.type_text("-if-")
        else:
            self.espanso("match", "exec", "--trigger=-if-")
        opened = wait_until(
            lambda: self.desktop.foreground() not in (0, self.window.form), REACT_TIMEOUT
        )
        log(f"  in front: {self.desktop.describe(self.desktop.foreground())}")
        self.screenshot("form")
        if not opened:
            return FAILED, "no form came to the front"
        time.sleep(1)
        self.desktop.tap(VK_RETURN)
        if wait_until(lambda: normalised(self.window.text()) == smoke.REPLY, 15):
            return mode, f"form submitted, {len(self.stub.requests) - before} request(s)"
        self.desktop.tap(VK_ESCAPE)
        return FAILED, f"form opened, then the window held {self.window.text()!a}"

    def case_detach(self) -> tuple[str, str]:
        code, _, _ = self.cli("espanso", "detach", "--remove-all", "--yes")
        left = {p.name for p in (self.espanso_dir / "match").iterdir()}
        log(f"  left in match/: {sorted(left)}")
        # base.yml and packages/ are Espanso's own.
        extra = left - {CONTROL_FILE, "base.yml", "packages"}
        if code != 0 or extra or CONTROL_FILE not in left:
            return FAILED, f"detach exited {code}; match/ holds {sorted(left)}"
        if not wait_until(lambda: len(self.pipes()) == 2, 30):
            return FAILED, "Espanso does not run after detach"
        return COMMAND, "only our own files gone, Espanso runs"

    # Around them

    @contextlib.contextmanager
    def setting(self, name: str, value: str) -> Iterator[None]:
        """A saved setting: the CLI Espanso starts reads it from config.toml."""
        if self.cli("config", "set", name, value)[0] != 0:
            raise OSError(f"config set {name} failed")
        try:
            yield
        finally:
            self.cli("config", "unset", name)

    def screenshot(self, name: str) -> None:
        script = self.evidence / "screenshot.ps1"
        script.write_text(SCREENSHOT_SCRIPT, "utf-8")
        with contextlib.suppress(OSError):
            run([*POWERSHELL, str(script), "-Path", str(self.evidence / f"{name}.png")], None, 30)
        script.unlink()

    def run_case(
        self, name: str, case: Callable[[], tuple[str, str]], *, informational: bool = False
    ) -> None:
        """One case's result, whatever it does: a failure never stops the others."""
        log(f"=== {name}")
        started = time.monotonic()
        if started - _started > BUDGET:
            mode, detail = FAILED, f"not run: the run was past its {BUDGET:.0f} s"
        else:
            try:
                mode, detail = case()
            except Exception as exc:
                log(traceback.format_exc())
                mode, detail = FAILED, f"{type(exc).__name__}: {exc}"
        seconds = time.monotonic() - started
        self.results.append(Result(name, mode, detail, round(seconds, 1), informational))
        log(f"=== {name}: {mode} {detail}")
        slug = f"{len(self.results):02d}"
        with contextlib.suppress(OSError):
            (self.evidence / f"{slug}-window.txt").write_bytes(self.window.text().encode("utf-8"))
        if mode == FAILED:
            log(f"  in front: {self.desktop.describe(self.desktop.foreground())}")
            self.screenshot(f"{slug}-failed")

    def run_all(self) -> None:
        self.run_case("deploy", self.case_deploy)
        self.run_case(f"control match {CONTROL}", self.case_control)
        self.screenshot("after-control")
        self.run_case("-i-", self.case_i)
        self.run_case("-ip-", self.case_ip)
        self.run_case("-p- with a Czech, Vietnamese and emoji persona", self.case_p)
        self.run_case("-i- with a multi-line Unicode draft and reply", self.case_unicode)
        self.run_case("-i- with an empty clipboard", self.case_empty)
        self.run_case("-i- with a concealed clipboard", self.case_concealed)
        self.run_case("-i- with PROMPT_OUTPUT=clipboard", self.case_clipboard_output)
        self.run_case("espanso status and doctor agree", self.case_status)
        self.run_case("espanso restart", self.case_restart)
        self.run_case("-if- (form)", self.case_form, informational=True)
        self.run_case("detach", self.case_detach)


# --- The run -------------------------------------------------------------------------------


def write_espanso_settings(espansod: Path) -> None:
    """Espanso's settings, its preferences and the control match, before its first start."""
    appdata, local = Path(os.environ["APPDATA"]), Path(os.environ["LOCALAPPDATA"])
    # Folders Espanso would use before %APPDATA%\espanso; promptmend deploys to the latter.
    for other in (espansod.parent / ".espanso", Path.home() / ".espanso"):
        log(f"{other} exists: {other.exists()}")
    log(f"ESPANSO_CONFIG_DIR={os.environ.get('ESPANSO_CONFIG_DIR')!r}")
    log(f"~/.config/espanso exists: {(Path.home() / '.config' / 'espanso').exists()}")
    files = {
        appdata / "espanso" / "config" / "default.yml": ESPANSO_CONFIG,
        appdata / "espanso" / "match" / CONTROL_FILE: CONTROL_MATCH,
        **{local / "espanso" / "kvs" / k: v for k, v in ESPANSO_PREFERENCES.items()},
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        log(f"wrote {path}: {text!r}")


def child_env(port: int) -> dict[str, str]:
    """Every provider on the stub with a placeholder key (timing_env checks that). The persona
    and the output are left to config.toml, which two cases set."""
    env = timing.timing_env(port, os.environ)
    for name in ("PROMPT_PERSONA", "PROMPT_OUTPUT", "PROMPTMEND_ENV", "ESPANSO_CONFIG_DIR"):
        env.pop(name, None)
    return {**env, "PROMPT_UPDATE_CHECK": "false"}


def collect(driver: Driver, evidence: Path) -> None:
    driver.screenshot("end")
    source = driver.runtime_dir / "espanso.log"
    try:
        text = source.read_text("utf-8", "replace")
    except OSError as exc:
        log(f"no Espanso log: {exc}")
        return
    (evidence / "espanso.log").write_text(text, "utf-8")
    log(f"--- the end of {source}")
    for line in text.splitlines()[-120:]:
        log(f"  espanso: {line}")


def report(results: Sequence[Result], can_type: bool, evidence: Path) -> int:
    headline, code = verdict(results, can_type)
    log(headline)
    machine = f"{os.environ.get('E2E_RUNNER') or platform.platform()} ({platform.machine()})"
    text = summary(results, can_type, machine)
    (evidence / "summary.md").write_text(text, "utf-8")
    data = {"headline": headline, "can_type": can_type, "machine": machine}
    data |= {"cases": [asdict(r) for r in results]}
    (evidence / "results.json").write_text(json.dumps(data, indent=2), "utf-8")
    if target := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(target, "a", encoding="utf-8") as stream:
            stream.write(text)
    if code or not can_type:
        print(f"::{'error' if code else 'warning'}::{machine}: {headline}", flush=True)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description="Espanso end to end on a Windows CI runner")
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        print("Only for a Windows runner of e2e-windows.yml: it rewrites the live Espanso.")
        return 2
    # The runner's code page cannot show everything the programs print.
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # type: ignore[union-attr]
    evidence: Path = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    exe: Path = args.exe.resolve()
    log(f"{platform.platform()} {platform.machine()}, Python {platform.python_version()}")

    window: Window | None = None
    driver: Driver | None = None
    results: list[Result] = []
    stub = Stub()
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    try:
        espansod = espanso_windows.find_daemon(espanso_windows.System())
        if espansod is None or not exe.is_file():
            raise OSError(f"not installed: espansod.exe is {espansod}, promptmend.exe {exe}")
        log(f"espansod.exe: {espansod}; promptmend.exe: {exe}; stub port {stub.server_port}")
        write_espanso_settings(espansod)
        folder = evidence / "window"
        folder.mkdir(exist_ok=True)
        desktop = Desktop()
        log(f"in front at the start: {desktop.describe(desktop.foreground())}")
        window = Window(folder)
        env = child_env(stub.server_port)
        driver = Driver(exe, evidence, stub, env, desktop, window, espansod, results=results)
        driver.run_all()
    except Exception as exc:
        log(traceback.format_exc())
        results.append(Result("setup", FAILED, f"{type(exc).__name__}: {exc}"))
    finally:
        if driver is not None:
            collect(driver, evidence)
        if window is not None:
            window.close()
        run(["taskkill.exe", "/F", "/T", "/IM", "espansod.exe"], None, 20)
        stub.shutdown()
    return report(results, driver is None or driver.can_type, evidence)


if __name__ == "__main__":
    sys.exit(main())
