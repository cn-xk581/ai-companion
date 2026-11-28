"""TTS 抽象：MiniMax via 阿里云百炼（DashScope 原生接口）。"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DASHSCOPE_PATH = "/api/v1/services/aigc/multimodal-generation/generation"


class TTSUnavailable(RuntimeError):
    pass


@dataclass
class TTSAudio:
    data: bytes
    duration_ms: int = 0
    size_bytes: int = 0


@dataclass
class VoiceConfig:
    provider: str = "dashscope_minimax"
    model: str = "MiniMax/speech-02-hd"
    base_voice_id: str = "female-shaonv"
    language: str = "zh-CN"
    params: dict[str, Any] = field(default_factory=dict)


class TTSProvider:
    async def synthesize(self, text: str, voice: VoiceConfig) -> TTSAudio:  # pragma: no cover
        raise NotImplementedError


class MockTTSProvider(TTSProvider):
    """离线测试用：返回一段可识别但不可播放的假 mp3。"""

    async def synthesize(self, text: str, voice: VoiceConfig) -> TTSAudio:
        data = b"ID3\x04\x00\x00\x00\x00\x00\x00" + text.encode("utf-8")[:32]
        return TTSAudio(data=data, duration_ms=max(800, len(text) * 180), size_bytes=len(data))


class DashScopeMiniMaxTTS(TTSProvider):
    def __init__(self, base_url: str, api_key: str, timeout: int = 30) -> None:
        self._base = _normalize_base(base_url)
        self._key = api_key
        self._timeout = timeout

    async def synthesize(self, text: str, voice: VoiceConfig) -> TTSAudio:
        params = voice.params or {}
        payload = {
            "model": voice.model,
            "input": {
                "text": text,
                "voice_setting": {
                    "voice_id": voice.base_voice_id,
                    "speed": float(params.get("speed", 1.0)),
                    "vol": float(params.get("vol", 1.0)),
                    "pitch": int(params.get("pitch", 0)),
                },
                "audio_setting": {
                    "format": "mp3",
                    "sample_rate": 32000,
                    "bitrate": 128000,
                    "channel": 1,
                },
            },
        }
        if params.get("emotion"):
            payload["input"]["voice_setting"]["emotion"] = params["emotion"]
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(self._base + DASHSCOPE_PATH, json=payload, headers=headers)
        if resp.status_code != 200:
            raise TTSUnavailable(f"TTS HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        status = ((data.get("output") or {}).get("base_resp") or {}).get("status_code")
        if status not in (0, None):
            raise TTSUnavailable(f"TTS 业务错误 {status}")
        audio_hex = ((data.get("output") or {}).get("data") or {}).get("audio")
        if not audio_hex:
            raise TTSUnavailable("TTS 返回空音频")
        try:
            audio = bytes.fromhex(audio_hex)
        except ValueError as exc:
            raise TTSUnavailable("TTS 返回的音频不是合法 hex") from exc
        extra = (data.get("output") or {}).get("extra_info") or {}
        return TTSAudio(
            data=audio,
            duration_ms=int(extra.get("audio_length") or 0),
            size_bytes=int(extra.get("audio_size") or len(audio)),
        )


def _normalize_base(base_url: str) -> str:
    base = (base_url or "").rstrip("/")
    for suffix in ("/compatible-mode/v1", "/compatible-mode", "/v1"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return base


def create_tts_provider(settings) -> TTSProvider | None:
    if not settings.tts_enabled:
        return None
    provider = (settings.tts_provider or "dashscope_minimax").lower()
    if provider in ("mock", "test"):
        return MockTTSProvider()
    if not settings.tts_api_key or not settings.tts_base_url:
        logger.warning("[tts] 未配置 TTS_API_KEY / TTS_BASE_URL，语音功能不可用")
        return None
    if provider in ("dashscope_minimax", "dashscope", "minimax"):
        return DashScopeMiniMaxTTS(
            settings.tts_base_url, settings.tts_api_key, timeout=settings.tts_timeout_sec
        )
    raise RuntimeError(f"未知 TTS_PROVIDER：{settings.tts_provider}")


__all__ = [
    "VoiceConfig",
    "TTSProvider",
    "MockTTSProvider",
    "DashScopeMiniMaxTTS",
    "TTSUnavailable",
    "TTSAudio",
    "create_tts_provider",
]
