"""
tts.py — ElevenLabs synthesis, one request per sentence chunk.

The response is streamed so time-to-first-byte can be measured; the chunk is
returned whole because the browser decodes one complete MP3 per chunk.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

import httpx

log = logging.getLogger("jarvis.tts")

ELEVENLABS_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream"
# CBR 128 kbps — speech.mp3_seconds reads duration off the first frame header.
OUTPUT_FORMAT = "mp3_44100_128"
DEFAULT_MODEL_ID = "eleven_flash_v2_5"


@dataclass
class SynthResult:
    audio: bytes
    first_byte_sec: float
    total_sec: float


async def synthesize_chunk(text: str, *, api_key: str, voice_id: str,
                           client: Optional[httpx.AsyncClient] = None,
                           model_id: str = DEFAULT_MODEL_ID, timeout: float = 15.0) -> Optional[SynthResult]:
    text = (text or "").strip()
    if not text or not api_key or not voice_id:
        return None
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    t0 = time.monotonic()
    first: Optional[float] = None
    buf = bytearray()
    try:
        async with client.stream(
            "POST", ELEVENLABS_TTS_URL.format(voice_id=voice_id),
            params={"output_format": OUTPUT_FORMAT},
            headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
            json={"text": text, "model_id": model_id},
            timeout=timeout,
        ) as resp:
            if resp.status_code != 200:
                body = (await resp.aread())[:200]
                log.error(f"TTS {resp.status_code} for {text[:40]!r}: {body!r}")
                return None
            async for part in resp.aiter_bytes():
                if first is None:
                    first = time.monotonic() - t0
                buf.extend(part)
    except (httpx.HTTPError, OSError) as e:
        log.error(f"TTS error: {e}")
        return None
    finally:
        if own:
            try:
                await client.aclose()
            except Exception as e:      # never turn a clean None into an exception
                log.debug(f"TTS client close failed: {e}")
    if not buf:
        return None
    return SynthResult(bytes(buf), first if first is not None else 0.0, time.monotonic() - t0)


ELEVENLABS_API = "https://api.elevenlabs.io/v1"


@dataclass
class VoiceUsage:
    today: Optional[int]          # characters since local midnight; None if the key can't read stats
    used: int                     # characters this billing period
    limit: int                    # the period's character quota
    resets_at: Optional[float]    # unix time the period resets


async def usage_today(*, api_key: str, client: Optional[httpx.AsyncClient] = None,
                      now: Optional[float] = None, timeout: float = 10.0) -> Optional[VoiceUsage]:
    """Characters used today and the billing period's quota. Read-only.

    The period figures come from /user/subscription; today's from
    /usage/character-stats (daily buckets). A key restricted to text-to-speech
    can be refused either: today's figure then comes back None, and a refused
    subscription read returns None altogether.
    """
    if not api_key:
        return None
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    headers = {"xi-api-key": api_key}
    try:
        r = await client.get(f"{ELEVENLABS_API}/user/subscription", headers=headers, timeout=timeout)
        if r.status_code != 200:
            log.warning(f"elevenlabs subscription read: HTTP {r.status_code}")
            return None
        sub = r.json()
        now = time.time() if now is None else now
        midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        today: Optional[int] = None
        r = await client.get(f"{ELEVENLABS_API}/usage/character-stats", headers=headers,
                             params={"start_unix": int(midnight * 1000), "end_unix": int(now * 1000)},
                             timeout=timeout)
        if r.status_code == 200:
            usage = (r.json().get("usage") or {})
            today = int(sum(sum(v) for v in usage.values() if isinstance(v, list)))
        else:
            log.warning(f"elevenlabs character-stats read: HTTP {r.status_code}")
        reset = sub.get("next_character_count_reset_unix")
        return VoiceUsage(today=today, used=int(sub.get("character_count") or 0),
                          limit=int(sub.get("character_limit") or 0),
                          resets_at=float(reset) if reset else None)
    except (httpx.HTTPError, OSError, ValueError, TypeError) as e:
        log.warning(f"elevenlabs usage read failed: {e}")
        return None
    finally:
        if own:
            try:
                await client.aclose()
            except Exception:
                pass
