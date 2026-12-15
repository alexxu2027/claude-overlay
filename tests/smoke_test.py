"""End-to-end test of the overlay window against the fake `claude`.

Run with tests\\bin first on PATH so `claude` is the fake. Checks: a reply
streams in, follow-ups reuse the same process, Stop interrupts but keeps the
process and chat, and New chat starts a new process. Exits 0 on success.
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import overlay  # noqa: E402

print("claude command used:", overlay.find_claude())
app = QApplication([])
overlay.save_config = lambda cfg: None          # leave the real config alone
cfg = dict(overlay.DEFAULTS)
cfg["folder"] = tempfile.gettempdir()
win = overlay.Overlay(cfg)
win.show()
win.warm()

results = []
failures = []


def pid():
    return win.runner.proc.pid if win.runner.proc else None


def check(name, ok, detail=""):
    results.append(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
    if not ok:
        failures.append(name)


state = {"step": 0, "pid": None}


def ask(text):
    win.input.setPlainText(text)
    win.send()


def on_finished(_err):
    QTimer.singleShot(150, next_step)


def next_step():
    s = state["step"]
    state["step"] += 1
    if s == 0:
        state["pid"] = pid()
        ask("hello")
    elif s == 1:
        check("reply streams in", "Echo: hello (turn 1)" in win.transcript)
        check("tool line shown", "Bash: Fake tool call" in win.transcript)
        ask("again")
    elif s == 2:
        check("follow-up reuses the process", pid() == state["pid"] and
              "(turn 2)" in win.transcript, f"pid {pid()}")
        ask("slow count")
        QTimer.singleShot(1000, win.stop)
    elif s == 3:
        check("stop interrupts the reply", win.stopped and "(stopped)" in win.transcript)
        check("stop keeps the process", pid() == state["pid"])
        ask("after stop")
    elif s == 4:
        check("chat continues after stop", "Echo: after stop (turn 4)" in win.transcript)
        win.new_chat()
        check("new chat starts a new process", pid() not in (None, state["pid"]))
        ask("fresh")
    elif s == 5:
        check("new chat starts over", "Echo: fresh (turn 1)" in win.transcript)
        finish()


def finish():
    win.runner.shutdown()
    print("\n".join(results))
    print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
    app.exit(1 if failures else 0)


win.runner.finished.connect(on_finished)
QTimer.singleShot(500, next_step)
QTimer.singleShot(60000, lambda: (results.append("FAIL  timed out"),
                                  failures.append("timeout"), finish()))
sys.exit(app.exec())
