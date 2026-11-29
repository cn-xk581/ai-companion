"""角色访问策略：集中回答谁能 view / chat / edit / export / delete。"""
from __future__ import annotations

from app.storage.character_store import (
    STATUS_ONLINE,
    VIS_PUBLIC,
    CharacterRecord,
    CharacterStore,
)


def _is_owner(char: CharacterRecord, user_id: int) -> bool:
    return char.creator_id == int(user_id)


def can_view(char: CharacterRecord, user_id: int, is_admin: bool = False) -> bool:
    if is_admin:
        return True
    if _is_owner(char, user_id):
        return True
    # link 暂未开放，按私有处理；只有 owner 能看
    if char.status != STATUS_ONLINE:
        return False
    return char.visibility == VIS_PUBLIC


def can_chat(char: CharacterRecord, user_id: int) -> bool:
    if not can_view(char, user_id):
        return False
    if _is_owner(char, user_id):
        return char.status == STATUS_ONLINE
    return char.status == STATUS_ONLINE and char.visibility == VIS_PUBLIC


def can_edit(char: CharacterRecord, user_id: int) -> bool:
    return _is_owner(char, user_id)


def can_export(char: CharacterRecord, user_id: int) -> bool:
    return _is_owner(char, user_id)


def can_delete(char: CharacterRecord, user_id: int) -> bool:
    return _is_owner(char, user_id)


class CharacterAccess:
    def __init__(self, store: CharacterStore) -> None:
        self.store = store

    async def require_view(
        self, user_id: int, character_id: int, is_admin: bool = False
    ) -> CharacterRecord:
        char = await self.store.get(character_id)
        # 私有/不存在都返回 404，避免通过 ID 探测
        if char is None or not can_view(char, user_id, is_admin):
            raise LookupError("角色不存在")
        return char

    async def require_chat(self, user_id: int, character_id: int) -> CharacterRecord:
        char = await self.require_view(user_id, character_id)
        if not can_chat(char, user_id):
            raise PermissionError("该角色当前不可对话")
        return char

    async def require_edit(self, user_id: int, character_id: int) -> CharacterRecord:
        char = await self.require_view(user_id, character_id)
        if not can_edit(char, user_id):
            raise PermissionError("只能操作自己导入的角色")
        return char

    async def require_export(
        self, user_id: int, character_id: int, is_admin: bool = False
    ) -> CharacterRecord:
        char = await self.require_view(user_id, character_id, is_admin)
        if not can_export(char, user_id):
            raise PermissionError("只能导出自己导入的角色")
        return char

    async def require_delete(self, user_id: int, character_id: int) -> CharacterRecord:
        char = await self.require_view(user_id, character_id)
        if not can_delete(char, user_id):
            raise PermissionError("只能删除自己导入的角色")
        return char
