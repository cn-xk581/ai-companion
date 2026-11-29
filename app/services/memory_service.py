"""羁绊记忆服务：召回、写入、冲突覆盖、遗忘归档。"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.context_window import estimate_tokens
from app.domain.memory import MemoryItem
from app.domain.relations import (
    FACT_ACTIVE,
    FACT_PENDING,
    Fact,
    SessionSummary,
    content_hash,
    fact_key_norm,
    now,
    retention_score,
)
from app.storage.relation_store import RelationStore

logger = logging.getLogger(__name__)

# 从旧抽取格式迁移时的类别映射
def _char_set(text: str) -> set[str]:
    cleaned = re.sub(r"[\s，。！？、,.!?；;：:（）()\"']", "", text or "")
    return set(cleaned)


def _bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"\s+", "", text or "")
    return {cleaned[i : i + 2] for i in range(max(0, len(cleaned) - 1))}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _negated(text: str) -> bool:
    return bool(re.search(r"不|没|戒|停|取消|拒绝|再也不", text or ""))


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


_FACT_CATEGORIES = {"fact", "preference", "anniversary", "profile", "taboo", "social"}
_EVENT_CATEGORIES = {"event", "story"}


class MemoryService:
    def __init__(self, ctx, store: RelationStore) -> None:
        self.ctx = ctx
        self.store = store
        self._fact_vectors: dict[str, list[float]] = {}

    # ---------------- 关系 ----------------

    async def relation_for_session(self, user_id: int, session_id: str):
        session = await self.ctx.repo.get_session(session_id)
        if session is None or session.user_id != user_id or not session.character_id:
            return None
        return await self.store.ensure_relation(user_id, session.character_id)

    async def relation_for_character(self, user_id: int, character_id: int):
        return await self.store.ensure_relation(user_id, character_id)

    async def session_summary(self, user_id: int, session_id: str) -> str:
        summary = await self.store.get_summary(session_id)
        return summary.summary if summary and summary.summary else ""

    async def relation_context(self, user_id: int, session_id: str) -> str:
        relation = await self.relation_for_session(user_id, session_id)
        if relation is None:
            return ""
        bits = []
        if relation.user_nickname:
            bits.append(f"TA 叫你「{relation.user_nickname}」")
        if relation.user_persona_override:
            bits.append(f"你在这个角色面前的身份：{relation.user_persona_override}")
        if relation.affinity_score:
            bits.append(f"好感度 {relation.affinity_score}/100（{relation.relationship_stage}）")
        return "；".join(bits)

    async def _drop_vectors(self, relation_id: int, episode_ids: list[int]) -> None:
        vector_store = getattr(self.ctx, "vector_store", None)
        if vector_store is None:
            return
        for ep_id in episode_ids:
            try:
                await vector_store.delete(f"rel:{relation_id}:episodes", str(ep_id))
            except Exception:  # noqa: BLE001
                pass

    async def archive_episode(self, episode_id: int) -> None:
        episode = await self.store.get_episode(episode_id)
        if episode is None:
            return
        await self.store.update_episode(episode_id, status=3)
        await self._drop_vectors(episode.relation_id, [episode_id])

    async def clear_session_memory(self, relation_id: int, session_id: str) -> int:
        episodes = await self.store.list_episodes(relation_id, include_archived=True, limit=1000)
        ids = [e.id for e in episodes if e.session_id == session_id and e.kind != "memoir"]
        await self._drop_vectors(relation_id, ids)
        return await self.store.clear_session_memories(session_id)

    async def clear_relation_memory(self, relation_id: int) -> int:
        episodes = await self.store.list_episodes(relation_id, include_archived=True, limit=1000)
        await self._drop_vectors(relation_id, [e.id for e in episodes])
        return await self.store.clear_relation_memories(relation_id)

    # ---------------- 召回 ----------------

    async def recall_for_session(
        self, user_id: int, session_id: str, query: str, limit: int = 12
    ) -> list[str]:
        relation = await self.relation_for_session(user_id, session_id)
        if relation is None:
            return []
        return await self.recall(relation.id, session_id, query, limit=limit)

    async def recall(self, relation_id: int, session_id: str, query: str, limit: int = 12) -> list[str]:
        lines: list[str] = []
        query_vec = await self._embed_query(query)
        facts = await self.store.list_facts(relation_id)
        facts = [f for f in facts if f.status in (FACT_ACTIVE, FACT_PENDING)]
        selected_facts = await self._select_facts(facts, query, query_vec, self._facts_max)
        for fact in selected_facts:
            lines.append(fact.fact_value)

        episodes = await self.store.list_episodes(relation_id, limit=80)
        semantic: dict[int, float] = {}
        vector_store = getattr(self.ctx, "vector_store", None)
        if vector_store is not None and query_vec:
            try:
                hits = await vector_store.search(
                    f"rel:{relation_id}:episodes", query_vec, top_k=20, threshold=0.0
                )
                semantic = {int(memory.id): score for memory, score in hits if str(memory.id).isdigit()}
            except Exception:  # noqa: BLE001
                semantic = {}
        scored = []
        for ep in episodes:
            relevance = semantic.get(ep.id, 0.0)
            if not relevance and query_vec and ep.embedding:
                relevance = _cosine(query_vec, ep.embedding)
            score = retention_score(
                importance=ep.importance,
                pinned=ep.is_pinned,
                last_accessed_at=ep.last_accessed_at,
                happened_at=ep.happened_at,
                relevance=relevance,
            )
            scored.append((score, ep))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        used = [ep for _, ep in scored[: self._episodes_max] if ep]
        for ep in used:
            tag = f"（{ep.emotion_tag}）" if ep.emotion_tag else ""
            lines.append(f"{ep.summary}{tag}")
        if used:
            await self._touch_episodes([ep.id for ep in used])
        return self._fit_budget(lines)[:limit]

    async def _select_facts(
        self, facts: list[Fact], query: str, query_vec: list[float], limit: int
    ) -> list[Fact]:
        if not facts:
            return []
        relevance = await self._fact_relevance(facts, query, query_vec)
        current = now()
        scored: list[tuple[float, Fact]] = []
        for fact in facts:
            reference = fact.last_confirmed_at or fact.updated_at or fact.created_at or current
            age_days = max(0.0, (current - reference).total_seconds() / 86400)
            freshness = math.exp(-math.log(2) * age_days / 30)
            importance = min(1.0, 0.5 + 0.5 * min(fact.mention_count / 5, 1.0))
            pinned = 1.0 if fact.is_pinned else 0.0
            score = (
                0.35 * relevance.get(fact.id, 0.0)
                + 0.20 * importance
                + 0.15 * freshness
                + 0.15 * max(0.0, min(fact.confidence, 1.0))
                + 0.15 * pinned
            )
            if fact.is_pinned:
                score += 1.0  # pinned 固定保留，先于普通 fact
            scored.append((score, fact))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [fact for _, fact in scored[:limit]]

    async def _fact_relevance(
        self, facts: list[Fact], query: str, query_vec: list[float]
    ) -> dict[int, float]:
        embedder = getattr(self.ctx, "embedder", None)
        vectors: dict[int, list[float]] = {}
        if query_vec and embedder is not None:
            missing: list[Fact] = []
            for fact in facts:
                text = self._fact_text(fact)
                key = hashlib.sha1(text.encode("utf-8")).hexdigest()
                cached = self._fact_vectors.get(key)
                if cached is not None:
                    vectors[fact.id] = cached
                else:
                    missing.append(fact)
            if missing:
                try:
                    embedded = await embedder.embed([self._fact_text(f) for f in missing])
                    for fact, vec in zip(missing, embedded):
                        key = hashlib.sha1(self._fact_text(fact).encode("utf-8")).hexdigest()
                        self._fact_vectors[key] = list(vec)
                        vectors[fact.id] = list(vec)
                except Exception:  # noqa: BLE001 - 向量失败降级关键词
                    pass
        result: dict[int, float] = {}
        for fact in facts:
            vec = vectors.get(fact.id) or []
            relevance = _cosine(query_vec, vec) if query_vec and vec else 0.0
            if relevance <= 0:
                text = self._fact_text(fact)
                relevance = max(
                    _jaccard(_char_set(query), _char_set(text)),
                    _jaccard(_bigrams(query), _bigrams(text)),
                )
            result[fact.id] = max(0.0, min(1.0, relevance))
        return result

    @staticmethod
    def _fact_text(fact: Fact) -> str:
        return f"{fact.category} {fact.fact_key} {fact.fact_value}"

    @property
    def _facts_max(self) -> int:
        return int(getattr(self.ctx.settings, "memory_facts_max", 8))

    @property
    def _episodes_max(self) -> int:
        return int(getattr(self.ctx.settings, "memory_episodes_max", 3))

    def _fit_budget(self, lines: list[str]) -> list[str]:
        budget = int(getattr(self.ctx.settings, "memory_budget_tokens", 600))
        kept: list[str] = []
        used = 0
        for line in lines:
            cost = max(1, estimate_tokens(line))
            if kept and used + cost > budget:
                break
            kept.append(line)
            used += cost
        return kept

    async def _embed_query(self, text: str) -> list[float]:
        embedder = getattr(self.ctx, "embedder", None)
        if embedder is None:
            return []
        try:
            vectors = await embedder.embed([text], is_query=True)
            return list(vectors[0]) if vectors else []
        except Exception:  # noqa: BLE001
            return []

    async def _touch_episodes(self, ids: list[int]) -> None:
        for ep_id in ids:
            episode = await self.store.get_episode(ep_id)
            if episode is not None:
                await self.store.update_episode(
                    ep_id, last_accessed_at=now(), access_count=episode.access_count + 1
                )

    # ---------------- 写入 ----------------

    async def remember_from_items(
        self, user_id: int, session_id: str, items: list[dict[str, Any]]
    ) -> dict[str, int]:
        relation = await self.relation_for_session(user_id, session_id)
        if relation is None or not items:
            return {"facts": 0, "episodes": 0, "skipped": len(items or [])}
        facts: list[dict[str, Any]] = []
        episodes: list[dict[str, Any]] = []
        for item in items:
            content = str(item.get("content") or "").strip()
            if len(content) < 2:
                continue
            category = str(item.get("category") or "fact")
            importance = float(item.get("importance", 0.5))
            if category in _FACT_CATEGORIES:
                facts.append(
                    {
                        "category": category if category in ("profile", "preference", "social", "taboo") else "profile",
                        "key": content[:40],
                        "value": content,
                        "confidence": 0.55 + 0.45 * max(0.0, min(importance, 1.0)),
                    }
                )
            elif category in _EVENT_CATEGORIES:
                episodes.append(
                    {
                        "kind": "event",
                        "summary": content,
                        "importance": max(1, min(10, round(importance * 10) or 3)),
                        "emotion_tag": "",
                    }
                )
            else:
                episodes.append(
                    {
                        "kind": "thread",
                        "summary": content,
                        "importance": max(1, min(10, round(importance * 10) or 3)),
                    }
                )
        return await self.remember(relation.id, session_id, facts=facts, episodes=episodes)

    async def remember(
        self,
        relation_id: int,
        session_id: str,
        *,
        facts: list[dict[str, Any]] | None = None,
        episodes: list[dict[str, Any]] | None = None,
        session=None,
    ) -> dict[str, int]:
        saved_facts = 0
        skipped = 0
        for item in facts or []:
            value = str(item.get("value") or item.get("fact_value") or "").strip()
            if not value:
                continue
            category = str(item.get("category") or "profile")
            key = str(item.get("key") or item.get("fact_key") or value)[:64]
            key_norm = fact_key_norm(category, key)
            existing = await self.store.find_active_fact(relation_id, key_norm, session=session)
            if existing is not None:
                if content_hash(existing.fact_value) == content_hash(value):
                    await self.store.update_fact(
                        existing.id,
                        mention_count=existing.mention_count + 1,
                        last_confirmed_at=now(),
                        confidence=min(1.0, existing.confidence + 0.05),
                        session=session,
                    )
                    skipped += 1
                    continue
                # 冲突：旧值归档，新值接管（软删除，可追溯）
                merged = str(item.get("merged") or "")
                if not merged:
                    negative = value.startswith(("不", "没", "没有", "不再", "戒", "取消"))
                    merged = (
                        f"曾经{existing.fact_value}，现在{value}"
                        if not negative
                        else f"曾经{existing.fact_value}；现在{value}（已更正）"
                    )
                new_fact = await self.store.add_fact(
                    relation_id=relation_id,
                    category=category,
                    fact_key=key,
                    fact_key_norm=key_norm,
                    fact_value=merged,
                    confidence=float(item.get("confidence", 0.9)),
                    status=FACT_ACTIVE,
                    source_msg_id=item.get("source_msg_id"),
                    session=session,
                )
                await self.store.update_fact(
                    existing.id, status=2, superseded_by=new_fact.id, session=session
                )
                saved_facts += 1
                continue
            conflict = await self._semantic_conflict(relation_id, category, value, session=session)
            if conflict is not None:
                old_fact, merged = conflict
                new_fact = await self.store.add_fact(
                    relation_id=relation_id,
                    category=category,
                    fact_key=key,
                    fact_key_norm=key_norm,
                    fact_value=merged,
                    confidence=float(item.get("confidence", 0.85)),
                    status=FACT_ACTIVE,
                    source_msg_id=item.get("source_msg_id"),
                    session=session,
                )
                await self.store.update_fact(
                    old_fact.id, status=2, superseded_by=new_fact.id, session=session
                )
                saved_facts += 1
                continue
            await self.store.add_fact(
                relation_id=relation_id,
                category=category,
                fact_key=key,
                fact_key_norm=key_norm,
                fact_value=value,
                confidence=float(item.get("confidence", 0.8)),
                status=int(item.get("status", FACT_ACTIVE)),
                is_pinned=bool(item.get("is_pinned", False)),
                source_msg_id=item.get("source_msg_id"),
                session=session,
            )
            saved_facts += 1

        saved_episodes = 0
        deferred_vectors: list[tuple[int, MemoryItem, list[float]]] = []
        episode_items = [e for e in (episodes or []) if len(str(e.get("summary") or "").strip()) >= 2]
        embeddings: list[list[float]] = []
        embedder = getattr(self.ctx, "embedder", None)
        if embedder is not None and episode_items:
            try:
                embeddings = await embedder.embed([str(e["summary"]) for e in episode_items])
            except Exception:  # noqa: BLE001
                embeddings = []
        for idx, item in enumerate(episode_items):
            summary = str(item["summary"]).strip()
            importance = int(item.get("importance", 3))
            embedding = embeddings[idx] if idx < len(embeddings) else []
            episode = await self.store.add_episode(
                relation_id=relation_id,
                session_id=session_id,
                kind=str(item.get("kind") or "event"),
                summary=summary,
                emotion_tag=str(item.get("emotion_tag") or ""),
                importance=importance,
                happened_at=item.get("happened_at") or now(),
                source_msg_id=item.get("source_msg_id"),
                embedding=embedding,
                session=session,
            )
            item = MemoryItem(
                id=str(episode.id),
                content=summary,
                importance=min(1.0, importance / 10),
                category="episode",
            )
            vector_store = getattr(self.ctx, "vector_store", None)
            if vector_store is not None and embedding:
                if session is None:
                    try:
                        await vector_store.upsert(f"rel:{relation_id}:episodes", item, embedding)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    # 事务提交后再写向量，避免数据库回滚留下孤儿向量
                    deferred_vectors.append((relation_id, item, embedding))
            saved_episodes += 1
        return {
            "facts": saved_facts,
            "episodes": saved_episodes,
            "skipped": skipped,
            "_vectors": deferred_vectors,
        }

    async def apply_vector_writes(self, writes) -> None:
        vector_store = getattr(self.ctx, "vector_store", None)
        if vector_store is None:
            return
        for relation_id, item, embedding in writes or []:
            try:
                await vector_store.upsert(f"rel:{relation_id}:episodes", item, embedding)
            except Exception:  # noqa: BLE001 - 向量是派生索引
                pass

    async def summarize_session(self, user_id: int, session_id: str) -> str | None:
        """增量摘要：旧摘要 + 上次摘要位置之后的新消息，不覆盖早期信息。"""
        relation = await self.relation_for_session(user_id, session_id)
        if relation is None:
            return None
        previous = await self.store.get_summary(session_id)
        after_id = int(previous.covered_until_msg_id or 0) if previous else 0
        messages = await self.ctx.repo.messages_after(session_id, after_id, 80)
        transcript = [
            {"role": m.role, "content": m.content}
            for m in messages
            if m.role in ("user", "assistant")
        ]
        min_new = 8 if previous is None else 2
        if len(transcript) < min_new:
            return previous.summary if previous else None
        from app.llm.prompts import build_summary_messages

        started = time.perf_counter()
        try:
            result = await self.ctx.llm.complete(
                build_summary_messages(
                    transcript, previous.summary if previous else ""
                ),
                temperature=0.0,
                max_tokens=300,
            )
        except Exception as exc:  # noqa: BLE001 - 摘要失败不阻断
            logger.warning("[memory] 摘要失败：%s", exc)
            return None
        latency_ms = int((time.perf_counter() - started) * 1000)
        text = (result.content or "").strip()
        if not text:
            return None
        usage = result.usage or {}
        user_turns = sum(1 for m in transcript if m["role"] == "user")
        await self.store.save_summary(
            SessionSummary(
                session_id=session_id,
                summary=text[:1200],
                covered_until_msg_id=messages[-1].message_id,
                covered_turns=(previous.covered_turns if previous else 0) + user_turns,
                version=(previous.version if previous else 0) + 1,
                input_tokens=int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
                latency_ms=latency_ms,
                token_estimate=len(text),
            )
        )
        return text

    async def maybe_summarize(self, user_id: int, session_id: str, every: int = 12) -> None:
        relation = await self.relation_for_session(user_id, session_id)
        if relation is None or relation.total_turns == 0:
            return
        if relation.total_turns % every != 0:
            return
        await self.summarize_session(user_id, session_id)

    async def sync_relation_state(
        self, user_id: int, session_id: str, score: float, stage: str, mood: str, session=None
    ) -> None:
        relation = await self.relation_for_session(user_id, session_id)
        if relation is None:
            return
        await self.store.update_relation(
            relation.id,
            affinity_score=max(0, min(100, int(round(score)))),
            relationship_stage=stage,
            current_mood=mood,
            session=session,
        )
        await self.store.touch_relation(relation.id, session=session)

    async def _semantic_conflict(self, relation_id: int, category: str, value: str, session=None):
        """不同 key 的语义冲突：同类别 + 关键词重叠 + 否定翻转 → 合并覆盖。"""
        facts = await self.store.list_facts(relation_id, session=session)
        candidate_tokens = _char_set(value)
        best = None
        best_sim = 0.0
        for fact in facts:
            if fact.status != FACT_ACTIVE or fact.category != category:
                continue
            sim = _jaccard(candidate_tokens, _char_set(fact.fact_value))
            if sim > best_sim:
                best, best_sim = fact, sim
        if best is None or best_sim < 0.1:
            return None
        if _negated(best.fact_value) == _negated(value):
            return None
        merged = f"曾经{best.fact_value}，现在{value}"
        judged = await self._judge_fact(best, value)
        if judged is not None:
            action = judged.get("action")
            if action == "NOOP":
                return None
            if action == "DELETE":
                return best, f"{best.fact_value}（用户已否认）"
            merged = str(judged.get("merged_value") or merged)
        return best, merged

    async def _judge_fact(self, old: Fact, new_value: str) -> dict | None:
        if not bool(getattr(self.ctx.settings, "memory_judge_enabled", False)):
            return None
        llm = getattr(self.ctx, "llm", None)
        if llm is None:
            return None
        prompt = (
            "你是记忆管理专家。判断新信息是否推翻/修正旧记忆。"
            "只输出 JSON：{\"action\":\"UPDATE|DELETE|NOOP\",\"merged_value\":\"...\"}。"
            "UPDATE 时 merged_value 要保留时间线（曾经…现在…）；"
            "如果只是玩笑或没有冲突，返回 NOOP。"
        )
        user = f"旧记忆：{old.fact_value}\n新信息：{new_value}"
        try:
            result = await llm.complete(
                [{"role": "system", "content": prompt}, {"role": "user", "content": user}],
                temperature=0.0,
                max_tokens=200,
            )
            data = json.loads((result.content or "").strip().strip("`").removeprefix("json"))
            return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001
            return None

    async def affinity_decay(self, per_day: int | None = None) -> int:
        days = int(getattr(self.ctx.settings, "affinity_decay_per_day", 1)) if per_day is None else per_day
        return await self.store.decay_affinity(days)

    # ---------------- 归档 / 遗忘 ----------------

    async def compress_episodes(self, relation_id: int, threshold: int = 200) -> int:
        episodes = await self.store.list_episodes(relation_id, limit=1000)
        candidates = [
            e for e in episodes if e.status == 1 and not e.is_pinned and e.kind != "memoir"
        ]
        if len(candidates) <= threshold:
            return 0
        groups: dict[str, list] = {}
        for ep in candidates:
            key = (ep.happened_at or datetime.now(timezone.utc)).strftime("%Y-%m")
            groups.setdefault(key, []).append(ep)
        merged = 0
        for month, items in groups.items():
            if len(items) < 5:
                continue
            text = "；".join(e.summary[:60] for e in items[:30])
            summary_text = ""
            llm = getattr(self.ctx, "llm", None)
            if llm is not None and bool(getattr(self.ctx.settings, "memory_compress_llm", True)):
                try:
                    result = await llm.complete(
                        [
                            {
                                "role": "system",
                                "content": (
                                    "把下面这些零散回忆合并成一段 200 字以内的第三人称回忆，"
                                    "保留情绪和关键细节，不要编造。只输出正文。"
                                ),
                            },
                            {"role": "user", "content": text[:3000]},
                        ],
                        temperature=0.3,
                        max_tokens=300,
                    )
                    summary_text = (result.content or "").strip()
                except Exception:  # noqa: BLE001
                    summary_text = ""
            if not summary_text:
                summary_text = f"{month} 的回忆：{text}"[:800]
            importance = max(e.importance for e in items)
            await self.store.add_episode(
                relation_id=relation_id,
                session_id="",
                kind="memoir",
                summary=summary_text[:800],
                importance=min(10, importance),
                happened_at=min(e.happened_at or datetime.now(timezone.utc) for e in items),
            )
            for ep in items:
                await self.store.update_episode(ep.id, status=2)
            await self._drop_vectors(relation_id, [e.id for e in items])
            merged += len(items)
        return merged

    async def daily_maintenance(self) -> dict[str, int]:
        archived = await self.archive_daily()
        decayed = await self.affinity_decay()
        pending = await self.store.archive_pending_facts(
            datetime.now(timezone.utc) - timedelta(days=30)
        )
        compressed = 0
        for relation in await self.store.list_relations():
            compressed += await self.compress_episodes(relation.id)
        return {
            "archived": archived,
            "decayed": decayed,
            "pending_archived": pending,
            "compressed": compressed,
        }

    async def archive_daily(self, stale_days: int = 14, max_importance: int = 3) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(days=stale_days)
        return await self.store.archive_episodes(cutoff, max_importance=max_importance)

    async def grouped(self, relation_id: int, session_id: str, query: str = "") -> dict[str, Any]:
        facts = await self.store.list_facts(relation_id)
        episodes = await self.store.list_episodes(relation_id, limit=100)
        needle = (query or "").strip().lower()
        if needle:
            facts = [f for f in facts if needle in f.fact_value.lower()]
            episodes = [
                e for e in episodes if needle in e.summary.lower() or needle in (e.emotion_tag or "").lower()
            ]
        summary = await self.store.get_summary(session_id)
        return {
            "facts": [
                {
                    "id": f.id,
                    "category": f.category,
                    "content": f.fact_value,
                    "confidence": round(f.confidence, 2),
                    "pinned": f.is_pinned,
                    "mention_count": f.mention_count,
                    "updated_at": f.updated_at.isoformat() if f.updated_at else None,
                }
                for f in facts
            ],
            "episodes": [
                {
                    "id": e.id,
                    "session_id": e.session_id,
                    "kind": e.kind,
                    "summary": e.summary,
                    "emotion_tag": e.emotion_tag,
                    "importance": e.importance,
                    "pinned": e.is_pinned,
                    "happened_at": e.happened_at.isoformat() if e.happened_at else None,
                }
                for e in episodes
            ],
            "summary": summary.summary if summary else "",
        }
