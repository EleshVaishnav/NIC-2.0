# ╔══════════════════════════════════════════════════════════════════╗
# ║           PARMANA — Agent Brain Loop                             ║
# ║  Orchestrates: prompt → LLM → tool calls → response              ║
# ║  Supports streaming, multi-turn tool use, vision routing.        ║
# ╚══════════════════════════════════════════════════════════════════╝

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Optional, Union

import yaml

from core.config_loader import load_config
from core.prompt_manager import PromptManager
from core.verifier import ConsensusVerifier, ProofReceipt
from core.workspace import AgentWorkspace
from LLM_Gateway.provider_router import Message, ProviderResponse, ProviderRouter
from Memory.session_memory import SessionMemory
from Memory.user_memory import UserProfileMemory
from Memory.vector_memory import VectorMemory
from Skills.registry import SkillRegistry, registry as default_registry
from Vision.vision_handler import VisionHandler

logger = logging.getLogger(__name__)


# ── Turn Result ───────────────────────────────────────────────────────────────

@dataclass
class TurnResult:
    reply: str
    provider: str
    model: str
    tool_calls: list[dict] = field(default_factory=list)
    tool_results: list[dict] = field(default_factory=list)
    proofs: list[dict] = field(default_factory=list)
    verified: bool = False
    agreement_score: Optional[float] = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    was_streamed: bool = False


# ── Tool Call Parser ──────────────────────────────────────────────────────────
# Models emit tool calls in different formats. We support:
#   1. JSON code block:  ```json\n{"tool": "...", "args": {...}}\n```
#   2. XML-style:        <tool name="web_search"><args>{"query":"..."}</args></tool>
#   3. Plain JSON:       {"tool": "...", "args": {...}}

_JSON_BLOCK_RE = re.compile(
    r"```(?:json)?\s*(\{.*?\"tool\".*?\})\s*```",
    re.DOTALL | re.IGNORECASE,
)
_XML_TOOL_RE = re.compile(
    r'<tool\s+name=["\'](\w+)["\']>\s*<args>(.*?)</args>(?:\s*</\w+>)?',
    re.DOTALL,
)
_XML_TAG_TOOL_RE = re.compile(
    r'<tool\s+name=["\'](\w+)["\']>(.*?)</tool>',
    re.DOTALL,
)
_XML_KV_RE = re.compile(r'<(\w+)>(.*?)</\1>', re.DOTALL)
_PLAIN_JSON_RE = re.compile(
    r'\{[^{}]*"tool"\s*:\s*"(\w+)"[^{}]*\}',
    re.DOTALL,
)


def _extract_plain_json_objects(text: str) -> list[tuple[int, int, dict]]:
    """Scan text for standalone JSON objects containing a 'tool' key (supports nested args)."""
    decoder = json.JSONDecoder()
    found: list[tuple[int, int, dict]] = []
    idx = 0
    while idx < len(text):
        start = text.find("{", idx)
        if start == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, start)
            if isinstance(obj, dict) and "tool" in obj:
                found.append((start, end, obj))
            idx = end
        except json.JSONDecodeError:
            idx = start + 1
    return found


