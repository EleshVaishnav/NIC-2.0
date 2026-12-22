"""Tests for ConsensusVerifier and deterministic ProofReceipts."""

import asyncio

import Skills.calculator  # noqa: F401
from core.verifier import ConsensusVerifier
from LLM_Gateway.provider_router import BaseAdapter, Message, ProviderResponse, ProviderRouter
from Skills.registry import registry


class _StubAdapter(BaseAdapter):
    def __init__(self, name: str, reply: str):
        super().__init__(name, {"default_model": f"{name}-model"})
        self._reply = reply

    async def chat(self, messages, model=None, stream=False, **kwargs):
        return ProviderResponse(
            text=self._reply,
            provider=self.name,
            model=self._model(model),
            input_tokens=10,
            output_tokens=12,
            latency_ms=15.0,
        )


def test_consensus_verifier_cross_checks_multiple_providers_and_calculator(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")

    router = ProviderRouter.__new__(ProviderRouter)
    router._cfg = {}
    router._routing = {}
    router._fallback_chain = []
    router._default = "gemini"
    router._providers = {
        "gemini": _StubAdapter("gemini", "The roots are -2 and 2."),
        "groq": _StubAdapter("groq", "The roots are -2 and 2."),
    }

    verifier = ConsensusVerifier(router=router, registry=registry)

    res = asyncio.run(
        verifier.verify(
            user_input="x^2 - 4 = 0",
            messages=[Message(role="user", content="x^2 - 4 = 0")],
            primary_provider="gemini",
        )
    )

    assert "gemini" in res.providers_checked
    assert "groq" in res.providers_checked
    assert res.agreement_score == 1.0
    kinds = [r.kind for r in res.receipts]
    assert "consensus" in kinds
    assert "deterministic" in kinds
    det = next(r for r in res.receipts if r.kind == "deterministic")
    assert det.verified is True
