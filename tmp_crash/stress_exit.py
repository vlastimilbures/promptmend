"""Temporary (#554): run a process many times and count the ones a signal ends.

stress_exit.py MODE SECONDS [WORKERS]
  trigger   the real `improve --trigger-id il` against smoke's stub
  thread    only a daemon thread told to stop as the interpreter ends (no PromptMend)
  joined    the same, waiting for the thread first
  nothread  an interpreter that starts and ends
"""

from __future__ import annotations

import collections
import os
import subprocess
import sys
import tempfile
import threading
import time

THREAD = """
import threading, sys
class A:
    def __init__(self):
        self.c = threading.Condition(threading.Lock()); self.stop = False
        self.t = threading.Thread(target=self.run, daemon=True); self.t.start()
    def run(self):
        with self.c:
            while not self.stop:
                self.c.wait(30)
    def cancel(self):
        with self.c:
            self.stop = True; self.c.notify()
a = A(); a.cancel()
"""
CODE = {"thread": THREAD, "joined": THREAD + "a.t.join(1)\n", "nothread": "import threading"}


def main() -> int:
    mode, seconds = sys.argv[1], float(sys.argv[2])
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 2 * (os.cpu_count() or 2)
    env, expected = dict(os.environ), b""
    stub = None
    if mode == "trigger":
        from promptmend import smoke

        stub = smoke.stub_server()
        server = stub.__enter__()
        env = {**smoke.stub_env(server.port, os.environ), "PROMPT_HISTORY": "true"}
        home = tempfile.mkdtemp()
        env.update(HOME=home, XDG_DATA_HOME=home, XDG_CONFIG_HOME=home)
        argv = [sys.executable, "-P", "-m", "promptmend.entry", "improve", "--provider", "ollama"]
        argv += ["--trigger-id", "il", "--source", "argument", "--text", "draft"]
        expected = smoke.REPLY.encode()
    else:
        argv = [sys.executable, "-I", "-S", "-c", CODE[mode]]
    codes: collections.Counter[int] = collections.Counter()
    complete: collections.Counter[bool] = collections.Counter()
    lock, end = threading.Lock(), time.monotonic() + seconds

    def work() -> None:
        while time.monotonic() < end:
            proc = subprocess.run(argv, env=env, capture_output=True, check=False)  # noqa: S603
            with lock:
                codes[proc.returncode] += 1
                if proc.returncode:
                    complete[proc.stdout == expected] += 1

    threads = [threading.Thread(target=work) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if stub:
        stub.__exit__(None, None, None)
    total = sum(codes.values())
    print(
        f"{mode}: {total} runs, exit codes {dict(codes)}, output complete when it failed: "
        f"{dict(complete)}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
