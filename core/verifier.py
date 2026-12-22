"""Pramāṇa — Proof & Cross-Model Consensus Engine.

Embodies the core thesis of Pramāṇa ("verified means of knowledge"):
1. Fans a prompt out concurrently across configured LLM providers (or runs a
   second-pass critique if only one provider is configured).
2. Runs optional deterministic tie-breaker checks via SkillRegistry (e.g. SymPy
   calculator for pure math equations).
3. Synthesizes one verified reply with auditable ProofReceipt metadata.
"""

from __future__ import annotations

import asyncio
import difflib
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from core.setup_wizard import is_placeholder_value
from LLM_Gateway.provider_router import Message, ProviderResponse, ProviderRouter
from Skills.registry import SkillRegistry

_PROVIDER_ENV_MAP: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "xai": "XAI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
}

_MATH_EXPR_RE = re.compile(r"^[\d\s\+\-\*/\^\(\)\.xX=]+$")


@dataclass
class ProofReceipt:
    kind: str  # "tool" | "consensus" | "deterministic"
    label: str
    verified: bool
    latency_ms: float = 0.0
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "verified": self.verified,
            "latency_ms": round(self.latency_ms, 1),
            "detail": self.detail,
        }


@dataclass
class VerificationResult:
    reply: str
    provider: str
    model: str
    agreement_score: float
    providers_checked: list[str] = field(default_factory=list)
    receipts: list[ProofReceipt] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0


def configured_providers(router: ProviderRouter, primary: Optional[str] = None) -> list[str]:
    """Return enabled providers that have non-placeholder API credentials (primary first)."""
    loaded = set(router.list_providers())
    ready: list[str] = []
    if primary and primary in loaded:
        ready.append(primary)
    for name, env_var in _PROVIDER_ENV_MAP.items():
        if name in loaded and name not in ready and not is_placeholder_value(os.getenv(env_var)):
            ready.append(name)
    return ready


def _pairwise_agreement(texts: list[str]) -> float:
    if len(texts) < 2:
        return 1.0
    scores = []
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            ratio = difflib.SequenceMatcher(
                None,
                texts[i].strip().lower(),
                texts[j].strip().lower(),
            ).ratio()
            scores.append(ratio)
    return round(sum(scores) / len(scores), 2) if scores else 1.0


