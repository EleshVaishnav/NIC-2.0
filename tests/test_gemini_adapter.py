"""Tests for migrated google-genai GeminiAdapter."""

import asyncio
from types import SimpleNamespace

from LLM_Gateway.provider_router import GeminiAdapter, Message


def test_gemini_adapter_maps_roles_and_system_instruction(monkeypatch):
    captured = {}

    class _FakeAsyncModels:
        async def generate_content(self, model, contents, config=None):
            captured["model"] = model
            captured["contents"] = contents
            captured["config"] = config
            return SimpleNamespace(
                text="Gemini says hi",
                usage_metadata=SimpleNamespace(prompt_token_count=11, candidates_token_count=4),
            )

    class _FakeClient:
        def __init__(self, **kwargs):
            self.aio = SimpleNamespace(models=_FakeAsyncModels())

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    adapter = GeminiAdapter("gemini", {"default_model": "gemini-2.5-flash"})
    monkeypatch.setattr(adapter._genai, "Client", _FakeClient)

    resp = asyncio.run(
        adapter.chat(
            [
                Message(role="system", content="Be concise."),
                Message(role="user", content="Hello"),
                Message(role="assistant", content="Hi"),
                Message(role="user", content="Ping"),
            ]
        )
    )

    assert resp.text == "Gemini says hi"
    assert resp.input_tokens == 11
    assert resp.output_tokens == 4
    assert captured["model"] == "gemini-2.5-flash"
    assert captured["config"].system_instruction == "Be concise."
    assert [c.role for c in captured["contents"]] == ["user", "model", "user"]
