"""标准 MCP Server（stdio）协议接入测试。"""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from app.mcp.models import MCPResult
from app.mcp.registry import parse_mcp_servers
from app.mcp.transport.stdio import StdioMCPAdapter
from app.skills.builtin.time_now import TimeNowInput, TimeNowSkill


def test_parse_mcp_servers_json():
    raw = (
        '[{"name":"time","command":"{python}","args":["-m","mcp_server_time"],'
        '"tools":["get_current_time"],"timeout_sec":5}]'
    )
    servers = parse_mcp_servers(raw)
    assert servers and servers[0]["name"] == "time"
    assert parse_mcp_servers("not-json") == []


@pytest.mark.asyncio
async def test_standard_time_server_over_stdio():
    pytest.importorskip("mcp_server_time")
    adapter = StdioMCPAdapter(
        name="time",
        command=sys.executable,
        args=["-m", "mcp_server_time"],
        tools=["get_current_time", "convert_time", "get_time_ago"],
        timeout_sec=8,
    )
    await adapter.start()
    try:
        assert await adapter.health() is True
        specs = {s.name: s for s in await adapter.tools()}
        assert "time.get_current_time" in specs
        assert "time.convert_time" in specs
        # required 字段被转换为 pydantic 必填
        assert specs["time.convert_time"].input_model.model_fields["time"].is_required()

        data = await adapter.invoke("time.get_current_time", {"timezone": "Asia/Shanghai"})
        assert data["timezone"] == "Asia/Shanghai"
        assert "datetime" in data
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_time_skill_calls_standard_mcp():
    class FakeCtx:
        async def call_mcp(self, tool, args, **kwargs):
            assert tool == "time.get_current_time"
            assert args["timezone"] == "Asia/Shanghai"
            assert kwargs["declared"] == ["time.get_current_time"]
            return MCPResult(
                tool=tool,
                data={
                    "timezone": "Asia/Shanghai",
                    "datetime": "2026-11-29T12:00:00+08:00",
                    "day_of_week": "Saturday",
                },
            )

    skill = TimeNowSkill()
    out = await skill.run(TimeNowInput(timezone="Asia/Shanghai"), FakeCtx())
    assert out.datetime.startswith("2026-11-29T12:00")
    assert out.day_of_week == "Saturday"

@pytest.mark.asyncio
async def test_registry_can_start_standard_time_server():
    import json
    import sys

    from app.mcp.registry import build_default_registry
    from tests.conftest import make_settings

    raw = json.dumps(
        [
            {
                "name": "time",
                "command": "{python}",
                "args": ["-m", "mcp_server_time"],
                "tools": ["get_current_time"],
                "timeout_sec": 8,
            }
        ]
    )
    settings = make_settings(mcp_servers=raw)
    registry = build_default_registry(settings)
    await registry.start_all()
    try:
        specs = {s.name for s in registry.specs()}
        assert "time.get_current_time" in specs
        result = await registry.resolve("time.get_current_time")[0].invoke(
            "time.get_current_time", {"timezone": "Asia/Shanghai"}
        )
        assert result["timezone"] == "Asia/Shanghai"
    finally:
        await registry.close_all()
