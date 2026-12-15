"""Claude Overlay: a small see-through window that sends prompts to Claude Code.

One Claude Code process stays running in the chosen folder, in the permission
mode set in config.json (auto by default), and replies stream into the window.
Alt+C shows and hides it from anywhere.
"""

import ctypes
import ctypes.wintypes
import json
import os
import shutil
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

# The shortcut starts the plain windowless Python (no console window), so add
# this project's own packages by hand.
_SITE = Path(__file__).resolve().parent / ".venv" / "Lib" / "site-packages"
if _SITE.is_dir() and str(_SITE) not in sys.path:
    sys.path.insert(0, str(_SITE))

from PySide6.QtCore import (QAbstractNativeEventFilter, QObject, QPoint, Qt,
                            QTimer, Signal)
from PySide6.QtGui import (QAction, QColor, QFont, QIcon, QPainter, QPixmap,
                           QTextCursor)
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel,
                               QMenu, QPlainTextEdit, QPushButton, QSizeGrip,
                               QSystemTrayIcon, QTextBrowser, QVBoxLayout,
                               QWidget)

APP_DIR = Path(os.environ.get("APPDATA", Path.home())) / "claude-overlay"
CONFIG_PATH = APP_DIR / "config.json"
DEFAULTS = {
    "permission_mode": "auto",      # same as the terminal setup
    "hotkey": "alt+c",              # first free one of these is used
    "hotkey_fallbacks": ["ctrl+alt+c", "ctrl+shift+space"],
    "opacity": 0.85,                # 0.2 (Ghost) to 1.0 (solid)
    "folder": str(Path.home()),
    "recent_folders": [],
    "geometry": None,               # [x, y, w, h]
}
CREATE_NO_WINDOW = 0x08000000


def load_config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def find_claude():
    found = shutil.which("claude")
    if found:
        return found
    guess = Path.home() / ".local" / "bin" / "claude.exe"
    return str(guess) if guess.exists() else "claude"


# ---------------------------------------------------------------- hotkey ----

MODS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
KEYS = {"space": 0x20, "`": 0xC0, "enter": 0x0D}
WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000


def parse_hotkey(text):
    mods, vk = MOD_NOREPEAT, None
    for part in text.lower().split("+"):
        part = part.strip()
        if part in MODS:
            mods |= MODS[part]
        elif part in KEYS:
            vk = KEYS[part]
        elif len(part) == 1:
            vk = ord(part.upper())
    return mods, vk


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == 1:
                self.callback()
                return True, 0
        return False, 0


# ---------------------------------------------------------------- runner ----

