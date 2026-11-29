"""一轮对话的 Unit of Work：消息 / 会话 / 记忆 / turn 同一事务提交。"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from app.storage.postgres import (
    MessageRow,
    PostgresRepository,
    SessionRow,
    TurnRow,
)


class TurnUnitOfWork:
    """统一的提交边界。外部 session 为 None 时表示内存实现。"""

    session: Any = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def append_message(self, session_id: str, message) -> None:
        raise NotImplementedError

    async def save_session(self, record) -> None:
        raise NotImplementedError

    async def save_turn(
        self,
        turn_id: str,
        session_id: str,
        user_id: int,
        status: str,
        payload: dict,
        client_msg_id: str | None = None,
    ) -> None:
        raise NotImplementedError


class PostgresTurnUnitOfWork(TurnUnitOfWork):
    def __init__(self, repo: PostgresRepository) -> None:
        self.repo = repo
        self.session = None

    async def __aenter__(self):
        self.session = self.repo._session_factory()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                await self.session.rollback()
            else:
                await self.session.commit()
        finally:
            await self.session.close()
        return False

    async def append_message(self, session_id: str, message) -> None:
        self.session.add(
            MessageRow(
                session_id=session_id,
                role=message.role,
                content=message.content,
                tool_name=message.tool_name,
            )
        )
        await self.session.flush()

    async def save_session(self, record) -> None:
        row = await self.session.get(SessionRow, record.session_id)
        now = datetime.now(timezone.utc)
        if row is None:
            row = SessionRow(session_id=record.session_id, created_at=now)
            self.session.add(row)
        row.user_id = int(record.user_id)
        row.persona = record.persona.model_dump(mode="json")
        row.stage = record.stage.value
        row.score = record.score
        row.mood = record.mood.model_dump(mode="json")
        row.character_id = record.character_id
        row.character_version_id = record.character_version_id
        row.preset_id = record.preset_id or None
        row.updated_at = now
        await self.session.flush()

    async def save_turn(
        self,
        turn_id: str,
        session_id: str,
        user_id: int,
        status: str,
        payload: dict,
        client_msg_id: str | None = None,
    ) -> None:
        row = await self.session.get(TurnRow, turn_id)
        now = datetime.now(timezone.utc)
        if row is None:
            row = TurnRow(
                turn_id=turn_id, session_id=session_id, user_id=int(user_id), created_at=now
            )
            self.session.add(row)
        row.status = status
        row.payload = payload
        if client_msg_id:
            row.client_msg_id = client_msg_id
        row.updated_at = now
        await self.session.flush()


class MemoryTurnUnitOfWork(TurnUnitOfWork):
    def __init__(self, repo, relations=None) -> None:
        self.repo = repo
        self.relations = relations
        self._repo_snapshot = deepcopy(vars(repo))
        self._relations_snapshot = deepcopy(vars(relations)) if relations is not None else None

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            vars(self.repo).clear()
            vars(self.repo).update(self._repo_snapshot)
            if self.relations is not None and self._relations_snapshot is not None:
                vars(self.relations).clear()
                vars(self.relations).update(self._relations_snapshot)
        return False

    async def append_message(self, session_id: str, message) -> None:
        await self.repo.append_message(session_id, message)

    async def save_session(self, record) -> None:
        await self.repo.save_session(record)

    async def save_turn(
        self,
        turn_id: str,
        session_id: str,
        user_id: int,
        status: str,
        payload: dict,
        client_msg_id: str | None = None,
    ) -> None:
        await self.repo.save_turn(
            turn_id, session_id, user_id, status, payload, client_msg_id=client_msg_id
        )


def open_turn_uow(repo, relations=None) -> TurnUnitOfWork:
    if isinstance(repo, PostgresRepository):
        return PostgresTurnUnitOfWork(repo)
    return MemoryTurnUnitOfWork(repo, relations)
