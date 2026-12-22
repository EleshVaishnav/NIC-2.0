"""Tests for Skills.mcp_bridge tool registration and invocation."""

import asyncio

from Skills.mcp_bridge import register_mcp_tools
from Skills.registry import SkillRegistry


def test_register_mcp_tools_bridges_schema_and_calls():
    reg = SkillRegistry()
    mcp_tools = [
        {
            "name": "search_issues",
            "description": "Search GitHub issues.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search text"},
                    "limit": {"type": "integer", "default": 5},
                },
                "required": ["query"],
            },
        }
    ]

    async def fake_caller(tool_name: str, args: dict):
        return {"content": [{"type": "text", "text": f"{tool_name}:{args['query']}:{args['limit']}"}]}

    names = register_mcp_tools("github", mcp_tools, fake_caller, target_registry=reg)
    assert names == ["github__search_issues"]

    res = asyncio.run(reg.call("github__search_issues", {"query": "bug"}))
    assert res.success is True
    assert res.output == "search_issues:bug:5"
