import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_sends_elevenlabs_request_and_assembles_stream():
    import tts
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("xi-api-key")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"ID3" + b"\x00" * 100)

    async with _client(handler) as c:
        r = await tts.synthesize_chunk("Good evening, sir.", api_key="k", voice_id="v", client=c)
    assert seen["url"] == "https://api.elevenlabs.io/v1/text-to-speech/v/stream?output_format=mp3_44100_128"
    assert seen["auth"] == "k"
    assert seen["body"] == {"text": "Good evening, sir.", "model_id": tts.DEFAULT_MODEL_ID}
    assert r is not None and r.audio.startswith(b"ID3") and len(r.audio) == 103
    assert r.first_byte_sec >= 0 and r.total_sec >= r.first_byte_sec


@pytest.mark.asyncio
async def test_non_200_returns_none():
    import tts
    async with _client(lambda req: httpx.Response(401, content=b"nope")) as c:
        assert await tts.synthesize_chunk("x", api_key="k", voice_id="v", client=c) is None


@pytest.mark.asyncio
async def test_transport_error_returns_none():
    import tts

    def boom(request):
        raise httpx.ConnectError("down")

    async with _client(boom) as c:
        assert await tts.synthesize_chunk("x", api_key="k", voice_id="v", client=c) is None


@pytest.mark.asyncio
async def test_empty_text_or_missing_key_short_circuits():
    import tts
    calls = []

    async with _client(lambda req: calls.append(1) or httpx.Response(200, content=b"x")) as c:
        assert await tts.synthesize_chunk("   ", api_key="k", voice_id="v", client=c) is None
        assert await tts.synthesize_chunk("hi", api_key="", voice_id="v", client=c) is None
    assert calls == []


def _usage_client(stats_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.headers.get("xi-api-key") == "k"
        if request.url.path.endswith("/user/subscription"):
            return httpx.Response(200, json={"character_count": 41000, "character_limit": 100000,
                                             "next_character_count_reset_unix": 1798000000})
        if request.url.path.endswith("/usage/character-stats"):
            assert int(request.url.params["start_unix"]) < int(request.url.params["end_unix"])
            if stats_status != 200:
                return httpx.Response(stats_status, json={"detail": "missing_permissions"})
            return httpx.Response(200, json={"time": [1, 2], "usage": {"All": [1200, 340]}})
        return httpx.Response(404)
    return _client(handler)


@pytest.mark.asyncio
async def test_usage_today_reads_the_day_and_the_period():
    import tts
    async with _usage_client() as c:
        u = await tts.usage_today(api_key="k", client=c)
    assert (u.today, u.used, u.limit, u.resets_at) == (1540, 41000, 100000, 1798000000.0)


@pytest.mark.asyncio
async def test_a_key_that_cannot_read_stats_still_reports_the_period():
    import tts
    async with _usage_client(stats_status=401) as c:
        u = await tts.usage_today(api_key="k", client=c)
    assert u.today is None and u.used == 41000


@pytest.mark.asyncio
async def test_a_refused_subscription_read_is_none():
    import tts
    async with _client(lambda req: httpx.Response(401)) as c:
        assert await tts.usage_today(api_key="k", client=c) is None


@pytest.mark.asyncio
async def test_the_tool_says_today_and_what_is_left(monkeypatch):
    import server, tts
    monkeypatch.setattr(server, "ELEVENLABS_API_KEY", "k")

    async def fake(**kw):
        return tts.VoiceUsage(today=1540, used=41000, limit=100000, resets_at=None)

    monkeypatch.setattr(tts, "usage_today", fake)
    monkeypatch.setattr(server, "_get_usage_for_period",
                        lambda secs: {"tts_chars": 1500, "tts_calls": 12})
    out = await server.tool_voice_usage({})
    assert out == ("I've sent 1,500 characters in 12 requests today, by my own count. "
                   "ElevenLabs says: 1,540 characters today; 41,000 of 100,000 this period, 59,000 left.")
    assert "voice_usage" not in server.ACTING_TOOLS and "voice_usage" in server.TAINT_EXEMPT_TOOLS



@pytest.mark.asyncio
async def test_each_voice_request_logs_its_characters(monkeypatch, tmp_path):
    import server, tts
    monkeypatch.setattr(server, "_USAGE_FILE", tmp_path / "usage_log.jsonl")

    async def fake_synth(text, **kw):
        return tts.SynthResult(b"ID3", 0.1, 0.2)

    monkeypatch.setattr(tts, "synthesize_chunk", fake_synth)
    await server._synth_for_speech("Good evening, sir.")
    await server._synth_for_speech("All done.")
    totals = server._get_usage_for_period(None)
    assert (totals["tts_calls"], totals["tts_chars"]) == (2, 27)


@pytest.mark.asyncio
async def test_the_local_count_is_said_even_when_the_key_cannot_read_usage(monkeypatch):
    import server, tts
    monkeypatch.setattr(server, "ELEVENLABS_API_KEY", "k")
    monkeypatch.setattr(server, "_get_usage_for_period",
                        lambda secs: {"tts_chars": 900, "tts_calls": 4})

    async def refused(**kw):
        return None

    monkeypatch.setattr(tts, "usage_today", refused)
    out = await server.tool_voice_usage({})
    assert out.startswith("I've sent 900 characters in 4 requests today")
