"""
slack_watch.py — polls Slack once a minute for direct messages to the user
and messages that @-mention him himself (his own <@U…>, so @engineering and
@here do not count).

Uses a Slack USER token (SLACK_USER_TOKEN, scopes search:read and users:read)
with the Web API directly: the brain's Slack MCP is for when he asks, and a
model turn every minute just to look would cost far more than one HTTP call.
"""
from __future__ import annotations

import asyncio
import json
import logging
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
            text=m.get("text") or "", permalink=m.get("permalink") or ""))
    seen, unique = set(), []
    for x in sorted(out, key=lambda x: float(x.ts)):
        if (x.channel_id, x.ts) not in seen:
            seen.add((x.channel_id, x.ts))
            unique.append(x)
    return unique


class SlackWatcher:
    def __init__(self, token: str, on_mention: Callable[[Mention], Awaitable[None]],
                 interval: float = 60.0):
        self.token, self.on_mention, self.interval = token, on_mention, interval
        self.me: Optional[str] = None
        self.names: dict[str, str] = {}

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
        body = {"messages": {"matches": matches}}
        newest = max((float(m.get("ts", 0)) for m in
                      (body.get("messages") or {}).get("matches") or []), default=0.0)
        if after is None:            # first run: start from now, don't replay history
            _save_seen(newest)
            return []
        for m in (body.get("messages") or {}).get("matches") or []:
            await self._name(client, m.get("user", ""))
        found = parse_matches(body, self.me, after, self.names)
        if found:
            _save_seen(float(found[-1].ts))
        return found

    async def run(self) -> None:
        async with httpx.AsyncClient() as client:
            while True:
                try:
                    for m in await self.poll_once(client):
                        await self.on_mention(m)
                except asyncio.CancelledError:
                    raise
                except Exception as e:      # a bad minute must not end the watch
                    log.warning("slack poll failed: %s", e)
                await asyncio.sleep(self.interval)
