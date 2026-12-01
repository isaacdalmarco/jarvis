"""
puggyterm.py — PuggyTerm's workspaces and tabs, read off its own layout file,
and a new tab opened in the running app.

PuggyTerm has no scripting dictionary and its UI socket only takes
`new-window`, so:
  * reading is `~/.config/puggyterm/layout.tsv` (which PuggyTerm rewrites as
    the layout changes) plus `puggyterm sessions` for what is running now;
  * opening a tab is keystrokes through System Events — the same
    Accessibility permission `dialog.py` already needs.
"""
from __future__ import annotations

import asyncio
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

LAYOUT_PATH = Path.home() / ".config" / "puggyterm" / "layout.tsv"
APP_BIN = Path("/Applications/PuggyTerm.app/Contents/MacOS/puggyterm")
BUNDLE_ID = "dev.puggy.puggyterm"


@dataclass
class Tab:
    title: str
    workspace: str
    panes: list[int] = field(default_factory=list)
    cwd: str = ""
    command: str = ""          # what the first pane is running, "" for a bare shell


def installed() -> bool:
    return APP_BIN.exists()


def parse_layout(text: str) -> tuple[dict[str, str], list[Tab]]:
    """(workspace id -> name, tabs in order). Unknown lines are ignored, so a
    newer PuggyTerm that adds fields degrades to fewer details, not a crash."""
    workspaces: dict[str, str] = {}
    tabs: list[Tab] = []
    run: dict[int, str] = {}
    cwd: dict[int, str] = {}
    for line in text.splitlines():
        f = line.split("\t")
        kind = f[0]
        if kind == "ws" and len(f) >= 3:
            workspaces[f[1]] = f[2]
        elif kind == "tab" and len(f) >= 5:
            # tab <title> <first pane> <layout, e.g. L2 or a split tree> <workspace id>
            panes = [int(n) for n in re.findall(r"\d+", f[3])] or [int(f[2])]
            tabs.append(Tab(title=f[1], workspace=f[4], panes=panes))
        elif kind in ("run", "cwd") and len(f) >= 3 and f[1].isdigit():
            (run if kind == "run" else cwd)[int(f[1])] = f[2]
    for t in tabs:
        t.workspace = workspaces.get(t.workspace, t.workspace)
        first = t.panes[0]
        t.cwd, t.command = cwd.get(first, ""), run.get(first, "")
    return workspaces, tabs


def read_layout() -> tuple[dict[str, str], list[Tab]]:
    try:
        return parse_layout(LAYOUT_PATH.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}, []


def running_pids() -> dict[int, int]:
    """pane id -> pid of the program in it, from `puggyterm sessions`."""
    if not installed():
        return {}
    try:
        out = subprocess.run([str(APP_BIN), "sessions"], capture_output=True,
                             text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    pids = {}
    for m in re.finditer(r"^\s*(\d+)\s+pid\s+(\d+)", out, re.M):
        pids[int(m.group(1))] = int(m.group(2))
    return pids


_cache: tuple[float, dict[int, Tab], dict[int, int]] = (0.0, {}, {})


def _parents() -> dict[int, int]:
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True,
                             text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    pp = {}
    for line in out.split("\n"):
        f = line.split()
        if len(f) == 2 and f[0].isdigit() and f[1].isdigit():
            pp[int(f[0])] = int(f[1])
    return pp


def tab_for_pid(pid: int | None, max_age: float = 3.0) -> Tab | None:
    """The tab whose pane process is `pid` or one of its ancestors — Claude
    Code runs as a child of the pane's own process. Cached briefly: the
    session watcher asks every second."""
    global _cache
    import time
    if not pid:
        return None
    now = time.monotonic()
    if now - _cache[0] >= max_age:
        panes = running_pids()
        tabs = {panes[t.panes[0]]: t for t in read_layout()[1] if t.panes[0] in panes}
        _cache = (now, tabs, _parents())
    _, tabs, parents = _cache
    for _ in range(8):                   # pane -> shell -> claude is two hops
        if pid in tabs:
            return tabs[pid]
        pid = parents.get(pid)
        if not pid or pid == 1:
            return None
    return None


def _as(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _clean(s: str) -> str:
    """One line of printable text: a newline typed into a field is an Enter."""
    return re.sub(r"[\x00-\x1f\x7f]", " ", s).strip()


def _palette(command_name: str) -> str:
    return (f'    keystroke "p" using {{control down, shift down}}\n'
            f'    delay 0.4\n'
            f'    keystroke "{_as(command_name)}"\n'
            f'    delay 0.4\n'
            f'    key code 36\n'
            f'    delay 0.5\n')


def open_tab_script(command: str, workspace: str | None = None,
                    title: str | None = None, new_workspace: str | None = None) -> str:
    # ponytail: fixed delays; if a slow machine drops keystrokes, raise them.
    steps = ""
    if new_workspace:
        # Ctrl+Shift+N makes a workspace with one tab and focuses its name field.
        steps += (f'    keystroke "n" using {{control down, shift down}}\n'
                  f'    delay 0.8\n'
                  f'    keystroke "{_as(_clean(new_workspace))}"\n'
                  f'    key code 36\n'
                  f'    delay 0.6\n')
    else:
        if workspace:
            steps += _palette(_clean(workspace))   # jumps to that workspace
        steps += (f'    keystroke "t" using {{control down, shift down}}\n'
                  f'    delay 0.8\n')
    if title:
        steps += (_palette("Rename tab")
                  + '    repeat 80 times\n        key code 51\n    end repeat\n'
                  + f'    keystroke "{_as(_clean(title))}"\n'
                  + '    key code 36\n    delay 0.4\n')
    return (f'tell application id "{BUNDLE_ID}" to activate\n'
            f'delay 0.4\n'
            f'tell application "System Events"\n'
            f'{steps}'
            f'    keystroke "{_as(_clean(command))}"\n'
            f'    key code 36\n'
            f'end tell\n')


async def open_tab(command: str, workspace: str | None = None, title: str | None = None,
                   new_workspace: str | None = None) -> str | None:
    """Open a new tab in the running PuggyTerm (in `workspace`, or in a new
    workspace named `new_workspace`), name it `title`, and type `command`.
    None on success, otherwise a short reason."""
    if not installed():
        return "PuggyTerm isn't installed"
    before = {p for t in read_layout()[1] for p in t.panes}
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", open_tab_script(command, workspace, title, new_workspace),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=20)
    except asyncio.TimeoutError:
        proc.kill()
        return "PuggyTerm didn't respond"
    if proc.returncode:
        msg = err.decode("utf-8", "replace").lower()
        if "not allowed" in msg or "assistive" in msg or "1002" in msg:
            return "I don't have Accessibility permission"
        return "the keystrokes didn't go through"
    # Keystrokes report nothing back; the layout file is the receipt.
    want = _clean(new_workspace or workspace or "")
    for _ in range(10):
        await asyncio.sleep(0.5)
        new = [t for t in read_layout()[1] if not set(t.panes) & before]
        if new:
            if want and new[-1].workspace != want:
                return f"the tab opened, but in {new[-1].workspace or 'another workspace'}"
            return None
    return "no new tab appeared"
