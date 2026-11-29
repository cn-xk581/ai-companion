"""嵌入模型层：只支持在线 OpenAI 兼容 embedding（百炼 text-embedding-v4）。"""
from __future__ import annotations

from abc import ABC, abstractmethod

from app.config import Settings


class Embedder(ABC):
    dim: int = 1024

    @abstractmethod
    async def embed(self, texts: list[str], is_query: bool = False) -> list[list[float]]: ...


class OpenAIEmbedder(Embedder):
    """OpenAI 兼容 embedding API；text-embedding-v4 显式 1024 维。"""

    def __init__(
        self,
        api_key: str,
        base_url: str | None,
        model: str,
        dim: int = 1024,
    ) -> None:
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key or "sk-void", base_url=base_url or None)
        self._model = model
        self.dim = int(dim or 1024)

    async def embed(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        resp = await self._client.embeddings.create(
            model=self._model, input=texts, dimensions=self.dim
        )
        vectors = [d.embedding for d in resp.data]
        for vec in vectors:
            if len(vec) != self.dim:
                raise RuntimeError(
                    f"embedding 维度不匹配：期望 {self.dim}，实际 {len(vec)}"
                )
        return vectors


def create_embedder(settings: Settings) -> Embedder:
    backend = (settings.embedding_backend or "").strip().lower()
    if backend != "openai":
        raise RuntimeError(
            f"EMBEDDING_BACKEND={settings.embedding_backend!r} 已废弃；"
            "当前只支持 openai（百炼 text-embedding-v4，1024 维）"
        )
    if not (settings.embedding_api_key or settings.llm_api_key):
        raise RuntimeError("缺少 EMBEDDING_API_KEY/LLM_API_KEY，无法创建在线 embedder")
    return OpenAIEmbedder(
        settings.embedding_api_key or settings.llm_api_key,
        settings.embedding_base_url or settings.llm_base_url or None,
        settings.embedding_model,
        dim=settings.embedding_dim,
    )