def _parse_tool_calls(text: str) -> list[dict]:
    """
    Extract tool call dicts from model output.
    Returns list of {"tool": str, "args": dict}.
    """
    calls = []

    # 1. JSON code blocks
    for match in _JSON_BLOCK_RE.finditer(text):
        try:
            obj = json.loads(match.group(1))
            if "tool" in obj:
                calls.append({"tool": obj["tool"], "args": obj.get("args", obj.get("arguments", {}))})
        except json.JSONDecodeError:
            pass

    # 2. XML-style (<tool name="..."><args>{...}</args></tool> or <tool name="..."><param>val</param></tool>)
    xml_seen = False
    for match in _XML_TOOL_RE.finditer(text):
        xml_seen = True
        tool_name = match.group(1)
        try:
            args = json.loads(match.group(2))
        except json.JSONDecodeError:
            args = {"raw": match.group(2)}
        calls.append({"tool": tool_name, "args": args})

    if not xml_seen:
        for match in _XML_TAG_TOOL_RE.finditer(text):
            tool_name = match.group(1)
            body = match.group(2).strip()
            args: dict = {}
            if body.startswith("{"):
                try:
                    parsed = json.loads(body)
                    if isinstance(parsed, dict):
                        args = parsed
                except json.JSONDecodeError:
                    args = {}
            if not args:
                for kv in _XML_KV_RE.finditer(body):
                    k, v = kv.group(1), kv.group(2).strip()
                    if v.lower() in ("true", "false"):
                        args[k] = v.lower() == "true"
                    elif v.isdigit():
                        args[k] = int(v)
                    else:
                        args[k] = v
            if args or body == "":
                calls.append({"tool": tool_name, "args": args})

    # 3. Plain JSON (only if nothing found above)
    if not calls:
        for _, _, obj in _extract_plain_json_objects(text):
            calls.append({"tool": obj["tool"], "args": obj.get("args", obj.get("arguments", {}))})

    # Deduplicate by (tool, args) identity
    seen = set()
    unique = []
    for c in calls:
        key = (c["tool"], json.dumps(c["args"], sort_keys=True))
        if key not in seen:
            seen.add(key)
            unique.append(c)

    return unique


def _strip_tool_calls(text: str) -> str:
    """Remove tool call markup from final reply."""
    text = _JSON_BLOCK_RE.sub("", text)
    text = _XML_TOOL_RE.sub("", text)
    text = _XML_TAG_TOOL_RE.sub("", text)
    for start, end, _ in reversed(_extract_plain_json_objects(text)):
        text = text[:start] + text[end:]
    return text.strip()


# ── Agent ─────────────────────────────────────────────────────────────────────

