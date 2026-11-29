"""音色配置与语音合成接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth.deps import AuthUser, get_current_user
from app.tts.provider import TTSUnavailable
from app.services.voice_service import AVAILABLE_VOICES, SpeechBusyError

router = APIRouter(prefix="/api/v1", tags=["voice"])


class VoiceUpdate(BaseModel):
    base_voice_id: str = Field(min_length=1, max_length=64)
    params: dict | None = None


class PreviewRequest(BaseModel):
    text: str = Field(default="你好，我是你的陪伴角色。", max_length=300)


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    character_id: int | None = None
    session_id: str | None = Field(default=None, max_length=64)
    voice_id: str | None = Field(default=None, max_length=64)


def _service(request: Request):
    return request.app.state.voice_service


async def _require_view(request: Request, user: AuthUser, character_id: int):
    try:
        return await request.app.state.character_service.access.require_view(
            user.user_id, character_id, user.is_admin
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))


async def _require_edit(request: Request, user: AuthUser, character_id: int):
    try:
        return await request.app.state.character_service.access.require_edit(
            user.user_id, character_id
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc))


@router.get("/tts/status")
async def tts_status(request: Request, user: AuthUser = Depends(get_current_user)):
    settings = request.app.state.ctx.settings
    service = request.app.state.voice_service
    return {
        "enabled": bool(settings.tts_enabled),
        "provider": settings.tts_provider,
        "model": settings.tts_model,
        "base_url_configured": bool(settings.tts_base_url),
        "key_configured": bool(settings.tts_api_key),
        "provider_ready": service.provider is not None,
        "default_voice": settings.tts_default_voice,
    }


@router.get("/characters/{character_id}/voice")
async def get_voice(
    character_id: int, request: Request, user: AuthUser = Depends(get_current_user)
):
    await _require_view(request, user, character_id)
    record = await _service(request).get_voice(character_id)
    return {
        "character_id": character_id,
        "provider": record.provider,
        "model": record.model,
        "base_voice_id": record.base_voice_id,
        "params": record.params,
        "available": AVAILABLE_VOICES,
    }


@router.put("/characters/{character_id}/voice")
async def update_voice(
    character_id: int,
    body: VoiceUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
):
    await _require_edit(request, user, character_id)
    try:
        record = await _service(request).update_voice(
            user.user_id, character_id, base_voice_id=body.base_voice_id, params=body.params
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"base_voice_id": record.base_voice_id, "params": record.params}


@router.post("/characters/{character_id}/voice/preview")
async def preview_voice(
    character_id: int,
    body: PreviewRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
):
    service = _service(request)
    await _require_edit(request, user, character_id)
    try:
        return await service.synthesize(
            text=body.text, user_id=user.user_id, character_id=character_id
        )
    except TTSUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except SpeechBusyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/speech")
async def synthesize(
    body: SpeechRequest, request: Request, user: AuthUser = Depends(get_current_user)
):
    service = _service(request)
    if body.character_id:
        await _require_view(request, user, body.character_id)
    try:
        return await service.synthesize(
            text=body.text,
            user_id=user.user_id,
            session_id=body.session_id or "",
            character_id=body.character_id or 0,
            voice_id=body.voice_id,
        )
    except TTSUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except SpeechBusyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
