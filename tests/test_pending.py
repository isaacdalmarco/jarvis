import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import pending
import slack_watch


def test_items_are_added_once_and_resolved():
    a = pending.add("slack", "slack:C1:1.0", "New message from Ana in ops", text="hi")
    assert a and pending.add("slack", "slack:C1:1.0", "dup") is None
    b = pending.add("note", "note:1", "call the bank")
    assert [i.id for i in pending.items()] == [a.id, b.id]
    assert pending.mark_read(a.id) and not pending.mark_read(a.id)
    assert [i.summary for i in pending.items()] == ["call the bank"]
    assert [i.status for i in pending.items(None)] == ["read", "pending"]
    # the same key can be raised again once the first one was read
    assert pending.add("slack", "slack:C1:1.0", "again")


def test_info_only_entries_are_logged_already_read():
    pending.add("session_finished", "finished:s1:1", "The last task in X is done",
                status=pending.READ)
    assert pending.items() == [] and pending.items(None)[0].status == "read"


def test_only_newer_direct_mentions_by_others_are_kept():
    me = "U1"
    body = {"messages": {"matches": [
        {"ts": "5.0", "user": "U2", "text": "<@U1> can you look?", "channel": {"id": "C1", "name": "ops"}},
        {"ts": "4.0", "user": "U1", "text": "<@U1> note to self", "channel": {"id": "C1", "name": "ops"}},
        {"ts": "3.0", "user": "U3", "text": "<!subteam^S1> engineering", "channel": {"id": "C2", "name": "eng"}},
        {"ts": "1.0", "user": "U2", "text": "<@U1> old", "channel": {"id": "C1", "name": "ops"}},
        {"ts": "6.0", "user": "U2", "text": "ping", "channel": {"id": "D1", "is_im": True}},
        {"ts": "6.0", "user": "U2", "text": "ping", "channel": {"id": "D1", "is_im": True}},
    ]}}
    found = slack_watch.parse_matches(body, me, after=2.0, names={"U2": "Ana"})
    assert [(m.ts, m.author, m.channel) for m in found] == [
        ("5.0", "Ana", "ops"), ("6.0", "Ana", "a direct message")]


def test_pending_tool_drops_sessions_that_no_longer_wait(monkeypatch):
    import server
    pending.add("session_needs", "session:s1", "hammer is waiting on input, sir.",
                ref={"session_id": "s1"})
    pending.add("slack", "slack:C1:9.0", "New message from Ana in ops", text="<@U1> ship it?")
    monkeypatch.setattr(server, "_session_still_needs_you", lambda sid: False)
    out = server.tool_pending_items({})
    assert "Ana" in out and "ship it" in out and "hammer" not in out
    assert [i.kind for i in pending.items()] == ["slack"]
    assert "read: hammer" in server.tool_pending_items({"history": True})


def test_thread_root_comes_from_the_permalink_or_the_message_itself():
    assert slack_watch.thread_root({"ts": "9.0", "permalink":
        "https://x.slack.com/archives/C1/p9?thread_ts=5.000100&cid=C1"}) == "5.000100"
    assert slack_watch.thread_root({"ts": "9.0", "permalink": "https://x.slack.com/archives/C1/p9"}) == "9.0"


import pytest


@pytest.mark.asyncio
async def test_new_replies_in_his_threads_are_reported_once(monkeypatch):
    import time as _t
    now = _t.time()
    calls = []

    async def fake_call(self, client, method, **params):
        calls.append(method)
        if method == "search.messages" and params["query"].startswith("from:"):
            return {"messages": {"matches": [{"ts": f"{now - 60:.6f}", "user": "U1",
                    "channel": {"id": "C1", "name": "ops"},
                    "permalink": f"https://x/archives/C1/p1?thread_ts={now - 600:.6f}"}]}}
        if method == "search.messages":
            return {"messages": {"matches": []}}
        if method == "conversations.replies":
            return {"messages": [
                {"ts": params["ts"], "user": "U2", "text": "root"},
                {"ts": f"{now - 5:.6f}", "user": "U2", "text": "any news?"},
                {"ts": f"{now - 6:.6f}", "user": "U1", "text": "mine, before the new reply"}]}
        if method == "users.info":
            return {"user": {"profile": {"display_name": "Ana"}}}
        raise AssertionError(method)

    monkeypatch.setattr(slack_watch.SlackWatcher, "_call", fake_call)
    slack_watch._save_seen(now - 30)
    w = slack_watch.SlackWatcher("t", None)
    w.me = "U1"
    found = await w.poll_once(None)
    assert [(m.author, m.channel, m.thread, m.text) for m in found] == [("Ana", "ops", True, "any news?")]
    assert await w.poll_once(None) == []          # not again next minute


def _m(ts, conv="C1:", text="hi", author="Ana"):
    return slack_watch.Mention(ts=ts, channel_id=conv.split(":")[0], channel="ops",
                               author=author, text=text, permalink="", conv=conv)


def test_answered_conversations_are_dropped_and_the_rest_folded():
    found = [_m("10.0", "C1:", "a"), _m("11.0", "C1:", "b"),        # two in one conversation
             _m("12.0", "C2:5.0", "c"),                              # he replied after this one
             _m("13.0", "D1:", "d")]
    out = slack_watch.collapse(found, my_last={"C2:5.0": 12.5})
    assert [(m.conv, m.count, m.text) for m in out] == [("C1:", 2, "a\nb"), ("D1:", 1, "d")]


@pytest.mark.asyncio
async def test_one_conversation_is_offered_at_most_once_a_minute(monkeypatch):
    import server
    said = []

    class Speech:
        async def say(self, line, priority=None):
            said.append(line)

    monkeypatch.setattr(server, "speech", Speech())
    monkeypatch.setattr(server, "_slack_spoken_at", {})
    async def no_notify(*a): pass
    monkeypatch.setattr(server, "_notify_needs_you", no_notify)
    await server._on_slack_mention(_m("10.0", "C1:"))
    await server._on_slack_mention(_m("20.0", "C1:"))
    await server._on_slack_mention(_m("21.0", "C2:"))
    assert len(said) == 2                       # C1 once, C2 once
    assert len(pending.items()) == 3            # all of them still on the list


@pytest.mark.asyncio
async def test_his_own_reply_marks_earlier_messages_read():
    import server
    pending.add("slack", "slack:C1:10.0", "New message", ref={"conv": "C1:", "ts": 10.0})
    pending.add("slack", "slack:C1:30.0", "Newer", ref={"conv": "C1:", "ts": 30.0})
    await server._on_slack_answered("C1:", 20.0)
    assert [i.summary for i in pending.items()] == ["Newer"]


def test_list_is_newest_ten_and_one_item_reads_whole():
    import server, pending
    for n in range(15):
        pending.add("slack", f"k{n}", f"msg {n}", text=f"body {n} " + "x" * 300)
    out = server.tool_pending_items({})
    assert "msg 14" in out and "msg 5" in out and "msg 4" not in out
    assert "newest 10 of 15" in out
    last = pending.items()[-1]
    full = server.tool_pending_items({"id": last.id})
    assert "body 14" in full and "x" * 300 in full
