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
