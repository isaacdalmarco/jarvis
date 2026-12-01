"""The microphone stream asks for the browser's echo cancellation explicitly."""
from pathlib import Path

VOICE = Path(__file__).parent.parent / "frontend" / "src" / "voice.ts"


def test_get_user_media_requests_echo_cancellation_noise_suppression_and_agc():
    src = VOICE.read_text()
    block = src[src.index("export const MIC_CONSTRAINTS"):]
    block = block[:block.index("};")]
    for name in ("echoCancellation", "noiseSuppression", "autoGainControl"):
        assert f"{name}: true" in block, name
    assert "getUserMedia({ audio: true })" not in src
    assert src.count("getUserMedia(") == src.count("getUserMedia({ audio: MIC_CONSTRAINTS })")