class Runner(QObject):
    """Keeps one Claude Code process running and feeds it prompts.

    The process is started ahead of time (so the first prompt is quick too) and
    reads prompts as JSON lines on stdin. It is restarted, resuming the same
    chat, if it dies or if the folder changes.
    """

    text = Signal(str)       # a piece of reply text
    tool = Signal(str)       # a short line saying which tool is running
    session = Signal(str)    # the session id, so a restart keeps context
    finished = Signal(str)   # end of a reply: empty when fine, else an error

    def __init__(self):
        super().__init__()
        self.proc = None
        self.folder = None
        self.mode = None
        self.gen = 0             # bumps on every restart; old readers go quiet
        self.busy = False
        self.stderr_tail = deque(maxlen=15)

    # -- process lifetime
    def _alive_for(self, folder, mode):
        return (self.proc is not None and self.proc.poll() is None
                and self.folder == folder and self.mode == mode)

    def _spawn(self, folder, session_id, mode):
        self._kill()
        args = [find_claude(), "-p", "--input-format", "stream-json",
                "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--permission-mode", mode]
        if session_id:
            args += ["--resume", session_id]
        try:
            proc = subprocess.Popen(
                args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        except FileNotFoundError:
            return "Could not find the claude command."
        except OSError as exc:
            return str(exc)
        self.proc, self.folder, self.mode = proc, folder, mode
        self.stderr_tail.clear()
        gen = self.gen
        threading.Thread(target=self._read, args=(proc, gen), daemon=True).start()
        threading.Thread(target=self._read_err, args=(proc,), daemon=True).start()
        return ""

    def _kill(self):
        self.gen += 1
        proc, self.proc = self.proc, None
        self.busy = False
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW)

    def warm(self, folder, session_id, mode):
        """Start the process now so it is ready before the next prompt."""
        if not self._alive_for(folder, mode):
            self._spawn(folder, session_id, mode)

    def reset(self):
        """Forget the chat: the next prompt starts a new one."""
        self._kill()

    shutdown = reset

    # -- prompts
    def send(self, prompt, folder, session_id, mode):
        msg = json.dumps({"type": "user",
                          "message": {"role": "user", "content": prompt}})
        for attempt in range(2):
            if not self._alive_for(folder, mode):
                err = self._spawn(folder, session_id, mode)
                if err:
                    self.finished.emit(err)
                    return
            try:
                self.busy = True
                self.proc.stdin.write((msg + "\n").encode("utf-8"))
                self.proc.stdin.flush()
                return
            except (OSError, AttributeError):
                self._kill()     # it died while idle; restart and try again
        self.busy = False
        self.finished.emit("Could not start Claude Code.")

    def stop(self):
        """Interrupt the reply but keep the process (and the chat) alive."""
        if not self.busy or not self.proc:
            return
        req = {"type": "control_request", "request_id": f"stop-{self.gen}",
               "request": {"subtype": "interrupt"}}
        try:
            self.proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:
            pass
        gen = self.gen
        QTimer.singleShot(5000, lambda: self._force_stop(gen))

    def _force_stop(self, gen):
        if self.busy and gen == self.gen:   # interrupt was ignored: kill it
            self._kill()
            self.finished.emit("")

    # -- output
    def _read_err(self, proc):
        for raw in proc.stderr:
            self.stderr_tail.append(raw.decode("utf-8", "replace").rstrip())

    def _read(self, proc, gen):
        for raw in proc.stdout:
            if gen != self.gen:
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                self._handle(line)
        code = proc.wait()
        if gen == self.gen:
            self.proc = None
            if self.busy:
                self.busy = False
                tail = "\n".join(self.stderr_tail).strip()
                self.finished.emit(tail or f"Claude Code stopped (exit code {code}).")

    def _handle(self, line):
        try:
            ev = json.loads(line)
        except ValueError:
            return
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self.session.emit(ev.get("session_id", ""))
        elif kind == "stream_event" and not ev.get("parent_tool_use_id"):
            delta = ev.get("event", {}).get("delta", {})
            if delta.get("type") == "text_delta":
                self.text.emit(delta.get("text", ""))
        elif kind == "assistant" and not ev.get("parent_tool_use_id"):
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    self.tool.emit(describe_tool(block))
        elif kind == "result":
            self.busy = False
            error = ""
            if ev.get("is_error"):
                error = str(ev.get("result") or ev.get("subtype")
                            or "Claude reported an error.")
            self.finished.emit(error)


def describe_tool(block):
    name = block.get("name", "tool")
    inp = block.get("input", {}) or {}
    detail = (inp.get("description") or inp.get("command") or inp.get("file_path")
              or inp.get("pattern") or inp.get("query") or inp.get("url") or "")
    detail = " ".join(str(detail).split())
    if len(detail) > 80:
        detail = detail[:77] + "..."
    return f"{name}: {detail}" if detail else name


# ---------------------------------------------------------------- window ----

