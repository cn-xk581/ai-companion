"""Skill: time.now —— 通过标准 MCP Time Server 读取当前时间。"""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.errors import TransientError
from app.skills.base import Skill, SkillContext


class TimeNowInput(BaseModel):
    timezone: str = Field(default="Asia/Shanghai", max_length=64)


class TimeNowOutput(BaseModel):
    timezone: str
    datetime: str
    day_of_week: str = ""


class TimeNowSkill(Skill):
    name = "time.now"
    version = "1.0.0"
    description = "读取指定时区的当前时间（标准 MCP Time Server）"
    owner = "companion-tools"
    tags = ["tool", "time"]
    Input = TimeNowInput
    Output = TimeNowOutput
    mcp_tools = ["time.get_current_time"]
    timeout_sec = 6.0

    async def run(self, payload: TimeNowInput, sctx: SkillContext) -> TimeNowOutput:
        res = await sctx.call_mcp(
            "time.get_current_time",
            {"timezone": payload.timezone},
            purpose="读取当前时间",
            declared=self.mcp_tools,
        )
        data = res.data
        if not isinstance(data, dict) or not data.get("datetime"):
            raise TransientError("时间服务返回格式不正确")
        return TimeNowOutput(
            timezone=str(data.get("timezone") or payload.timezone),
            datetime=str(data["datetime"]),
            day_of_week=str(data.get("day_of_week") or ""),
        )
