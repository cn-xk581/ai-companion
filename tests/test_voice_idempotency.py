"""TTS 幂等：同一用户同一段文本并发只允许一个请求。"""
from __future__ import annotations

import asyncio
import tempfile
from types import SimpleNamespace

import pytest

from app.services.voice_service import SpeechBusyError, VoiceService
from app.storage.object_store import LocalStorage
from app.storage.redis_client import InMemoryCache
from app.storage.voice_store import InMemoryVoiceStore
from app.tts.provider import TTSAudio, TTSProvider, VoiceConfig


class _SlowProvider(TTSProvider):
    def __init__(self) -> None:
        self.calls = 0

    async def synthesize(self, text: str, voice: VoiceConfig) -> TTSAudio:
        self.calls += 1
        await asyncio.sleep(0.25)
        return TTSAudio(data=b"ID3" + b"0" * 32, duration_ms=1200, size_bytes=35)


def _service(provider: TTSProvider):
    settings = SimpleNamespace(
        tts_provider="mock",
        tts_model="MiniMax/speech-02-hd",
        tts_default_voice="female-shaonv",
        tts_max_chars=300,
    )
    tmp = tempfile.mkdtemp(prefix="tts-idem-")
    ctx = SimpleNamespace(settings=settings, cache=InMemoryCache())
    service = VoiceService(
        ctx,
        InMemoryVoiceStore(),
        provider,
        LocalStorage(tmp),
        SimpleNamespace(require_owned=lambda *a, **k: None),
    )
    return service


def test_concurrent_same_speech_rejected():
    async def run():
        provider = _SlowProvider()
        service = _service(provider)

        async def call():
            try:
                return await service.synthesize(text="同一段话", user_id=1, session_id="s1")
            except SpeechBusyError as exc:
                return exc

        results = await asyncio.gather(call(), call())
        busy = [r for r in results if isinstance(r, SpeechBusyError)]
        ok = [r for r in results if isinstance(r, dict)]
        assert len(busy) == 1
        assert len(ok) == 1
        assert provider.calls == 1
        assert ok[0]["url"].endswith(".mp3")

        # 锁释放后，同一段文本走缓存，不再调 provider
        again = await service.synthesize(text="同一段话", user_id=1, session_id="s1")
        assert again["cached"] is True
        assert provider.calls == 1

    asyncio.run(run())