class ConsensusVerifier:
    """Runs multi-provider cross-checks and deterministic assertions."""

    def __init__(
        self,
        router: ProviderRouter,
        registry: Optional[SkillRegistry] = None,
        max_providers: int = 3,
    ):
        self._router = router
        self._registry = registry
        self._max_providers = max_providers

    async def verify(
        self,
        user_input: str,
        messages: list[Message],
        primary_provider: str,
        primary_model: Optional[str] = None,
        timeout: float = 25.0,
    ) -> VerificationResult:
        t0 = time.monotonic()
        candidates = configured_providers(self._router, primary=primary_provider)[: self._max_providers]
        if not candidates:
            candidates = [primary_provider]

        receipts: list[ProofReceipt] = []

        async def _call_one(prov: str, custom_msgs: Optional[list[Message]] = None) -> tuple[str, Optional[ProviderResponse], Optional[str]]:
            try:
                adapter = self._router.get(prov)
                model = primary_model if prov == primary_provider and primary_model else None
                resp = await asyncio.wait_for(
                    adapter.chat(custom_msgs or messages, model=model, stream=False),
                    timeout=timeout,
                )
                return prov, resp, None
            except Exception as exc:
                return prov, None, str(exc)

        raw_results = await asyncio.gather(*(_call_one(p) for p in candidates))

        ok_responses: list[ProviderResponse] = []
        for prov, resp, err in raw_results:
            if resp and resp.text:
                ok_responses.append(resp)
                receipts.append(
                    ProofReceipt(
                        kind="consensus",
                        label=f"{prov}/{resp.model}",
                        verified=True,
                        latency_ms=resp.latency_ms,
                        detail=resp.text.strip()[:220],
                    )
                )
            else:
                receipts.append(
                    ProofReceipt(
                        kind="consensus",
                        label=prov,
                        verified=False,
                        detail=f"failed: {err or 'empty response'}",
                    )
                )

        if not ok_responses:
            raise RuntimeError("All providers failed during verification.")

        in_tok = sum(r.input_tokens for r in ok_responses)
        out_tok = sum(r.output_tokens for r in ok_responses)
        primary_resp = ok_responses[0]

        # Deterministic tie-breaker when prompt is a pure math expression
        cleaned_math = user_input.strip()
        if (
            self._registry is not None
            and self._registry.has("calculator")
            and 3 <= len(cleaned_math) <= 80
            and _MATH_EXPR_RE.match(cleaned_math)
        ):
            mode = "solve" if "=" in cleaned_math else "eval"
            calc_res = await self._registry.call("calculator", {"expression": cleaned_math, "mode": mode})
            receipts.append(
                ProofReceipt(
                    kind="deterministic",
                    label=f"calculator({mode})",
                    verified=calc_res.success,
                    latency_ms=calc_res.latency_ms,
                    detail=calc_res.as_text()[:180],
                )
            )

        # Single configured provider -> adversarial self-verification pass
        if len(ok_responses) == 1:
            critique_msgs = [
                Message(
                    role="system",
                    content=(
                        "You are an independent verifier. Check the draft answer for factual errors, "
                        "edge cases, or unsupported claims. If accurate, return the clean final answer; "
                        "if flawed, return the corrected answer concisely."
                    ),
                ),
                Message(
                    role="user",
                    content=f"Question: {user_input}\n\nDraft answer:\n{primary_resp.text}",
                ),
            ]
            _, check_resp, check_err = await _call_one(primary_resp.provider, critique_msgs)
            if check_resp and check_resp.text:
                in_tok += check_resp.input_tokens
                out_tok += check_resp.output_tokens
                agreement = _pairwise_agreement([primary_resp.text, check_resp.text])
                receipts.append(
                    ProofReceipt(
                        kind="consensus",
                        label=f"{primary_resp.provider} (2-pass self-check)",
                        verified=True,
                        latency_ms=check_resp.latency_ms,
                        detail=f"agreement={int(agreement * 100)}%",
                    )
                )
                return VerificationResult(
                    reply=check_resp.text.strip(),
                    provider=primary_resp.provider,
                    model=primary_resp.model,
                    agreement_score=agreement,
                    providers_checked=[primary_resp.provider],
                    receipts=receipts,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    latency_ms=(time.monotonic() - t0) * 1000,
                )
            elif check_err:
                receipts.append(
                    ProofReceipt(kind="consensus", label="self-check", verified=False, detail=check_err)
                )

            return VerificationResult(
                reply=primary_resp.text.strip(),
                provider=primary_resp.provider,
                model=primary_resp.model,
                agreement_score=1.0,
                providers_checked=[primary_resp.provider],
                receipts=receipts,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=(time.monotonic() - t0) * 1000,
            )

        # Multi-provider consensus synthesis
        agreement = _pairwise_agreement([r.text for r in ok_responses])
        drafts_block = "\n\n".join(
            f"[{r.provider}/{r.model}]:\n{r.text.strip()}" for r in ok_responses
        )
        synth_msgs = [
            Message(
                role="system",
                content=(
                    "Synthesize one crisp, accurate final answer from the candidate model responses. "
                    "Prefer facts agreed upon by multiple models; flag genuine disagreements briefly if critical."
                ),
            ),
            Message(
                role="user",
                content=f"Question: {user_input}\n\nCandidate responses:\n{drafts_block}",
            ),
        ]
        _, synth_resp, _ = await _call_one(primary_resp.provider, synth_msgs)
        final_text = synth_resp.text.strip() if (synth_resp and synth_resp.text) else primary_resp.text.strip()
        if synth_resp:
            in_tok += synth_resp.input_tokens
            out_tok += synth_resp.output_tokens

        return VerificationResult(
            reply=final_text,
            provider="+".join(r.provider for r in ok_responses),
            model=primary_resp.model,
            agreement_score=agreement,
            providers_checked=[r.provider for r in ok_responses],
            receipts=receipts,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=(time.monotonic() - t0) * 1000,
        )
