"""标准 MCP stdio 传输适配器：通过官方 SDK 连接任意 MCP Server。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, create_model

from app.core.errors import BusinessRuleViolation, TransientError
from app.mcp.models import MCPAdapter, ToolSpec

logger = logging.getLogger(__name__)

_JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "object": dict[str, Any],
    "array": list[Any],
}


def _annotation(schema: dict[str, Any]) -> Any:
    kind = schema.get("type")
    if kind == "array":
        return list[_annotation(schema.get("items") or {})]
    if kind == "object":
        return dict[str, Any]
    if kind == "string" and schema.get("enum"):
        from typing import Literal

        return Literal[tuple(schema["enum"])]  # type: ignore[valid-type]
    return _JSON_TYPES.get(kind, Any)


def _input_model(server: str, tool: str, schema: dict[str, Any]) -> type[BaseModel]:
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    fields: dict[str, Any] = {}
    for prop, spec in properties.items():
        default = ... if prop in required else spec.get("default", None)
        fields[prop] = (
            _annotation(spec),
            Field(default, description=str(spec.get("description") or "")),
        )
    name = "".join(ch for ch in f"{server}_{tool}_Input" if ch.isalnum() or ch == "_")
    return create_model(
        name,
        __config__=ConfigDict(extra="allow" if not fields else "forbid"),
        **fields,
    )


def _result_data(result: Any) -> Any:
    if getattr(result, "is_error", False):
        text = "；".join(
            str(getattr(item, "text", "") or "") for item in (result.content or [])
        )
        raise BusinessRuleViolation(text or "MCP Server 返回错误")
    if getattr(result, "structured_content", None) is not None:
        return result.structured_content
    texts = [
        str(item.text)
        for item in (result.content or [])
        if getattr(item, "text", None) is not None
    ]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return texts[0]
    if texts:
        return {"content": texts}
    return {"content": []}


class StdioMCPAdapter(MCPAdapter):
    """一个标准 MCP Server 一个 adapter；工具名统一加 server 前缀。"""

    def __init__(
        self,
        *,
        name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        tools: list[str] | None = None,
        timeout_sec: float = 5.0,
        cache_ttl: int = 0,
    ) -> None:
        self.name = name
        self.version = "stdio-mcp"
        self.command = command
        self.args = args or []
        self.env = env or {}
        self.cwd = cwd
        self.allowed_tools = set(tools or [])
        self.timeout_sec = timeout_sec
        self.cache_ttl = cache_ttl
        self._session = None
        self._session_cm = None
        self._stdio_cm = None
        self._specs: list[ToolSpec] = []
        self._last_error = ""

    def _server_params(self):
        from mcp import StdioServerParameters

        command = self.command.replace("{python}", sys.executable)
        base = {
            "PATH": os.environ.get("PATH", ""),
            "Path": os.environ.get("Path", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "HOME": os.environ.get("HOME", ""),
            "USERPROFILE": os.environ.get("USERPROFILE", ""),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "TZ": os.environ.get("TZ", "Asia/Shanghai"),
        }
        base.update(self.env)
        return StdioServerParameters(
            command=command,
            args=self.args,
            env={k: v for k, v in base.items() if v},
            cwd=self.cwd,
        )

    async def start(self) -> None:
        if self._session is not None:
            return
        try:
            from mcp import ClientSession
            from mcp.client.stdio import stdio_client

            self._stdio_cm = stdio_client(self._server_params())
            read, write = await asyncio.wait_for(
                self._stdio_cm.__aenter__(), timeout=self.timeout_sec + 3
            )
            self._session_cm = ClientSession(read, write, read_timeout_seconds=self.timeout_sec)
            self._session = await asyncio.wait_for(
                self._session_cm.__aenter__(), timeout=self.timeout_sec + 3
            )
            await asyncio.wait_for(self._session.initialize(), timeout=self.timeout_sec + 3)
            listed = await asyncio.wait_for(
                self._session.list_tools(), timeout=self.timeout_sec + 3
            )
            specs: list[ToolSpec] = []
            for tool in listed.tools:
                if self.allowed_tools and tool.name not in self.allowed_tools:
                    continue
                specs.append(
                    ToolSpec(
                        name=f"{self.name}.{tool.name}",
                        adapter=self.name,
                        description=tool.description or tool.name,
                        input_model=_input_model(
                            self.name, tool.name, tool.input_schema or {}
                        ),
                        timeout_sec=self.timeout_sec,
                        cache_ttl=self.cache_ttl,
                        idempotent=False,
                        tags=["mcp", "stdio", self.name],
                    )
                )
            self._specs = specs
            self._last_error = ""
            logger.info("[mcp] %s 已连接，工具：%s", self.name, [s.name for s in specs])
        except Exception as exc:  # noqa: BLE001 - server 不可用不能拖垮主服务
            self._last_error = str(exc)[:400]
            logger.warning("[mcp] %s 启动失败（降级）：%s", self.name, self._last_error)
            await self.close()

    async def tools(self) -> list[ToolSpec]:
        return list(self._specs)

    async def invoke(self, tool: str, args: dict[str, Any]) -> Any:
        if self._session is None:
            await self.start()
        if self._session is None:
            raise TransientError(f"MCP Server {self.name} 不可用：{self._last_error}")
        short = tool.split(".", 1)[1] if "." in tool else tool
        try:
            result = await self._session.call_tool(
                short, args, read_timeout_seconds=self.timeout_sec
            )
        except Exception as exc:  # noqa: BLE001
            raise TransientError(f"MCP Server {self.name} 调用失败：{exc}") from exc
        return _result_data(result)

    async def health(self) -> bool:
        return self._session is not None

    async def close(self) -> None:
        session_cm, stdio_cm = self._session_cm, self._stdio_cm
        self._session = None
        self._session_cm = None
        self._stdio_cm = None
        self._specs = []
        if session_cm is not None:
            try:
                await session_cm.__aexit__(None, None, None)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[mcp] 关闭 session 失败：%s", exc)
        if stdio_cm is not None:
            try:
                await stdio_cm.__aexit__(None, None, None)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[mcp] 关闭 stdio 失败：%s", exc)
