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


def _as(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def open_tab_script(command: str, workspace: str | None = None) -> str:
    # ponytail: fixed delays; if a slow machine drops keystrokes, raise them.
    ws = ""
    if workspace:
        ws = (f'    keystroke "p" using {{control down, shift down}}\n'
              f'    delay 0.4\n'
              f'    keystroke "{_as(workspace)}"\n'
              f'    delay 0.4\n'
              f'    key code 36\n'
              f'    delay 0.5\n')
    return (f'tell application id "{BUNDLE_ID}" to activate\n'
            f'delay 0.4\n'
            f'tell application "System Events"\n'
            f'{ws}'
            f'    keystroke "t" using {{control down, shift down}}\n'
            f'    delay 0.8\n'
            f'    keystroke "{_as(command)}"\n'
            f'    key code 36\n'
            f'end tell\n')


async def open_tab(command: str, workspace: str | None = None) -> str | None:
    """Open a new tab in the running PuggyTerm and type `command` into it.
    None on success, otherwise a short reason."""
    if not installed():
        return "PuggyTerm isn't installed"
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", open_tab_script(command, workspace),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=15)
    except asyncio.TimeoutError:
        proc.kill()
        return "PuggyTerm didn't respond"
    if proc.returncode:
        msg = err.decode("utf-8", "replace").lower()
        if "not allowed" in msg or "assistive" in msg or "1002" in msg:
            return "I don't have Accessibility permission"
        return "the keystrokes didn't go through"
    return None

