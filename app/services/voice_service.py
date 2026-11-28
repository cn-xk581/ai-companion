"""语音合成服务：音色配置 + 缓存 + 对象存储。"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from app.storage.voice_store import SpeechCacheRecord, VoiceRecord, VoiceStore
from app.tts.provider import TTSProvider, TTSUnavailable, VoiceConfig

logger = logging.getLogger(__name__)

# 平台内置 5 个基础音色（MiniMax 系统音色 ID）
AVAILABLE_VOICES = [
    {"id": "female-shaonv", "name": "少女", "gender": "female"},
    {"id": "female-yujie", "name": "御姐", "gender": "female"},
    {"id": "female-tianmei", "name": "甜美", "gender": "female"},
    {"id": "male-qn-qingse", "name": "青涩青年", "gender": "male"},
    {"id": "male-qn-jingying", "name": "精英青年", "gender": "male"},
]
DEFAULT_PARAMS = {"speed": 1.0, "vol": 1.0, "pitch": 0, "emotion": ""}


class SpeechBusyError(RuntimeError):
    """同一段语音正在合成，拒绝重复请求。"""


class VoiceService:
    def __init__(self, ctx, store: VoiceStore, provider: TTSProvider | None, storage, character_service) -> None:
        self.ctx = ctx
        self.store = store
        self.provider = provider
        self.storage = storage
        self.characters = character_service

    async def get_voice(self, character_id: int) -> VoiceRecord:
        record = await self.store.get_voice(character_id)
        return record or VoiceRecord(
            character_id=character_id,
            provider=self.ctx.settings.tts_provider,
            model=self.ctx.settings.tts_model,
            base_voice_id=self.ctx.settings.tts_default_voice,
            params=dict(DEFAULT_PARAMS),
        )

    async def update_voice(
        self, user_id: int, character_id: int, *, base_voice_id: str, params: dict[str, Any] | None = None
    ) -> VoiceRecord:
        await self.characters.require_owned(user_id, character_id)
        if not any(v["id"] == base_voice_id for v in AVAILABLE_VOICES):
            raise ValueError("不支持的基础音色")
        merged = dict(DEFAULT_PARAMS)
        for key in ("speed", "vol", "pitch", "emotion"):
            if params and key in params:
                merged[key] = params[key]
        merged["speed"] = max(0.5, min(2.0, float(merged["speed"])))
        merged["vol"] = max(0.1, min(2.0, float(merged["vol"])))
        merged["pitch"] = max(-12, min(12, int(merged["pitch"])))
        record = VoiceRecord(
            character_id=character_id,
            provider=self.ctx.settings.tts_provider,
            model=self.ctx.settings.tts_model,
            base_voice_id=base_voice_id,
            params=merged,
        )
        return await self.store.upsert_voice(record)

    async def synthesize(
        self,
        *,
        text: str,
        user_id: int,
        session_id: str = "",
        character_id: int = 0,
        voice_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean = " ".join((text or "").split())
        if not clean:
            raise ValueError("文本为空")
        if len(clean) > self.ctx.settings.tts_max_chars:
            clean = clean[: self.ctx.settings.tts_max_chars]
        if self.provider is None:
            raise TTSUnavailable("语音合成未配置（TTS_API_KEY / TTS_BASE_URL）")

        if character_id:
            record = await self.get_voice(character_id)
        else:
            record = VoiceRecord(
                character_id=0,
                provider=self.ctx.settings.tts_provider,
                model=self.ctx.settings.tts_model,
                base_voice_id=voice_id or self.ctx.settings.tts_default_voice,
                params=dict(params or DEFAULT_PARAMS),
            )
        if voice_id:
            record.base_voice_id = voice_id

        key_src = json.dumps(
            {
                "p": record.provider,
                "m": record.model,
                "v": record.base_voice_id,
                "x": record.params,
                "t": clean,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        cache_key = hashlib.sha256(key_src.encode("utf-8")).hexdigest()
        cached = await self.store.get_cache(cache_key)
        if cached is not None:
            return {"url": cached.audio_url, "cached": True, "duration_ms": cached.duration_ms}

        lock_key = f"tts:inflight:{user_id}:{session_id}:{cache_key}"
        acquired = await self.ctx.cache.set_nx(lock_key, "1", ttl=45)
        if not acquired:
            raise SpeechBusyError("这段语音正在生成，请稍候")
        try:
            result = await self.provider.synthesize(clean, VoiceConfig(
                provider=record.provider,
                model=record.model,
                base_voice_id=record.base_voice_id,
                params=record.params,
            ))
        finally:
            await self.ctx.cache.delete(lock_key)
        namespace = f"voices/{character_id or 'preset'}"
        url = await self.storage.put(f"{namespace}/{cache_key}.mp3", result.data, "audio/mpeg")
        duration_ms = int(result.duration_ms or 0)
        await self.store.save_cache(
            SpeechCacheRecord(
                cache_key=cache_key,
                character_id=character_id,
                audio_url=url,
                duration_ms=duration_ms,
                size_bytes=int(result.size_bytes or len(result.data)),
            )
        )
        return {"url": url, "cached": False, "duration_ms": duration_ms}


__all__ = ["VoiceService", "AVAILABLE_VOICES", "DEFAULT_PARAMS", "SpeechBusyError"]
