"""预设角色：首次使用时落一条影子 character，之后复用同一会话。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth.deps import AuthUser, get_current_user

router = APIRouter(prefix="/api/v1/presets", tags=["presets"])


class PresetSessionRequest(BaseModel):
    persona: dict = Field(default_factory=dict)
    greeting: str = Field(default="", max_length=1000)
    voice_id: str = Field(default="", max_length=64)


@router.post("/{preset_id}/sessions")
async def start_preset(
    preset_id: str,
    body: PresetSessionRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
):
    if not re.fullmatch(r"[a-z0-9_-]{1,64}", preset_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="非法的预设 ID")
    service = request.app.state.character_service
    try:
        result = await service.start_preset_session(
            user.user_id,
            preset_id,
            body.persona,
            body.greeting,
            body.voice_id,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))
    if body.voice_id and result.get("character_id"):
        try:
            await request.app.state.voice_service.update_voice(
                user.user_id, int(result["character_id"]), base_voice_id=body.voice_id
            )
        except Exception:  # noqa: BLE001 - 音色失败不影响开会话
            pass
    return result
