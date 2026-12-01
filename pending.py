"""
pending.py — the log of everything JARVIS noticed for the user, each entry
"pending" or "read".

Pending means it needs him: a Slack DM or mention, a session waiting on him,
a session that finished with a decision to make, work that failed. It turns
"read" once JARVIS has given him the details, or straight away when nothing
was needed (a session finished, work succeeded). Nothing is deleted except
the oldest read entries, past LOG_MAX.

One JSON file beside the brain's memory. An offer is logged before it is
spoken, so one he was too busy to answer is already kept as pending.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import data_paths

PENDING, READ = "pending", "read"
LOG_MAX = 500


@dataclass
class Item:
    id: int
    kind: str            # slack | session_needs | session_finished | run | note
    key: str             # dedupe key among PENDING entries
    summary: str         # one spoken line, already walled by the caller
    text: str = ""       # the full content (foreign: read back inside a wrapper)
    ref: dict = field(default_factory=dict)
    created: float = 0.0
    status: str = PENDING
    read_at: float | None = None


def _path() -> Path:
    return data_paths.brain_home() / "pending.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {"next_id": 1, "items": []}


def _save(state: dict) -> None:
    read = [i for i in state["items"] if i.get("status", PENDING) == READ]
    if len(state["items"]) > LOG_MAX and read:
        drop = {i["id"] for i in read[:len(state["items"]) - LOG_MAX]}
        state["items"] = [i for i in state["items"] if i["id"] not in drop]
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(p)


def items(status: str | None = PENDING) -> list[Item]:
    """Entries, oldest first; `status=None` for the whole log."""
    out = [Item(**i) for i in _load()["items"]]
    return out if status is None else [i for i in out if i.status == status]


def add(kind: str, key: str, summary: str, text: str = "", ref: dict | None = None,
        status: str = PENDING) -> Item | None:
    """Log an entry. None when an entry with this key is already PENDING."""
    state = _load()
    if any(i["key"] == key and i.get("status", PENDING) == PENDING for i in state["items"]):
        return None
    now = time.time()
    item = Item(state["next_id"], kind, key, summary, text, ref or {}, now, status,
                now if status == READ else None)
    state["next_id"] += 1
    state["items"].append(asdict(item))
    _save(state)
    return item


def _mark(match) -> bool:
    state = _load()
    hit = False
    for i in state["items"]:
        if match(i) and i.get("status", PENDING) == PENDING:
            i["status"], i["read_at"], hit = READ, time.time(), True
    if hit:
        _save(state)
    return hit


def mark_read(item_id: int) -> bool:
    return _mark(lambda i: i["id"] == item_id)


def mark_read_key(key: str) -> bool:
    return _mark(lambda i: i["key"] == key)
