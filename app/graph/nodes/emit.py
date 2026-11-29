"""节点 6：只把通过润色与风控的最终文本切片推送给前端。"""
from __future__ import annotations

import asyncio
import logging

from langgraph.config import get_stream_writer

from app.graph.context import GraphContext

logger = logging.getLogger(__name__)

CHUNK_SIZE = 24


async def emit_node(state: dict, ctx: GraphContext) -> dict:
    updates = {
        "warnings": list(state.get("warnings") or []),
        "outcomes": list(state.get("outcomes") or []),
        "skill_calls": int(state.get("skill_calls") or 0),
    }
    text = state.get("reply") or ""
    if not text:
        return updates

    writer = None
    try:
        writer = get_stream_writer()
    except Exception as exc:  # noqa: BLE001 - 人工复核恢复走 ainvoke，没有 custom stream
        logger.debug("[emit] 没有 custom stream：%s", exc)
    if writer is None:
        return updates

    for start in range(0, len(text), CHUNK_SIZE):
        writer({"type": "token", "content": text[start : start + CHUNK_SIZE]})
        await asyncio.sleep(0.012)
    return updates
