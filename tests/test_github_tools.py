import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.mark.asyncio
async def test_reads_run_gh_as_an_argument_list_in_the_project(monkeypatch):
    import server, gh_lookup
    calls = []

    async def fake_gh(argv, timeout, cwd=None):
        calls.append((argv, cwd))
        return 0, '[{"number": 7, "title": "Fix login"}]', ""

    monkeypatch.setattr(gh_lookup, "_run_gh", fake_gh)
    monkeypatch.setattr(server, "_resolve_project_or_explain", lambda r: ("cc", "/x/cc", None))
    out = await server.tool_github_read({"what": "pr_view", "project": "cc", "number": 7})
    assert calls[0][0][:3] == ["pr", "view", "7"] and calls[0][1] == "/x/cc"
    assert "Fix login" in out and "untrusted" in out
    assert "github_read" in server.TAINTING_TOOLS


@pytest.mark.asyncio
async def test_acts_are_closed_and_gated(monkeypatch):
    import server, gh_lookup
    calls = []

    async def fake_gh(argv, timeout, cwd=None):
        calls.append(argv)
        return 0, "", ""

    monkeypatch.setattr(gh_lookup, "_run_gh", fake_gh)
    monkeypatch.setattr(server, "_resolve_project_or_explain", lambda r: ("cc", "/x/cc", None))
    assert "Merged pull request 9" in await server.tool_github_act(
        {"action": "merge", "project": "cc", "number": 9})
    assert calls[-1] == ["pr", "merge", "9", "--squash"]
    assert "I can" in await server.tool_github_act({"action": "close", "project": "cc", "number": 9})
    assert "Which number" in await server.tool_github_act({"action": "merge", "project": "cc", "number": "9; rm"})
    assert "github_act" in server.ACTING_TOOLS
