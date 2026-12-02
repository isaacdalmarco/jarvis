"""
slack_watch.py — polls Slack once a minute for direct messages to the user,
messages that @-mention him himself (his own <@U…>, so @engineering and
@here do not count), and new replies in threads he is part of (he wrote in
them, started them, or was mentioned in them in the last few days).

Uses a Slack USER token (SLACK_USER_TOKEN, scopes search:read, users:read,
and channels:history / groups:history / im:history / mpim:history for threads)
with the Web API directly: the brain's Slack MCP is for when he asks, and a
model turn every minute just to look would cost far more than one HTTP call.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from urllib.parse import parse_qs, urlparse
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

import httpx

import data_paths

log = logging.getLogger("jarvis.slack")

API = "https://slack.com/api/"


@dataclass
class Mention:
    ts: str
    channel_id: str
    channel: str         # name without '#', or "a direct message"
    author: str
    text: str
    permalink: str
    thread: bool = False   # a reply in one of his threads, not a mention or DM
    conv: str = ""         # the conversation: "<channel>:<thread root or ''>"
    count: int = 1         # messages folded into this one notification


def conv_key(channel_id: str, root: Optional[str]) -> str:
    return f"{channel_id}:{root or ''}"


def _permalink_thread(m: dict) -> Optional[str]:
    return (parse_qs(urlparse(m.get("permalink") or "").query).get("thread_ts") or [None])[0]


def collapse(found: list["Mention"], my_last: dict[str, float]) -> list["Mention"]:
    """Drop what he has already answered (he wrote in that conversation after
    it arrived), and fold several messages in one conversation into a single
    notification — the latest, carrying how many there were."""
    by_conv: dict[str, Mention] = {}
    for m in sorted(found, key=lambda x: float(x.ts)):
        if my_last.get(m.conv, 0.0) > float(m.ts):
            continue
        prev = by_conv.get(m.conv)
        if prev:
            m.count = prev.count + 1
            m.text = f"{prev.text}\n{m.text}"
        by_conv[m.conv] = m
    return sorted(by_conv.values(), key=lambda x: float(x.ts))


THREAD_DAYS = 3        # how far back a thread he was in still counts
THREADS_MAX = 15       # ponytail: one conversations.replies call each per minute; Slack allows ~50


def thread_root(m: dict) -> Optional[str]:
    """The thread a search match belongs to: its permalink's thread_ts, or
    its own ts (a top-level message is the root of any thread under it)."""
    q = parse_qs(urlparse(m.get("permalink") or "").query)
    return (q.get("thread_ts") or [None])[0] or m.get("ts")


def _seen_path():
    return data_paths.brain_home() / "slack_seen.json"


def _load_seen() -> Optional[float]:
    try:
        return float(json.loads(_seen_path().read_text())["last_ts"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save_seen(ts: float) -> None:
    p = _seen_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"last_ts": ts}))


def parse_matches(body: dict, me: str, after: float, names: dict[str, str]) -> list[Mention]:
    """Mentions newer than `after`, oldest first, not written by `me`."""
    out = []
    for m in (body.get("messages") or {}).get("matches") or []:
        try:
            ts = float(m.get("ts", 0))
        except (TypeError, ValueError):
            continue
        ch = m.get("channel") or {}
        is_dm = ch.get("is_im") or ch.get("is_mpim")
        if ts <= after or m.get("user") == me:
            continue
        if not is_dm and f"<@{me}>" not in (m.get("text") or ""):
            continue
        out.append(Mention(
            ts=m["ts"], channel_id=ch.get("id", ""),
            channel="a direct message" if is_dm else (ch.get("name") or "a channel"),
            author=names.get(m.get("user", ""), m.get("username") or "someone"),
            text=m.get("text") or "", permalink=m.get("permalink") or "",
            conv=conv_key(ch.get("id", ""), _permalink_thread(m))))
    seen, unique = set(), []
    for x in sorted(out, key=lambda x: float(x.ts)):
        if (x.channel_id, x.ts) not in seen:
            seen.add((x.channel_id, x.ts))
            unique.append(x)
    return unique


class SlackWatcher:
    def __init__(self, token: str, on_mention: Callable[[Mention], Awaitable[None]],
                 interval: float = 60.0,
                 on_answered: Optional[Callable[[str, float], Awaitable[None]]] = None):
        self.token, self.on_mention, self.interval = token, on_mention, interval
        self.on_answered = on_answered
        self.me: Optional[str] = None
        self.names: dict[str, str] = {}
        self.my_last: dict[str, float] = {}   # conversation -> when he last wrote in it

    async def _call(self, client: httpx.AsyncClient, method: str, **params) -> dict:
        r = await client.get(API + method, params=params,
                             headers={"Authorization": f"Bearer {self.token}"}, timeout=15)
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(f"{method}: {body.get('error')}")
        return body

    async def _name(self, client: httpx.AsyncClient, user: str) -> None:
        if user and user not in self.names:
            try:
                u = (await self._call(client, "users.info", user=user))["user"]
                p = u.get("profile") or {}
                self.names[user] = p.get("display_name") or u.get("real_name") or u.get("name") or "someone"
            except Exception:
                self.names[user] = "someone"

    async def poll_once(self, client: httpx.AsyncClient) -> list[Mention]:
        if self.me is None:
            self.me = (await self._call(client, "auth.test"))["user_id"]
        after = _load_seen()
        matches = []
        # ponytail: two searches a minute; `to:` is Slack's DM modifier. If
        # it ever stops matching DMs, switch to users.conversations(types=im).
        for query in (f"<@{self.me}>", f"to:<@{self.me}>"):
            got = await self._call(client, "search.messages", query=query,
                                   sort="timestamp", sort_dir="desc", count=20)
            matches += (got.get("messages") or {}).get("matches") or []
        # Threads he is in: ones he wrote in, plus ones he was mentioned in.
        mine = await self._call(client, "search.messages", query=f"from:<@{self.me}>",
                                sort="timestamp", sort_dir="desc", count=20)
        my_matches = (mine.get("messages") or {}).get("matches") or []
        self.my_last = {}
        for m in my_matches:
            ch = m.get("channel") or {}
            try:
                ts = float(m.get("ts", 0))
            except (TypeError, ValueError):
                continue
            k = conv_key(ch.get("id", ""), _permalink_thread(m))
            self.my_last[k] = max(self.my_last.get(k, 0.0), ts)
        involved = my_matches + list(matches)
        body = {"messages": {"matches": matches}}
        newest = max((float(m.get("ts", 0)) for m in
                      (body.get("messages") or {}).get("matches") or []), default=0.0)
        if after is None:            # first run: start from now, don't replay history
            _save_seen(newest)
            return []
        for m in (body.get("messages") or {}).get("matches") or []:
            await self._name(client, m.get("user", ""))
        found = parse_matches(body, self.me, after, self.names)
        found += await self._thread_replies(client, involved, after,
                                            {(m.channel_id, m.ts) for m in found})
        newest_seen = max((float(m.ts) for m in found), default=after)
        _save_seen(max(after, newest_seen))
        return collapse(found, self.my_last)

    async def _thread_replies(self, client, involved: list[dict], after: float,
                              already: set) -> list[Mention]:
        cutoff = time.time() - THREAD_DAYS * 86400
        threads: dict[tuple[str, str], str] = {}
        for m in involved:
            ch = m.get("channel") or {}
            root = thread_root(m)
            try:
                recent = float(m.get("ts", 0)) >= cutoff
            except (TypeError, ValueError):
                recent = False
            if ch.get("id") and root and recent and not (ch.get("is_im") or ch.get("is_mpim")):
                threads.setdefault((ch["id"], root), ch.get("name") or "a channel")
        out = []
        for (channel_id, root), name in list(threads.items())[:THREADS_MAX]:
            try:
                got = await self._call(client, "conversations.replies", channel=channel_id,
                                       ts=root, oldest=f"{after:.6f}", limit=50)
            except Exception as e:
                log.info("slack thread read skipped: %s", e)
                continue
            for r in got.get("messages") or []:
                try:
                    ts = float(r.get("ts", 0))
                except (TypeError, ValueError):
                    continue
                key = conv_key(channel_id, root)
                if r.get("user") == self.me:
                    self.my_last[key] = max(self.my_last.get(key, 0.0), ts)
                    continue
                if (ts <= after or r.get("ts") == root
                        or (channel_id, r.get("ts")) in already):
                    continue
                already.add((channel_id, r.get("ts")))
                await self._name(client, r.get("user", ""))
                out.append(Mention(ts=r["ts"], channel_id=channel_id, channel=name,
                                   author=self.names.get(r.get("user", ""), "someone"),
                                   text=r.get("text") or "", permalink="", thread=True,
                                   conv=key))
        return out

    async def run(self) -> None:
        async with httpx.AsyncClient() as client:
            while True:
                try:
                    for m in await self.poll_once(client):
                        await self.on_mention(m)
                    if self.on_answered:
                        for conv, ts in self.my_last.items():
                            await self.on_answered(conv, ts)
                except asyncio.CancelledError:
                    raise
                except Exception as e:      # a bad minute must not end the watch
                    log.warning("slack poll failed: %s", e)
                await asyncio.sleep(self.interval)
