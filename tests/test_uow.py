"""Unit of Work：消息 / 会话 / 关系写入要么全成，要么全回滚。"""
from __future__ import annotations

import pytest

from app.domain.companion import ChatMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.graph.builder import build_graph
from app.services.chat_service import ChatService
from app.services.memory_service import MemoryService
from app.storage.postgres import InMemoryRepository
from app.storage.relation_store import InMemoryRelationStore
from tests.conftest import make_ctx


@pytest.mark.asyncio
async def test_uow_rolls_back_messages_and_session():
    ctx = await make_ctx()
    ctx.relations = InMemoryRelationStore()
    ctx.memory = MemoryService(ctx, ctx.relations)
    repo: InMemoryRepository = ctx.repo
    service = ChatService(ctx, build_graph(ctx, InMemorySaver()), {"backend": "memory"})
    session = await service.create_session("uow-s1", 1)
    record = await repo.get_session("uow-s1")
    original_score = record.score

    with pytest.raises(RuntimeError):
        async with ctx.turn_uow() as uow:
            await uow.append_message("uow-s1", ChatMessage(role="user", content="hello"))
            record.score = 99
            await uow.save_session(record)
            raise RuntimeError("boom")

    assert await repo.recent_messages("uow-s1", 10) == []
    assert (await repo.get_session("uow-s1")).score == original_score


@pytest.mark.asyncio
async def test_uow_rolls_back_memory_facts():
    ctx = await make_ctx()
    ctx.relations = InMemoryRelationStore()
    ctx.memory = MemoryService(ctx, ctx.relations)
    relation = await ctx.relations.ensure_relation(1, 1)
    assert await ctx.relations.list_facts(relation.id) == []

    with pytest.raises(RuntimeError):
        async with ctx.turn_uow() as uow:
            await ctx.memory.remember(
                relation.id,
                "uow-mem",
                facts=[{"category": "profile", "key": "birthday", "value": "3月2日"}],
                session=uow.session,
            )
            raise RuntimeError("boom")

    assert await ctx.relations.list_facts(relation.id) == []


@pytest.mark.asyncio
async def test_uow_commits_all_rows():
    ctx = await make_ctx()
    ctx.relations = InMemoryRelationStore()
    ctx.memory = MemoryService(ctx, ctx.relations)
    repo: InMemoryRepository = ctx.repo
    service = ChatService(ctx, build_graph(ctx, InMemorySaver()), {"backend": "memory"})
    session = await service.create_session("uow-s2", 1)
    async with ctx.turn_uow() as uow:
        await uow.append_message("uow-s2", ChatMessage(role="user", content="hi"))
        await uow.save_session(session)
        await uow.save_turn("t-uow", "uow-s2", 1, "done", {"result": {"reply": "ok"}})

    messages = await repo.recent_messages("uow-s2", 10)
    assert [m.content for m in messages] == ["hi"]
    assert (await repo.get_turn("t-uow"))["status"] == "done"