class Agent:
    """
    Parmana's reasoning loop.

    One turn:
        1. build_messages()      — inject memory + session into prompt
        2. llm.chat()            — get response (streaming or not)
        3. parse_tool_calls()    — detect tool invocations in response
        4. execute_tools()       — run each tool via SkillRegistry
        5. inject tool results   — append results, call LLM again
        6. commit()              — write turn to session + vector memory

    Repeat steps 3-5 up to `max_tool_rounds` times per user turn.
    """

    def __init__(
        self,
        config_path: str = "config.yaml",
        registry: Optional[SkillRegistry] = None,
    ):
        self._config_path = config_path
        self._cfg = load_config(config_path)

        app_cfg = self._cfg.get("app", {})
        self._default_provider: str = app_cfg.get("default_provider", "openai")
        cli_cfg = self._cfg.get("cli", {})
        self._stream: bool = cli_cfg.get("stream", True)
        self._show_provider: bool = cli_cfg.get("show_provider", True)
        self._show_tokens: bool = cli_cfg.get("show_tokens", False)

        self._max_tool_rounds: int = 12      # multi-step autonomous execution loop
        self._max_response_tokens: int = 4096

        # Core components
        self._router   = ProviderRouter(config_path)
        session_limit_raw = os.getenv("PARMANA_SESSION_LIMIT", "").strip()
        session_limit = (
            int(session_limit_raw)
            if session_limit_raw.isdigit()
            else self._cfg.get("memory", {}).get("session", {}).get("max_messages", 50)
        )
        self._session  = SessionMemory(
            max_messages=session_limit,
            include_system=True,
        )
        self._vector   = VectorMemory(config_path)
        self._user_memory = UserProfileMemory()
        self._workspace = AgentWorkspace()
        self._prompt   = PromptManager(
            session=self._session,
            vector=self._vector,
            user_memory=self._user_memory,
            workspace=self._workspace,
        )
        self._vision   = VisionHandler()
        self._registry = registry or default_registry
        allowed_skills_raw = os.getenv("PARMANA_ENABLED_SKILLS", "").strip()
        if allowed_skills_raw and registry is None:
            allowed = {s.strip() for s in allowed_skills_raw.split(",") if s.strip()}
            for name in list(self._registry.list_names(enabled_only=False)):
                if name not in allowed:
                    self._registry.disable(name)
        self._verifier = ConsensusVerifier(self._router, self._registry)

        logger.info(
            f"Agent initialized | provider={self._default_provider} "
            f"skills={self._registry.list_names()}"
        )

    # ── Public API ────────────────────────────────────────────────────────────

    async def run(
        self,
        user_input: str,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        task: Optional[str] = None,
        stream: Optional[bool] = None,
        image: Optional[Union[str, bytes]] = None,
        on_token: Optional[Callable[[str], None]] = None,
        on_tool: Optional[Callable[[str, str, Optional[bool]], None]] = None,
        verify: bool = False,
    ) -> TurnResult:
        """
        Process one user turn end-to-end.

        Args:
            user_input:  The user's message.
            provider:    Override LLM provider.
            model:       Override model.
            task:        Task hint for routing (code/reasoning/fast/etc).
            stream:      Override stream setting.
            image:       Optional image (path/URL/bytes) — triggers vision routing.
            on_token:    Callback for streaming tokens (CLI uses this for live output).

        Returns:
            TurnResult with reply, provider, model, tool info, token counts.
        """
        t0 = time.monotonic()
        should_stream = stream if stream is not None else self._stream

        # Handle image input
        if image is not None:
            return await self._vision_turn(
                user_input=user_input,
                image=image,
                provider=provider,
                model=model,
                t0=t0,
            )

        # Resolve provider + model
        active_provider = provider or self._default_provider
        active_model = model or self._router.get(active_provider).default_model

        tool_names = self._registry.list_names()
        tools_manifest = self._registry.manifest_text()

        # Build initial messages
        messages = self._prompt.build(
            user_input=user_input,
            provider=active_provider,
            model=active_model,
            tool_names=tool_names,
            tools_manifest=tools_manifest,
        )

        all_tool_calls: list[dict] = []
        all_tool_results: list[dict] = []
        proofs: list[dict] = []
        tool_cache: dict[tuple[str, str], str] = {}
        input_tokens = 0
        output_tokens = 0
        final_reply = ""

        if verify and not image:
            if on_tool:
                on_tool("start", "pramana_verify", None)
            vres = await self._verifier.verify(
                user_input=user_input,
                messages=messages,
                primary_provider=active_provider,
                primary_model=active_model,
            )
            if on_tool:
                on_tool("end", "pramana_verify", True)
            if on_token and should_stream:
                on_token(vres.reply)
            self._prompt.commit(
                user_input=user_input,
                assistant_reply=vres.reply,
                provider=vres.provider,
                model=vres.model,
                input_tokens=vres.input_tokens,
                output_tokens=vres.output_tokens,
                store_in_vector=False,
            )
            self._vector.store_turn_async("user", user_input)
            self._vector.store_turn_async("assistant", vres.reply, provider=vres.provider, model=vres.model)
            return TurnResult(
                reply=vres.reply,
                provider=vres.provider,
                model=vres.model,
                proofs=[r.to_dict() for r in vres.receipts],
                verified=True,
                agreement_score=vres.agreement_score,
                input_tokens=vres.input_tokens,
                output_tokens=vres.output_tokens,
                latency_ms=vres.latency_ms,
                was_streamed=bool(on_token and should_stream),
            )

        # ── Multi-turn tool loop ───────────────────────────────────────────────
        for round_num in range(self._max_tool_rounds + 1):

            if should_stream and on_token:
                # Stream response and collect full text
                reply_text, in_tok, out_tok = await self._stream_response(
                    messages=messages,
                    provider=active_provider,
                    model=active_model,
                    task=task,
                    on_token=on_token,
                )
            else:
                resp: ProviderResponse = await self._router.chat(
                    messages=messages,
                    provider=active_provider,
                    model=active_model,
                    task=task,
                    stream=False,
                )
                reply_text = resp.text
                in_tok     = resp.input_tokens
                out_tok    = resp.output_tokens

            input_tokens  += in_tok
            output_tokens += out_tok

            # Check for tool calls
            tool_calls = _parse_tool_calls(reply_text)

            if not tool_calls or round_num == self._max_tool_rounds:
                # No tools or max rounds hit — this is the final reply
                final_reply = _strip_tool_calls(reply_text)
                break

            # Execute tools (deduplicate identical calls in the same turn)
            tool_results_text_parts = []
            for call in tool_calls:
                cache_key = (call["tool"], json.dumps(call["args"], sort_keys=True))
                if cache_key in tool_cache:
                    tool_results_text_parts.append(
                        f"[Tool: {call['tool']} (cached)]\n{tool_cache[cache_key]}\n"
                        "(Already fetched — use this result to answer directly or pick a different tool/query.)"
                    )
                    continue
                all_tool_calls.append(call)
                if on_tool:
                    on_tool("start", call["tool"], None)
                result = await self._registry.call(call["tool"], call["args"])
                if on_tool:
                    on_tool("end", call["tool"], result.success)
                res_text = result.as_text()
                tool_cache[cache_key] = res_text
                all_tool_results.append({
                    "tool": call["tool"],
                    "args": call["args"],
                    "result": res_text,
                    "success": result.success,
                    "latency_ms": result.latency_ms,
                })
                proofs.append(
                    ProofReceipt(
                        kind="tool",
                        label=call["tool"],
                        verified=result.success,
                        latency_ms=result.latency_ms,
                        detail=res_text[:180],
                    ).to_dict()
                )
                tool_results_text_parts.append(
                    f"[Tool: {call['tool']}]\n{res_text}"
                )
                self._prompt.commit_tool_result(call["tool"], res_text)
                logger.debug(
                    f"Tool '{call['tool']}' → success={result.success} "
                    f"latency={result.latency_ms:.0f}ms"
                )

            # Inject tool results back into messages for next round
            combined_results = "\n\n".join(tool_results_text_parts)
            messages.append(Message(role="assistant", content=reply_text))
            messages.append(Message(role="user", content=f"Tool results:\n{combined_results}\n\nNow give your final answer."))

        # ── Commit turn ────────────────────────────────────────────────────────
        self._prompt.commit(
            user_input=user_input,
            assistant_reply=final_reply,
            provider=active_provider,
            model=active_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            store_in_vector=False,
        )
        self._vector.store_turn_async("user", user_input)
        self._vector.store_turn_async(
            "assistant", final_reply, provider=active_provider, model=active_model
        )

        return TurnResult(
            reply=final_reply,
            provider=active_provider,
            model=active_model,
            tool_calls=all_tool_calls,
            tool_results=all_tool_results,
            proofs=proofs,
            verified=bool(proofs and all(p.get("verified") for p in proofs)),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=(time.monotonic() - t0) * 1000,
            was_streamed=should_stream,
        )

    # ── Streaming ─────────────────────────────────────────────────────────────

    async def _stream_response(
        self,
        messages: list[Message],
        provider: str,
        model: str,
        task: Optional[str],
        on_token: Callable[[str], None],
    ) -> tuple[str, int, int]:
        """
        Stream tokens via on_token callback. Returns (full_text, in_tokens, out_tokens).
        Falls back to non-streaming if provider doesn't support it.
        """
        full_text = ""
        pending_buf = ""
        suppress_tool_stream = False

        def _maybe_emit(chunk_delta: str) -> None:
            nonlocal pending_buf, suppress_tool_stream
            if suppress_tool_stream:
                return
            combined = pending_buf + chunk_delta
            stripped = combined.lstrip()
            # If output starts like an XML or JSON tool call, buffer/suppress instead of flickering raw markup
            if not stripped:
                pending_buf = combined
                return
            if stripped.startswith(("<tool", "<tool ")) or stripped.startswith('{"tool'):
                suppress_tool_stream = True
                pending_buf = ""
                return
            if any(
                tag.startswith(stripped) and len(stripped) < len(tag)
                for tag in ("<tool", '{"tool":')
            ):
                pending_buf = combined
                return
            idx = combined.find("<tool")
            if idx != -1:
                if idx > 0:
                    on_token(combined[:idx])
                suppress_tool_stream = True
                pending_buf = ""
                return
            pending_buf = ""
            on_token(combined)

        try:
            stream = await self._router.chat(
                messages=messages,
                provider=provider,
                model=model,
                task=task,
                stream=True,
            )
            async for chunk in stream:
                if chunk.delta:
                    full_text += chunk.delta
                    _maybe_emit(chunk.delta)
            if pending_buf and not suppress_tool_stream:
                on_token(pending_buf)
            return full_text, 0, 0  # token counts not available mid-stream

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"Streaming failed ({type(e).__name__}), falling back to non-stream")
            resp = await self._router.chat(
                messages=messages,
                provider=provider,
                model=model,
                task=task,
                stream=False,
            )
            if not _parse_tool_calls(resp.text):
                on_token(resp.text)
            return resp.text, resp.input_tokens, resp.output_tokens

    # ── Vision Turn ───────────────────────────────────────────────────────────

    async def _vision_turn(
        self,
        user_input: str,
        image: Union[str, bytes],
        provider: Optional[str],
        model: Optional[str],
        t0: float,
    ) -> TurnResult:
        vision_provider = provider or self._vision._provider
        vision_model    = model    or self._vision._model

        result = await self._vision.analyze(
            image=image,
            prompt=user_input or "Describe this image.",
            provider=vision_provider,
            model=vision_model,
        )

        self._prompt.commit(
            user_input=f"[image] {user_input}",
            assistant_reply=result.text,
            provider=result.provider,
            model=result.model,
            store_in_vector=False,
        )
        self._vector.store_turn_async("user", f"[image] {user_input}")
        self._vector.store_turn_async(
            "assistant", result.text, provider=result.provider, model=result.model
        )

        return TurnResult(
            reply=result.text,
            provider=result.provider,
            model=result.model,
            latency_ms=(time.monotonic() - t0) * 1000,
        )

    # ── Control ───────────────────────────────────────────────────────────────

    def set_provider(self, provider: str, model: Optional[str] = None) -> None:
        """Switch default provider mid-session."""
        _ = self._router.get(provider)  # validates it exists
        self._default_provider = provider
        if model:
            self._router.get(provider).default_model = model
        logger.info(f"Provider switched → {provider}" + (f"/{model}" if model else ""))

    def reload_router(self, provider: Optional[str] = None) -> None:
        """Reload ProviderRouter from config/env (e.g. after updating .env keys)."""
        self._cfg = load_config(self._config_path)
        self._router = ProviderRouter(self._config_path)
        target = provider or self._cfg.get("app", {}).get("default_provider", self._default_provider)
        if target in self._router.list_providers():
            self._default_provider = target

    def clear_session(self) -> None:
        """Wipe session memory. Vector memory persists."""
        self._prompt.clear_session(keep_system=True)

    def reset(self) -> None:
        """Full reset: session, vector memory, and MEMORY.md."""
        self._prompt.clear_session(keep_system=False)
        self._vector.clear_all()
        self._user_memory.clear()

    async def consolidate_memory(self, scope: str = "default") -> dict:
        """Distill recent session turns into readable MEMORY.md + HISTORY.md and sync to Vector DB."""
        turns = [
            {"role": t.role, "content": t.content}
            for t in self._session.get_turns(last_n=12)
            if t.role in ("user", "assistant")
        ]

        async def _ask(prompt_text: str) -> str:
            resp = await self._router.chat(
                [Message(role="user", content=prompt_text)],
                provider=self._default_provider,
                stream=False,
            )
            return resp.text

        return await self._user_memory.consolidate(
            turns=turns,
            llm_call=_ask,
            vector_store_fn=lambda text: self._vector.store_turn_async("profile", text, scope=scope),
            scope=scope,
        )

    @property
    def providers(self) -> list[str]:
        return self._router.list_providers()

    @property
    def skills(self) -> list[str]:
        return self._registry.list_names()

    def status(self) -> dict:
        return {
            "provider": self._default_provider,
            "providers_loaded": self.providers,
            "skills": self.skills,
            **self._prompt.status(),
        }

    def __repr__(self) -> str:
        return (
            f"<Agent provider={self._default_provider} "
            f"skills={len(self._registry)} "
            f"session_turns={self._session.turn_count}>"
        )