STYLE = """
QWidget { color: #e8e8ea; font-family: 'Segoe UI'; font-size: 10pt; }
QTextBrowser, QPlainTextEdit { background: transparent; border: none; }
QPlainTextEdit#input { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,40);
    border-radius: 8px; padding: 6px; }
QPushButton { background: transparent; border: none; color: #b8b8be; padding: 2px 6px; }
QPushButton:hover { color: #ffffff; background: rgba(255,255,255,25); border-radius: 5px; }
QLabel#status { color: #9a9aa2; font-size: 9pt; }
QMenu { background: #26262b; border: 1px solid #44444a; }
QMenu::item { padding: 5px 18px; }
QMenu::item:selected { background: #3a3a42; }
QScrollBar:vertical { background: transparent; width: 6px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,50); border-radius: 3px; min-height: 20px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""


class PromptBox(QPlainTextEdit):
    send = Signal()
    escape = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
                event.modifiers() & Qt.ShiftModifier):
            self.send.emit()
            return
        if event.key() == Qt.Key_Escape:
            self.escape.emit()
            return
        super().keyPressEvent(event)


class Overlay(QWidget):
    def __init__(self, cfg):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.cfg = cfg
        self.session_id = None
        self.transcript = ""     # markdown of finished turns
        self.reply = ""          # markdown of the turn in progress
        self.busy = False
        self.drag_from = None

        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Claude Overlay")
        self.setStyleSheet(STYLE)
        self.setMinimumSize(320, 220)

        # top bar
        self.folder_btn = QPushButton()
        self.folder_btn.setToolTip("Folder Claude works in")
        self.folder_btn.clicked.connect(self.folder_menu)
        new_btn = QPushButton("New chat")
        new_btn.clicked.connect(self.new_chat)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.hide()
        menu_btn = QPushButton("⋯")
        menu_btn.clicked.connect(self.settings_menu)
        hide_btn = QPushButton("✕")
        hide_btn.setObjectName("hide")
        hide_btn.clicked.connect(self.hide)
        self.bar = QWidget()
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self.folder_btn)
        bar.addStretch()
        for b in (self.stop_btn, new_btn, menu_btn, hide_btn):
            bar.addWidget(b)

        # conversation
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.setFrameShape(QTextBrowser.NoFrame)

        # prompt
        self.input = PromptBox()
        self.input.setObjectName("input")
        self.input.setPlaceholderText("Ask Claude…  (Enter sends, Shift+Enter new line)")
        self.input.setFixedHeight(64)
        self.input.send.connect(self.send)
        self.input.escape.connect(self.hide)

        self.status = QLabel("")
        self.status.setObjectName("status")
        grip = QSizeGrip(self)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.addWidget(self.status, 1)
        foot.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 6)
        layout.setSpacing(6)
        layout.addWidget(self.bar)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.input)
        layout.addLayout(foot)

        self.runner = Runner()
        self.runner.text.connect(self.on_text)
        self.runner.tool.connect(self.on_tool)
        self.runner.session.connect(self.on_session)
        self.runner.finished.connect(self.on_finished)

        self.render_timer = QTimer(self, singleShot=True, interval=60)
        self.render_timer.timeout.connect(self.render)

        geo = cfg.get("geometry")
        if geo:
            self.setGeometry(*geo)
        else:
            screen = QApplication.primaryScreen().availableGeometry()
            self.setGeometry(screen.right() - 500, screen.bottom() - 620, 480, 600)
        self.update_folder_label()
        self.render()

    # painting: rounded, see-through panel
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(255, 255, 255, 40))
        p.setBrush(QColor(22, 22, 26, int(255 * self.cfg["opacity"])))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 12, 12)

    # dragging by the top area
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < self.bar.geometry().bottom() + 6:
            self.drag_from = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self.drag_from is not None:
            self.move(e.globalPosition().toPoint() - self.drag_from)

    def mouseReleaseEvent(self, _):
        if self.drag_from is not None:
            self.drag_from = None
            self.remember_geometry()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.remember_geometry()

    def remember_geometry(self):
        g = self.geometry()
        self.cfg["geometry"] = [g.x(), g.y(), g.width(), g.height()]
        save_config(self.cfg)

    # show / hide
    def toggle(self):
        if self.isVisible() and self.isActiveWindow():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
            # Windows only lets a background app take focus with this nudge
            ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
            self.input.setFocus()

    # folders
    def update_folder_label(self):
        folder = Path(self.cfg["folder"])
        name = folder.name or str(folder)
        if folder == Path.home():
            name = "~"
        self.folder_btn.setText(name)
        self.folder_btn.setToolTip(str(folder))

    def folder_menu(self):
        menu = QMenu(self)
        for f in [self.cfg["folder"]] + [r for r in self.cfg["recent_folders"]
                                         if r != self.cfg["folder"]][:9]:
            act = menu.addAction(f)
            act.setCheckable(True)
            act.setChecked(f == self.cfg["folder"])
            act.triggered.connect(lambda _=False, f=f: self.set_folder(f))
        menu.addSeparator()
        menu.addAction("Choose another folder…", self.browse_folder)
        menu.exec(self.folder_btn.mapToGlobal(QPoint(0, self.folder_btn.height())))

    def browse_folder(self):
        f = QFileDialog.getExistingDirectory(self, "Folder for Claude", self.cfg["folder"])
        if f:
            self.set_folder(str(Path(f)))

    def set_folder(self, folder):
        if folder == self.cfg["folder"]:
            return
        if not Path(folder).is_dir():
            self.status.setText(f"Folder not found: {folder}")
            return
        recent = [folder] + [r for r in self.cfg["recent_folders"] if r != folder]
        self.cfg["recent_folders"] = recent[:10]
        self.cfg["folder"] = folder
        save_config(self.cfg)
        self.update_folder_label()
        self.new_chat()
        self.status.setText(f"Working in {folder}. New chat started.")

    # settings menu
    def settings_menu(self):
        menu = QMenu(self)
        op = menu.addMenu("See-through")
        for label, val in (("Solid", 1.0), ("Light", 0.9), ("Medium", 0.8),
                           ("Strong", 0.65), ("Very", 0.45), ("Ghost", 0.2)):
            act = op.addAction(label)
            act.setCheckable(True)
            act.setChecked(abs(self.cfg["opacity"] - val) < 0.01)
            act.triggered.connect(lambda _=False, v=val: self.set_opacity(v))
        menu.addAction("Copy last reply", self.copy_last)
        menu.addAction("Open this chat in the terminal", self.open_in_terminal)
        menu.addSeparator()
        menu.addAction("Quit", QApplication.quit)
        menu.exec(self.mapToGlobal(QPoint(self.width() - 160, 34)))

    def set_opacity(self, val):
        self.cfg["opacity"] = val
        save_config(self.cfg)
        self.update()

    def copy_last(self):
        if self.last_reply:
            QApplication.clipboard().setText(self.last_reply)
            self.status.setText("Copied.")

    def open_in_terminal(self):
        if not self.session_id:
            self.status.setText("No chat yet to open.")
            return
        subprocess.Popen(["wt", "-d", self.cfg["folder"], find_claude(),
                          "--resume", self.session_id])

    # conversation
    last_reply = ""
    stopped = False

    def warm(self):
        self.runner.warm(self.cfg["folder"], self.session_id,
                         self.cfg["permission_mode"])

    def new_chat(self):
        self.runner.reset()
        self.busy = False
        self.stop_btn.hide()
        self.session_id = None
        self.transcript = ""
        self.reply = ""
        self.last_reply = ""
        self.status.setText("New chat.")
        self.render()
        self.input.setFocus()
        self.warm()

    def send(self):
        prompt = self.input.toPlainText().strip()
        if not prompt or self.busy:
            return
        self.input.clear()
        self.busy = True
        self.stopped = False
        self.stop_btn.show()
        self.status.setText("Thinking…")
        quoted = "\n".join("> " + ln if ln else ">" for ln in prompt.splitlines())
        self.transcript += f"{quoted}\n\n"
        self.reply = ""
        self.last_reply = ""
        self.render()
        self.runner.send(prompt, self.cfg["folder"], self.session_id,
                         self.cfg["permission_mode"])

    def stop(self):
        self.stopped = True
        self.runner.stop()
        self.status.setText("Stopped.")

    def on_text(self, piece):
        self.reply += piece
        self.last_reply += piece
        self.status.setText("Writing…")
        self.render_timer.start()

    def on_tool(self, line):
        safe = line.replace("*", "").replace("_", "\\_")
        sep = "\n\n" if self.reply and not self.reply.endswith("\n\n") else ""
        self.reply += f"{sep}*› {safe}*\n\n"
        self.status.setText(f"Running {line.split(':')[0]}…")
        self.render_timer.start()

    def on_session(self, sid):
        if sid:
            self.session_id = sid

    def on_finished(self, error):
        if self.stopped:
            error = ""
            self.reply += "\n\n*(stopped)*"
        if error:
            self.reply += f"\n\n**Error:** {error}"
        self.transcript += self.reply.rstrip() + "\n\n---\n\n"
        self.reply = ""
        self.busy = False
        self.stop_btn.hide()
        if not error and not self.stopped:
            self.status.setText("Done.")
        self.render()

    def render(self):
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 30
        md = self.transcript + self.reply
        self.view.setMarkdown(md)
        if at_bottom:
            self.view.moveCursor(QTextCursor.End)
            bar.setValue(bar.maximum())


# ------------------------------------------------------------------ main ----

def make_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#d97757"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setPen(QColor("white"))
    p.setFont(QFont("Segoe UI", 30, QFont.Bold))
    p.drawText(pm.rect(), Qt.AlignCenter, "C")
    p.end()
    return QIcon(pm)


def main():
    # only one copy at a time
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "ClaudeOverlaySingleton")
    if ctypes.windll.kernel32.GetLastError() == 183:
        return
    cfg = load_config()
    save_config(cfg)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    icon = make_icon()
    app.setWindowIcon(icon)
    win = Overlay(cfg)
    win.warm()    # start Claude Code now so the first prompt is quick

    hk_filter = HotkeyFilter(win.toggle)
    app.installNativeEventFilter(hk_filter)
    hotkey = None
    for candidate in [cfg["hotkey"]] + list(cfg.get("hotkey_fallbacks", [])):
        mods, vk = parse_hotkey(candidate)
        if vk and ctypes.windll.user32.RegisterHotKey(None, 1, mods, vk):
            hotkey = candidate
            break
    shown = (hotkey or "no hotkey").title()
    win.findChild(QPushButton, "hide").setToolTip(f"Hide (Esc). {shown} brings it back.")

    tray = QSystemTrayIcon(icon)
    tray.setToolTip(f"Claude Overlay ({shown})")
    menu = QMenu()
    show_act = QAction("Show / hide", menu)
    show_act.triggered.connect(win.toggle)
    menu.addAction(show_act)
    menu.addAction("Quit", app.quit)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: win.toggle()
                           if r == QSystemTrayIcon.Trigger else None)
    tray.show()

    win.toggle()
    if hotkey is None:
        win.status.setText("Every hotkey choice is taken. Set one in config.json.")
    else:
        win.status.setText(f"{shown} shows and hides this window.")
    code = app.exec()
    ctypes.windll.user32.UnregisterHotKey(None, 1)
    win.runner.shutdown()
    del mutex
    sys.exit(code)


def log_crash(*exc_info):
    """With no console window, errors would vanish; keep them in error.log."""
    import traceback
    APP_DIR.mkdir(parents=True, exist_ok=True)
    with open(APP_DIR / "error.log", "a", encoding="utf-8") as f:
        f.write("".join(traceback.format_exception(*exc_info)) + "\n")
    sys.__excepthook__(*exc_info)


if __name__ == "__main__":
    sys.excepthook = log_crash
    main()
