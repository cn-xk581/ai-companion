"""MCP 适配器注册表：新增外部能力 = 新增一个 Adapter + 注册，不改 Agent 图。

内置适配器：
- `calendar`     提醒/纪念日（本地 JSON 存储，可换飞书/Google Calendar）
- `image_gen`    画图（OpenAI 兼容 images，未配置模型时明确报能力未启用）
- `meme_library` 表情包目录（文本+emoji，可换图片 CDN）

标准 MCP：`MCP_SERVERS` 配置的 stdio server 也注册进同一个 registry，
与 native adapter 共用权限、重试、缓存、审计与健康检查。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.core.errors import NotFoundError
from app.mcp.models import MCPAdapter, ToolSpec

logger = logging.getLogger(__name__)


class MCPRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, MCPAdapter] = {}
        self._tools: dict[str, tuple[MCPAdapter, ToolSpec]] = {}
        self._started = False

    # ---------------- 生命周期 ----------------

    def register(self, adapter: MCPAdapter) -> None:
        if adapter.name in self._adapters:
            raise ValueError(f"adapter 重名：{adapter.name}")
        self._adapters[adapter.name] = adapter
        logger.info("[mcp] 注册适配器 %s (%s)", adapter.name, adapter.version)

    async def start_all(self) -> None:
        for adapter in self._adapters.values():
            await adapter.start()
        await self.refresh()
        self._started = True

    async def refresh(self) -> None:
        tools: dict[str, tuple[MCPAdapter, ToolSpec]] = {}
        for adapter in self._adapters.values():
            for spec in await adapter.tools():
                if spec.name in tools:
                    raise ValueError(f"MCP 工具重名：{spec.name}")
                tools[spec.name] = (adapter, spec)
        self._tools = tools

    async def close_all(self) -> None:
        for adapter in self._adapters.values():
            try:
                await adapter.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[mcp] 关闭适配器 %s 失败：%s", adapter.name, exc)

    # ---------------- 查询 ----------------

    def resolve(self, tool: str) -> tuple[MCPAdapter, ToolSpec]:
        entry = self._tools.get(tool)
        if entry is None:
            raise NotFoundError(f"未知 MCP 工具：{tool}", detail={"tool": tool})
        return entry

    def specs(self) -> list[ToolSpec]:
        return [spec for _, spec in self._tools.values()]

    def describe(self) -> list[dict[str, Any]]:
        return [spec.describe() for spec in self.specs()]

    async def health(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, adapter in self._adapters.items():
            try:
                result[name] = {"ok": bool(await adapter.health()), "tools": len(await adapter.tools())}
            except Exception as exc:  # noqa: BLE001
                result[name] = {"ok": False, "error": str(exc)}
        return {"started": self._started, "adapters": result, "tools": len(self._tools)}


def parse_mcp_servers(raw: str) -> list[dict]:
    """解析 MCP_SERVERS；非法配置只告警，不影响主服务启动。"""
    text = (raw or "").strip().strip("'\"")
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.warning("[mcp] MCP_SERVERS 不是合法 JSON：%s", exc)
        return []
    if not isinstance(data, list):
        logger.warning("[mcp] MCP_SERVERS 必须是数组")
        return []
    return [item for item in data if isinstance(item, dict)]


def build_default_registry(settings) -> MCPRegistry:
    """装配内置适配器。外部服务地址/密钥全部来自配置，不硬编码。"""
    from app.mcp.adapters.calendar_local import CalendarAdapter
    from app.mcp.adapters.image_gen import ImageGenAdapter, build_openai_image_provider
    from app.mcp.adapters.meme_library import MemeAdapter

    state_dir = Path(settings.mcp_state_dir or "data/mcp")
    data_dir = Path(settings.mcp_data_dir) if settings.mcp_data_dir else None

    provider = None
    if settings.image_model and settings.llm_api_key:
        provider = build_openai_image_provider(
            settings.llm_api_key, settings.llm_base_url or None, settings.image_model
        )

    registry = MCPRegistry()
    registry.register(CalendarAdapter(store_path=state_dir / "calendar.json"))
    registry.register(ImageGenAdapter(provider=provider, timeout_sec=settings.mcp_http_timeout_sec * 8))
    registry.register(MemeAdapter(data_dir=data_dir))

    # 标准 MCP Server：通过官方 SDK 的 stdio transport 接入
    from app.mcp.transport.stdio import StdioMCPAdapter

    for cfg in parse_mcp_servers(getattr(settings, "mcp_servers", "") or ""):
        name = str(cfg.get("name") or "").strip()
        command = str(cfg.get("command") or "").strip()
        tools = [str(x) for x in (cfg.get("tools") or [])]
        if not name or not command or not tools:
            logger.warning("[mcp] 跳过不完整的标准 server 配置：%s", cfg)
            continue
        try:
            registry.register(
                StdioMCPAdapter(
                    name=name,
                    command=command,
                    args=[str(x) for x in (cfg.get("args") or [])],
                    env={str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
                    cwd=cfg.get("cwd") or None,
                    tools=tools,
                    timeout_sec=float(cfg.get("timeout_sec") or 5),
                    cache_ttl=int(cfg.get("cache_ttl") or 0),
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[mcp] 注册标准 server %s 失败：%s", name, exc)
    return registry
