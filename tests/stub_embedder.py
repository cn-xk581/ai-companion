"""测试专用的确定性 embedder（生产代码不再有 hash/local fallback）。"""
from __future__ import annotations

import hashlib
import math
import re

from app.llm.embedder import Embedder


def _vec(text: str, dim: int = 256) -> list[float]:
    vec = [0.0] * dim
    tokens = re.findall(r"[\w\u4e00-\u9fff]+", text.lower())
    grams: list[str] = []
    for tok in tokens:
        grams.append(tok)
        chars = list(tok)
        if tok and all("\u4e00" <= c <= "\u9fff" for c in chars):
            grams.extend(chars)
            if len(chars) > 1:
                grams.extend(tok[i : i + 2] for i in range(len(chars) - 1))
        elif len(tok) > 1:
            grams.extend(tok[i : i + 2] for i in range(len(tok) - 1))
    for g in grams:
        h = int(hashlib.md5(g.encode("utf-8")).hexdigest()[:8], 16)
        vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class StubEmbedder(Embedder):
    dim = 256

    async def embed(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        return [_vec(t, self.dim) for t in texts]
