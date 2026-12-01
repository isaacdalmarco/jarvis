"""
pending.py — the user's pending list: things JARVIS raised that still need a
decision (a Slack mention, a session waiting on him, a session that finished
with something to decide), plus anything he asked to be reminded of.

One JSON file beside the brain's memory. Every item is ADDED the moment it is
raised; answering it (or saying "done") removes it, so an offer he was too
busy to answer is already on the list.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import data_paths


@dataclass
class Item:
    id: int
    kind: str            # "slack" | "session_needs" | "session_finished" | "note"
    key: str             # dedupe key, e.g. "slack:C123:1700000.1" or "session:<id>"
    summary: str         # one spoken line, already walled by the caller
    text: str = ""       # the full content (foreign: read back inside a wrapper)
    ref: dict = field(default_factory=dict)
    created: float = 0.0


def _path() -> Path:
    return data_paths.brain_home() / "pending.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {"next_id": 1, "items": []}


def _save(state: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(p)


def items() -> list[Item]:
    return [Item(**i) for i in _load()["items"]]


def add(kind: str, key: str, summary: str, text: str = "", ref: dict | None = None) -> Item | None:
    """The new item, or None if one with this key is already pending."""
    state = _load()
    if any(i["key"] == key for i in state["items"]):
        return None
    item = Item(state["next_id"], kind, key, summary, text, ref or {}, time.time())
    state["next_id"] += 1
    state["items"].append(asdict(item))
    _save(state)
    return item


def resolve(item_id: int) -> bool:
    state = _load()
    kept = [i for i in state["items"] if i["id"] != item_id]
    if len(kept) == len(state["items"]):
        return False
    state["items"] = kept
    _save(state)
    return True


def resolve_key(key: str) -> bool:
    state = _load()
    kept = [i for i in state["items"] if i["key"] != key]
    changed = len(kept) != len(state["items"])
    if changed:
        state["items"] = kept
        _save(state)
    return changed
