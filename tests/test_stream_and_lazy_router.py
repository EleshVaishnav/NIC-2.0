"""Tests for lazy ProviderRouter loading and tool-tag stream suppression."""

import asyncio
from pathlib import Path

from core.agent import Agent
from LLM_Gateway.provider_router import BaseAdapter, ProviderResponse, ProviderRouter, StreamChunk
from Memory.session_memory import SessionMemory
from Memory.vector_memory import VectorMemory
from core.prompt_manager import PromptManager
from Skills.registry import SkillRegistry


def test_provider_router_lazy_loads_non_default_adapters(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "app:\n"
        "  name: Pramāṇa\n"
        "  default_provider: gemini\n"
        "providers:\n"
        "  gemini:\n"
        "    enabled: true\n"
        "    adapter: GeminiAdapter\n"
        "    default_model: gemini-3.5-flash-lite\n"
        "  openai:\n"
        "    enabled: true\n"
        "    adapter: OpenAIAdapter\n"
        "    default_model: gpt-4o-mini\n",
        encoding="utf-8",
    )
    router = ProviderRouter(str(cfg))
    assert set(router.list_providers()) == {"gemini", "openai"}
    assert "gemini" in router._providers
    assert "openai" not in router._providers  # lazy until explicitly requested
    openai_adapter = router.get("openai")
    assert openai_adapter.default_model == "gpt-4o-mini"
    assert "openai" in router._providers


def test_agent_stream_suppresses_raw_tool_markup(tmp_path: Path):
    class _ToolStreamAdapter(BaseAdapter):
        def __init__(self):
            super().__init__("mock", {"default_model": "mock-1"})
            self.round = 0

        async def chat(self, messages, model=None, stream=False, **kwargs):
            self.round += 1
            if self.round == 1:
                async def _gen1():
                    yield StreamChunk(delta='<tool name="calc">')
                    yield StreamChunk(delta='<args>{"x": 1}</args></tool>')
                return _gen1()

            async def _gen2():
                yield StreamChunk(delta="Result is ")
                yield StreamChunk(delta="42.")
            return _gen2()

    router = ProviderRouter.__new__(ProviderRouter)
    router._cfg = {}
    router._routing = {}
    router._fallback_chain = []
    router._default = "mock"
    router._providers = {"mock": _ToolStreamAdapter()}

    reg = SkillRegistry()
    reg.register_fn(lambda x=1: "42", name="calc", description="calc")

    vm = VectorMemory.__new__(VectorMemory)
    vm._enabled = False
    sm = SessionMemory()
    pm = PromptManager(session=sm, vector=vm)

    agent = Agent.__new__(Agent)
    agent._config_path = "config.yaml"
    agent._cfg = {}
    agent._default_provider = "mock"
    agent._stream = True
    agent._show_provider = False
    agent._show_tokens = False
    agent._max_tool_rounds = 3
    agent._max_response_tokens = 1024
    agent._router = router
    agent._session = sm
    agent._vector = vm
    agent._user_memory = __import__("Memory.user_memory", fromlist=["UserProfileMemory"]).UserProfileMemory(data_dir=tmp_path)
    agent._prompt = pm
    agent._registry = reg
    agent._verifier = __import__("core.verifier", fromlist=["ConsensusVerifier"]).ConsensusVerifier(router, reg)

    streamed = []
    res = asyncio.run(agent.run("calc", stream=True, on_token=streamed.append))
    joined = "".join(streamed)
    assert "<tool" not in joined
    assert res.reply == "Result is 42."
