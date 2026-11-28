"""音色与语音缓存存储（PostgreSQL + 内存）。"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import BigInteger, DateTime, Identity, Integer, SmallInteger, String, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON

from app.storage.postgres import Base, PostgresRepository

logger = logging.getLogger(__name__)


@dataclass
class VoiceRecord:
    character_id: int
    provider: str = "dashscope_minimax"
    model: str = "MiniMax/speech-02-hd"
    base_voice_id: str = "female-shaonv"
    language: str = "zh-CN"
    params: dict[str, Any] = field(default_factory=dict)
    sample_url: str = ""
    status: int = 1


@dataclass
class SpeechCacheRecord:
    cache_key: str
    character_id: int
    audio_url: str
    duration_ms: int = 0
    size_bytes: int = 0


class VoiceRow(Base):
    __tablename__ = "character_voices"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    character_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), default="dashscope_minimax")
    model: Mapped[str] = mapped_column(String(64), default="MiniMax/speech-02-hd")
    base_voice_id: Mapped[str] = mapped_column(String(64), default="female-shaonv")
    language: Mapped[str] = mapped_column(String(16), default="zh-CN")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    sample_url: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[int] = mapped_column(SmallInteger, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SpeechCacheRow(Base):
    __tablename__ = "speech_cache"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    cache_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    character_id: Mapped[int] = mapped_column(BigInteger, index=True)
    audio_url: Mapped[str] = mapped_column(String(512))
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class VoiceStore(ABC):
    @abstractmethod
    async def get_voice(self, character_id: int) -> VoiceRecord | None: ...

    @abstractmethod
    async def upsert_voice(self, record: VoiceRecord) -> VoiceRecord: ...

    @abstractmethod
    async def get_cache(self, cache_key: str) -> SpeechCacheRecord | None: ...

    @abstractmethod
    async def save_cache(self, record: SpeechCacheRecord) -> None: ...


class InMemoryVoiceStore(VoiceStore):
    def __init__(self) -> None:
        self._voices: dict[int, VoiceRecord] = {}
        self._cache: dict[str, SpeechCacheRecord] = {}

    async def get_voice(self, character_id: int) -> VoiceRecord | None:
        return self._voices.get(int(character_id))

    async def upsert_voice(self, record: VoiceRecord) -> VoiceRecord:
        self._voices[int(record.character_id)] = record
        return record

    async def get_cache(self, cache_key: str) -> SpeechCacheRecord | None:
        return self._cache.get(cache_key)

    async def save_cache(self, record: SpeechCacheRecord) -> None:
        self._cache[record.cache_key] = record


class PostgresVoiceStore(VoiceStore):
    def __init__(self, engine: AsyncEngine) -> None:
        self._factory = async_sessionmaker(engine, expire_on_commit=False)

    async def get_voice(self, character_id: int) -> VoiceRecord | None:
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(VoiceRow).where(VoiceRow.character_id == int(character_id))
                )
            ).scalar_one_or_none()
        return _voice(row) if row else None

    async def upsert_voice(self, record: VoiceRecord) -> VoiceRecord:
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(VoiceRow).where(VoiceRow.character_id == int(record.character_id))
                )
            ).scalar_one_or_none()
            if row is None:
                row = VoiceRow(character_id=int(record.character_id))
                session.add(row)
            row.provider = record.provider[:32]
            row.model = record.model[:64]
            row.base_voice_id = record.base_voice_id[:64]
            row.language = record.language[:16]
            row.params = record.params or {}
            row.sample_url = record.sample_url[:512]
            row.status = int(record.status)
            row.updated_at = datetime.now(timezone.utc)
            await session.commit()
            return _voice(row)

    async def get_cache(self, cache_key: str) -> SpeechCacheRecord | None:
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(SpeechCacheRow).where(SpeechCacheRow.cache_key == cache_key)
                )
            ).scalar_one_or_none()
        if row is None:
            return None
        return SpeechCacheRecord(
            cache_key=row.cache_key,
            character_id=int(row.character_id),
            audio_url=row.audio_url,
            duration_ms=int(row.duration_ms or 0),
            size_bytes=int(row.size_bytes or 0),
        )

    async def save_cache(self, record: SpeechCacheRecord) -> None:
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(SpeechCacheRow).where(SpeechCacheRow.cache_key == record.cache_key)
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(
                    SpeechCacheRow(
                        cache_key=record.cache_key,
                        character_id=int(record.character_id),
                        audio_url=record.audio_url,
                        duration_ms=int(record.duration_ms),
                        size_bytes=int(record.size_bytes),
                    )
                )
                await session.commit()


def _voice(row: VoiceRow) -> VoiceRecord:
    return VoiceRecord(
        character_id=int(row.character_id),
        provider=row.provider,
        model=row.model,
        base_voice_id=row.base_voice_id,
        language=row.language,
        params=dict(row.params or {}),
        sample_url=row.sample_url or "",
        status=int(row.status or 1),
    )


def create_voice_store(repo: Any) -> VoiceStore:
    if isinstance(repo, PostgresRepository):
        return PostgresVoiceStore(repo.engine)
    return InMemoryVoiceStore()


__all__ = ["VoiceStore", "InMemoryVoiceStore", "PostgresVoiceStore", "VoiceRecord", "SpeechCacheRecord", "create_voice_store"]
