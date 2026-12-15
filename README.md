# Claude Overlay

A small, see-through window for Windows that floats above your other windows and
lets you prompt [Claude Code](https://claude.com/claude-code) without opening a
terminal. Press **Alt+C** from anywhere to show or hide it.

> Unofficial community tool. Not made or endorsed by Anthropic.

## What it does

- Sends your prompts to Claude Code and streams the replies in, with formatting
  (bold, lists, code) and one line for each action Claude takes, such as
  `› Bash: Count lines in overlay.py`.
- Keeps one Claude Code process running in the background, so replies start
  quickly and follow-up questions keep their context.
- Works in whatever folder you pick. The folder button remembers your last 10.
- Six see-through levels, from Solid to Ghost. Only the background fades; the
  text stays solid.
- Stays out of the taskbar. A tray icon shows or hides it, and the window
  remembers where you put it.

## Requirements

- Windows 10 or 11 (x64 or ARM64)
- Python 3.10 or later (3.11 or later on ARM, the first version built for it),
  or [uv](https://docs.astral.sh/uv/)
- Claude Code installed and logged in. Check that `claude` works in a terminal.

Each push is tested on clean x64 and ARM Windows machines: the install script,
the window against a stand-in for `claude`, and a launch from the shortcut.

## Install

```powershell
git clone https://github.com/alexxu2027/claude-overlay.git
cd claude-overlay
powershell -ExecutionPolicy Bypass -File install.ps1
```

This creates a `.venv` with PySide6 and adds **Claude Overlay** to the Start
Menu. Add `-Startup` to also open it when you log in.

To run it by hand instead: `.venv\Scripts\python.exe overlay.py`.

If the window never appears, look in `%APPDATA%\claude-overlay\error.log`.

## Using it

| Key or button | What it does |
| --- | --- |
| Alt+C | Show or hide the window |
| Enter / Shift+Enter | Send / new line |
| Esc | Hide |
| Folder name (top left) | Pick the folder Claude works in (starts a new chat) |
| New chat | Clear the conversation |
| Stop | Interrupt the reply; the chat is kept |
| ⋯ | See-through level, copy last reply, open the chat in Windows Terminal, quit |

Drag the top bar to move the window and the bottom-right corner to resize it.

## Permissions: read this first

Claude cannot stop and ask you to approve an action from this window, so the
overlay runs Claude Code in a fixed permission mode. The default is **`auto`**:
Claude can edit files and run commands, with Claude Code's automatic safety
checks deciding what needs blocking. If you want something more careful, set
`permission_mode` in the config file (see below) to another mode Claude Code
accepts, such as `acceptEdits` or `manual`. Actions that would need your
approval are then refused rather than asked about.

## Settings

Saved in `%APPDATA%\claude-overlay\config.json`. Edit it while the overlay is
closed.

| Setting | Default | Meaning |
| --- | --- | --- |
| `permission_mode` | `auto` | Passed to `claude --permission-mode` |
| `hotkey` | `alt+c` | Show/hide key. Modifiers: ctrl, alt, shift, win |
| `hotkey_fallbacks` | `ctrl+alt+c`, `ctrl+shift+space` | Tried in order if the hotkey is taken |
| `opacity` | `0.85` | Background opacity, 0.2 (Ghost) to 1.0 (Solid) |
| `folder` | your home folder | Where Claude works |

While the overlay runs, its hotkey belongs to it, so Alt+C does nothing in
other apps. Change `hotkey` if that gets in your way.

## How it works

`overlay.py` is a single PySide6 file. It starts
`claude -p --input-format stream-json --output-format stream-json` in the chosen
folder, writes each prompt to it as a line of JSON, and draws the streamed
events. Stop sends Claude Code's interrupt request. If the process exits, the
next prompt restarts it with `--resume` so the chat carries on.

## License

MIT
