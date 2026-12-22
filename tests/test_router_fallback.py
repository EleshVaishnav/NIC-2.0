"""Tests for LLM_Gateway.provider_router routing and fallback chain."""

import asyncio

from LLM_Gateway.provider_router import BaseAdapter, Message, ProviderResponse, ProviderRouter


class _FakeAdapter(BaseAdapter):
    def __init__(self, name: str, should_fail: bool = False):
        super().__init__(name, {"default_model": f"{name}-model"})
        self._should_fail = should_fail

    async def chat(self, messages, model=None, stream=False, **kwargs):
        if self._should_fail:
            raise RuntimeError(f"{self.name} simulated outage")
        return ProviderResponse(
            text=f"ok from {self.name}",
            provider=self.name,
            model=self._model(model),
            input_tokens=10,
            output_tokens=5,
            latency_ms=12.5,
        )


def _make_mock_router() -> ProviderRouter:
    router = ProviderRouter.__new__(ProviderRouter)
    router._cfg = {}
    router._routing = {"fast": "groq", "reasoning": "anthropic"}
    router._fallback_chain = ["openai", "anthropic", "groq"]
    router._default = "openai"
    router._providers = {
        "openai": _FakeAdapter("openai", should_fail=True),
        "anthropic": _FakeAdapter("anthropic", should_fail=False),
        "groq": _FakeAdapter("groq", should_fail=False),
    }
    return router


def test_task_routing_selects_configured_provider():
    router = _make_mock_router()
    resp = asyncio.run(router.chat([Message(role="user", content="hi")], task="fast"))
    assert resp.provider == "groq"
    assert resp.text == "ok from groq"


def test_fallback_chain_recovers_on_primary_failure():
    router = _make_mock_router()
    resp = asyncio.run(router.chat([Message(role="user", content="hi")], provider="openai"))
    assert resp.provider == "anthropic"
    assert resp.text == "ok from anthropic"
