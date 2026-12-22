# ╔══════════════════════════════════════════════════════════════════╗
# ║           PARMANA — MCP Server Bridge                           ║
# ║  Bridges external Model Context Protocol (MCP) tools into       ║
# ║  Parmana's Skills.registry via stdio JSON-RPC 2.0.              ║
# ╚══════════════════════════════════════════════════════════════════╝

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Optional

from Skills.registry import Skill, SkillParam, SkillRegistry, registry as default_registry

logger = logging.getLogger(__name__)

_JSON_TYPE_MAP = {
    "string": "string",
    "number": "number",
    "integer": "integer",
    "boolean": "boolean",
    "object": "object",
    "array": "array",
}


def mcp_schema_to_params(input_schema: Optional[dict[str, Any]]) -> list[SkillParam]:
    """Convert an MCP JSON Schema object into a list of SkillParam objects."""
    if not input_schema:
        return []
    props = input_schema.get("properties", {})
    required_set = set(input_schema.get("required", []))
    params: list[SkillParam] = []
    for name, spec in props.items():
        ptype = _JSON_TYPE_MAP.get(spec.get("type", "string"), "string")
        params.append(
            SkillParam(
                name=name,
                type=ptype,
                description=spec.get("description", ""),
                required=name in required_set,
                default=spec.get("default"),
                enum=spec.get("enum"),
            )
        )
    return params


def register_mcp_tools(
    server_name: str,
    tools: list[dict[str, Any]],
    caller: Callable[[str, dict[str, Any]], Awaitable[Any]],
    target_registry: Optional[SkillRegistry] = None,
) -> list[str]:
    """
    Register MCP tool definitions into a Parmana SkillRegistry.
    Tool names are namespaced as '<server_name>__<tool_name>'.
    """
    reg = target_registry if target_registry is not None else default_registry
    registered: list[str] = []

    for tool in tools:
        raw_name = tool["name"]
        skill_name = f"{server_name}__{raw_name}"
        params = mcp_schema_to_params(tool.get("inputSchema"))

        async def _handler(_raw=raw_name, **kwargs) -> str:
            res = await caller(_raw, kwargs)
            if isinstance(res, dict) and "content" in res:
                blocks = res["content"]
                texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and "text" in b]
                return "\n".join(t for t in texts if t) or json.dumps(res)
            return res if isinstance(res, str) else json.dumps(res)

        reg.register(
            Skill(
                name=skill_name,
                description=tool.get("description", f"MCP tool {raw_name} from {server_name}"),
                params=params,
                handler=_handler,
                tags=["mcp", server_name],
            )
        )
        registered.append(skill_name)

    return registered


class MCPStdioClient:
    """Minimal async JSON-RPC 2.0 client for stdio MCP servers."""

    def __init__(self, command: str, args: Optional[list[str]] = None, env: Optional[dict[str, str]] = None):
        self.command = command
        self.args = args or []
        self.env = env
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._next_id = 1

    async def __aenter__(self) -> "MCPStdioClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def connect(self) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            self.command,
            *self.args,
            env=self.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "parmana", "version": "1.0"},
            },
        )
        await self._notify("notifications/initialized", {})

    async def close(self) -> None:
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                self._proc.kill()
                await self._proc.wait()

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._proc and self._proc.stdin
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n"
        self._proc.stdin.write(msg.encode("utf-8"))
        await self._proc.stdin.drain()

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        assert self._proc and self._proc.stdin and self._proc.stdout
        req_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

        while True:
            line = await self._proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server closed stdout unexpectedly")
            msg = json.loads(line.decode("utf-8"))
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                raise RuntimeError(f"MCP error: {msg['error']}")
            return msg.get("result", {})

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._request("tools/list", {})
        return res.get("tools", [])

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return await self._request("tools/call", {"name": name, "arguments": arguments})

    async def register_into(
        self,
        server_name: str,
        target_registry: Optional[SkillRegistry] = None,
    ) -> list[str]:
        tools = await self.list_tools()
        return register_mcp_tools(server_name, tools, self.call_tool, target_registry=target_registry)
