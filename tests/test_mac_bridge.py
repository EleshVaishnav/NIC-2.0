"""Tests for core.mac_bridge JSON-lines protocol."""

import asyncio
import json
from pathlib import Path

from core.agent import TurnResult
from core.mac_bridge import handle_command


class _DummyRouter:
    def get(self, name: str):
        return type("_P", (), {"default_model": f"{name}-test"})()

    def list_providers(self):
        return ["gemini", "openai", "ollama"]


class _DummyAgent:
    def __init__(self):
        self._default_provider = "gemini"
        self._cfg = {"routing": {"fast": "groq", "local": "ollama"}}
        self._stream = True
        self._router = _DummyRouter()
        self.reloaded_with = None

    def status(self):
        return {
            "provider": self._default_provider,
            "providers_loaded": ["gemini", "openai", "ollama"],
            "skills": ["calculator", "run_python"],
            "session_turns": 0,
            "vector_chunks": 0,
        }

    def set_provider(self, provider: str, model=None):
        self._default_provider = provider

    def reload_router(self, provider=None):
        self.reloaded_with = provider
        if provider:
            self._default_provider = provider

    def clear_session(self):
        pass

    def reset(self):
        pass

    @property
    def _registry(self):
        class _Reg:
            async def call(self, name, args):
                return type("_R", (), {"success": True, "output": f"{name}:ok", "error": None, "latency_ms": 2.0})()
        return _Reg()

    async def run(self, user_input: str, image=None, stream: bool = True, on_token=None):
        if on_token:
            on_token("Hello ")
            on_token("Mac")
        return TurnResult(
            reply="Hello Mac",
            provider=self._default_provider,
            model="gemini-3.5-flash-lite",
            tool_calls=[{"tool": "calculator", "args": {}}],
            latency_ms=12.3,
            input_tokens=4,
            output_tokens=2,
            was_streamed=bool(on_token),
        )


def test_mac_bridge_chat_and_save_settings(tmp_path: Path, capsys, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("DEFAULT_PROVIDER=openai\nGEMINI_API_KEY=AIza...\n", encoding="utf-8")

    agent = _DummyAgent()
    asyncio.run(handle_command(agent, {"id": 1, "cmd": "save_settings", "default_provider": "gemini", "keys": {"GEMINI_API_KEY": "AIzaSyBridge999"}}, env_path=env_file))
    asyncio.run(handle_command(agent, {"id": 2, "cmd": "chat", "message": "hi"}, env_path=env_file))

    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[0]["event"] == "status"
    assert lines[0]["saved"] is True
    assert lines[0]["env_configured"] is True
    assert lines[1] == {"event": "token", "id": 2, "delta": "Hello "}
    assert lines[2] == {"event": "token", "id": 2, "delta": "Mac"}
    assert lines[3]["event"] == "done"
    assert lines[3]["reply"] == "Hello Mac"
    assert lines[3]["tool_calls"] == ["calculator"]

    asyncio.run(handle_command(agent, {"id": 3, "cmd": "run_skill", "skill": "run_python", "args": {"code": "print(1)"}}, env_path=env_file))
    extra = json.loads(capsys.readouterr().out.strip())
    assert extra["event"] == "skill_result"
    assert extra["success"] is True
    assert extra["output"] == "run_python:ok"
