"""JSON-lines stdin/stdout bridge for the native macOS SwiftUI app."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from core.agent import Agent
from core.scheduler import RoutineScheduler
from core.setup_wizard import (
    PROVIDER_SPECS,
    has_configured_provider,
    is_placeholder_value,
    read_env_dict,
    upsert_env_vars,
)
from Memory.thread_store import ThreadStore
from Skills.md_skills import discover_md_skills, install_md_skill


@dataclass
class BridgeState:
    thread_store: Optional[ThreadStore] = None
    active_thread_id: Optional[str] = None
    telegram_proc: Optional[subprocess.Popen] = None
    wa_proc: Optional[subprocess.Popen] = None
    scheduler: Optional[RoutineScheduler] = None
    active_chat_task: Optional[asyncio.Task] = None
    active_chat_req_id: Any = None

    def telegram_running(self) -> bool:
        return self.telegram_proc is not None and self.telegram_proc.poll() is None

    def start_telegram(self, env_path: str | Path = ".env") -> None:
        self.stop_telegram()
        env_vals = read_env_dict(env_path)
        token = env_vals.get("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
        if is_placeholder_value(token):
            raise ValueError("Set TELEGRAM_BOT_TOKEN before starting Telegram bot.")
        child_env = {**os.environ, **{k: v for k, v in env_vals.items() if v}}
        self.telegram_proc = subprocess.Popen(
            [sys.executable, "-W", "ignore", "main.py", "telegram"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=child_env,
        )

    def stop_telegram(self) -> None:
        if self.telegram_proc is not None and self.telegram_proc.poll() is None:
            self.telegram_proc.terminate()
            try:
                self.telegram_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.telegram_proc.kill()
        self.telegram_proc = None

    def wa_running(self) -> bool:
        return self.wa_proc is not None and self.wa_proc.poll() is None

    def start_wa_bridge(self, env_path: str | Path = ".env") -> None:
        self.stop_wa_bridge()
        bridge_dir = Path.cwd() / "whatsapp_bridge"
        bridge_js = bridge_dir / "bridge.mjs"
        if not bridge_js.exists():
            raise ValueError("whatsapp_bridge/bridge.mjs not found.")
        import shutil
        node_bin = os.getenv("NODE_BIN") or shutil.which("node") or (
            "/opt/homebrew/bin/node" if sys.platform == "darwin" and Path("/opt/homebrew/bin/node").exists() else "node"
        )
        env_vals = read_env_dict(env_path)
        child_env = {**os.environ, **{k: v for k, v in env_vals.items() if v is not None}}
        log_path = Path.home() / ".parmana" / "wa_bridge.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(log_path, "ab")
        popen_kwargs: dict[str, Any] = {
            "cwd": str(bridge_dir),
            "stdout": log_fh,
            "stderr": log_fh,
            "env": child_env,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        self.wa_proc = subprocess.Popen([node_bin, str(bridge_js)], **popen_kwargs)

    def stop_wa_bridge(self) -> None:
        if self.wa_proc is not None and self.wa_proc.poll() is None:
            self.wa_proc.terminate()
            try:
                self.wa_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.wa_proc.kill()
        self.wa_proc = None


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _keys_status(env_path: str | Path = ".env") -> list[dict[str, Any]]:
    file_env = read_env_dict(env_path)
    items: list[dict[str, Any]] = []
    for pid, label, env_var, hint in PROVIDER_SPECS:
        configured = True if env_var is None else not is_placeholder_value(file_env.get(env_var))
        items.append({
            "id": pid,
            "label": label,
            "env_var": env_var or "",
            "hint": hint,
            "configured": configured,
        })
    return items


def build_status_payload(
    agent: Agent,
    env_path: str | Path = ".env",
    state: Optional[BridgeState] = None,
) -> dict[str, Any]:
    s = agent.status()
    provider = s["provider"]
    try:
        active_model = agent._router.get(provider).default_model
    except Exception:
        active_model = ""
    file_env = read_env_dict(env_path)
    tg_token = file_env.get("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    wa_running = state.wa_running() if state else False
    wa_state = "starting" if wa_running else "offline"
    wa_has_qr = False
    if wa_running:
        try:
            import urllib.request
            with urllib.request.urlopen("http://127.0.0.1:8765/status", timeout=0.35) as resp:
                wa_json = json.loads(resp.read().decode("utf-8"))
                wa_state = str(wa_json.get("status") or wa_state)
                wa_has_qr = bool(wa_json.get("hasQr", False))
        except Exception:
            pass
    return {
        "event": "status",
        "provider": provider,
        "model": active_model,
        "providers_loaded": s["providers_loaded"],
        "routing": agent._cfg.get("routing", {}),
        "skills": s["skills"],
        "session_turns": s.get("session_turns", 0),
        "vector_chunks": s.get("vector_chunks", 0),
        "stream": agent._stream,
        "env_configured": has_configured_provider(env_path),
        "provider_specs": _keys_status(env_path),
        "active_thread_id": state.active_thread_id if state else None,
        "telegram_configured": not is_placeholder_value(tg_token),
        "telegram_running": state.telegram_running() if state else False,
        "telegram_allowed_ids": file_env.get("TELEGRAM_ALLOWED_USER_IDS", ""),
        "routines": state.scheduler.list_routines() if (state and state.scheduler) else [],
        "user_memory": agent._user_memory.read_memory() if hasattr(agent, "_user_memory") else "",
        "workspace": agent._workspace.snapshot() if hasattr(agent, "_workspace") else {"soul": "", "user": "", "heartbeat": ""},
        "gmail_email": file_env.get("GMAIL_EMAIL") or os.getenv("GMAIL_EMAIL", ""),
        "gmail_configured": not is_placeholder_value(file_env.get("GMAIL_APP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD")),
        "default_country_code": file_env.get("DEFAULT_COUNTRY_CODE") or os.getenv("DEFAULT_COUNTRY_CODE", "91"),
        "wa_running": wa_running,
        "wa_state": wa_state,
        "wa_has_qr": wa_has_qr,
        "wa_allowed_jids": file_env.get("WA_ALLOWED_SEND_JIDS") or os.getenv("WA_ALLOWED_SEND_JIDS", ""),
        "wa_allow_external": (file_env.get("WA_ALLOW_EXTERNAL_SEND") or os.getenv("WA_ALLOW_EXTERNAL_SEND", "0")) == "1",
    }


def _emit_threads(state: Optional[BridgeState], req_id: Any = None) -> None:
    threads = state.thread_store.list_threads() if (state and state.thread_store) else []
    payload: dict[str, Any] = {
        "event": "threads",
        "threads": threads,
        "active_thread_id": state.active_thread_id if state else None,
    }
    if req_id is not None:
        payload["id"] = req_id
    _emit(payload)


async def handle_command(
    agent: Agent,
    req: dict[str, Any],
    env_path: str | Path = ".env",
    state: Optional[BridgeState] = None,
) -> None:
    cmd = req.get("cmd", "")
    req_id = req.get("id")

    try:
        if cmd == "status":
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "list_routines":
            routines = state.scheduler.list_routines() if (state and state.scheduler) else []
            _emit({"event": "routines", "id": req_id, "routines": routines})
            return

        if cmd == "toggle_routine":
            if not state or not state.scheduler:
                raise ValueError("Scheduler unavailable")
            updated = state.scheduler.set_enabled(str(req["name"]), bool(req.get("enabled", False)))
            _emit({"event": "routines", "id": req_id, "routines": state.scheduler.list_routines(), "updated": updated})
            return

        if cmd == "run_routine":
            if not state or not state.scheduler:
                raise ValueError("Scheduler unavailable")
            rname = str(req["name"])
            res = await state.scheduler.run_routine(rname)
            _emit({"event": "routines", "id": req_id, "routines": state.scheduler.list_routines(), "updated": res})
            return

        if cmd == "install_skill":
            source = str(req.get("source") or "").strip()
            spec = await asyncio.to_thread(install_md_skill, source, None, agent._registry)
            payload = build_status_payload(agent, env_path=env_path, state=state)
            payload["installed_skill"] = spec.name
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "export_trace":
            if not state or not state.thread_store or not state.active_thread_id:
                raise ValueError("No active saved chat thread to export.")
            thread = state.thread_store.get_thread(state.active_thread_id)
            if not thread:
                raise ValueError("Thread not found.")
            lines = [
                f"# Pramāṇa Session Trace — {thread.get('title', 'Untitled')}",
                f"- Thread ID: `{thread['id']}`",
                f"- Provider: `{thread.get('provider', 'unknown')}`",
                "",
            ]
            for m in thread.get("messages", []):
                role = m.get("role", "assistant").upper()
                lines.append(f"## {role}")
                lines.append(m.get("text", ""))
                if m.get("tool_calls"):
                    lines.append(f"- Tools: `{', '.join(m['tool_calls'])}`")
                if m.get("proofs"):
                    lines.append("- Proof Receipts:")
                    for pr in m["proofs"]:
                        mark = "✓" if pr.get("verified") else "✗"
                        lines.append(f"  - {mark} `{pr.get('kind')}:{pr.get('label')}` ({pr.get('latency_ms')}ms)")
                if m.get("latency_ms"):
                    lines.append(f"- Latency: `{m['latency_ms']}ms`")
                lines.append("")
            out_dir = Path.home() / "Downloads"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"pramana-trace-{thread['id']}-{int(time.time())}.md"
            out_path.write_text("\n".join(lines), encoding="utf-8")
            _emit({"event": "trace_exported", "id": req_id, "path": str(out_path)})
            return

        if cmd == "list_threads":
            _emit_threads(state, req_id=req_id)
            return

        if cmd == "new_thread":
            agent.clear_session()
            if state:
                state.active_thread_id = None
            _emit_threads(state, req_id=req_id)
            _emit(build_status_payload(agent, env_path=env_path, state=state))
            return

        if cmd == "load_thread":
            if not state or not state.thread_store:
                raise ValueError("Thread store not enabled")
            thread_id = str(req.get("thread_id") or "").strip()
            session = getattr(agent, "_session", None)
            thread = (
                state.thread_store.restore_session(thread_id, session)
                if session is not None
                else state.thread_store.get_thread(thread_id)
            )
            if not thread:
                raise ValueError(f"Thread not found: {thread_id}")
            state.active_thread_id = thread_id
            _emit({"event": "thread_loaded", "id": req_id, "thread": thread})
            _emit(build_status_payload(agent, env_path=env_path, state=state))
            return

        if cmd == "delete_thread":
            if state and state.thread_store:
                thread_id = str(req.get("thread_id") or "").strip()
                state.thread_store.delete_thread(thread_id)
                if state.active_thread_id == thread_id:
                    state.active_thread_id = None
                    agent.clear_session()
            _emit_threads(state, req_id=req_id)
            _emit(build_status_payload(agent, env_path=env_path, state=state))
            return

        if cmd == "save_telegram":
            updates: dict[str, str] = {}
            token = str(req.get("token") or "").strip()
            allowed_ids = str(req.get("allowed_user_ids") or "").strip()
            if token:
                updates["TELEGRAM_BOT_TOKEN"] = token
                os.environ["TELEGRAM_BOT_TOKEN"] = token
            if "allowed_user_ids" in req:
                updates["TELEGRAM_ALLOWED_USER_IDS"] = allowed_ids
                os.environ["TELEGRAM_ALLOWED_USER_IDS"] = allowed_ids
            if updates:
                upsert_env_vars(updates, env_path=env_path)
            if state and state.telegram_running():
                state.start_telegram(env_path=env_path)
            payload = build_status_payload(agent, env_path=env_path, state=state)
            payload["saved"] = True
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "save_mail_config":
            updates: dict[str, str] = {}
            gmail_email = str(req.get("email") or "").strip()
            gmail_pw = str(req.get("app_password") or "").strip()
            cc = str(req.get("country_code") or "").strip()
            if gmail_email:
                updates["GMAIL_EMAIL"] = gmail_email
                os.environ["GMAIL_EMAIL"] = gmail_email
            if gmail_pw:
                updates["GMAIL_APP_PASSWORD"] = gmail_pw
                os.environ["GMAIL_APP_PASSWORD"] = gmail_pw
            if cc:
                updates["DEFAULT_COUNTRY_CODE"] = cc
                os.environ["DEFAULT_COUNTRY_CODE"] = cc
            if "wa_allowed_jids" in req:
                wa_jids = str(req.get("wa_allowed_jids") or "").strip()
                updates["WA_ALLOWED_SEND_JIDS"] = wa_jids
                os.environ["WA_ALLOWED_SEND_JIDS"] = wa_jids
            if "wa_allow_external" in req:
                wa_ext = "1" if bool(req.get("wa_allow_external")) else "0"
                updates["WA_ALLOW_EXTERNAL_SEND"] = wa_ext
                os.environ["WA_ALLOW_EXTERNAL_SEND"] = wa_ext
            if updates:
                upsert_env_vars(updates, env_path=env_path)
            payload = build_status_payload(agent, env_path=env_path, state=state)
            payload["saved"] = True
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "wa_control":
            if not state:
                raise ValueError("Bridge state unavailable")
            action = str(req.get("action") or "").strip().lower()
            if action == "start":
                state.start_wa_bridge(env_path=env_path)
                await asyncio.sleep(0.8)
            elif action == "stop":
                state.stop_wa_bridge()
            elif action == "relink":
                if not state.wa_running():
                    state.start_wa_bridge(env_path=env_path)
                    await asyncio.sleep(0.8)
                try:
                    import urllib.request
                    r = urllib.request.Request("http://127.0.0.1:8765/relink", data=b"{}", method="POST")
                    with urllib.request.urlopen(r, timeout=3.0):
                        pass
                except Exception:
                    pass
                await asyncio.sleep(1.5)
            elif action == "refresh":
                pass
            else:
                raise ValueError(f"Unknown WhatsApp bridge action: {action}")
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "telegram_control":
            if not state:
                raise ValueError("Bridge state unavailable")
            action = str(req.get("action") or "").strip().lower()
            if action == "start":
                state.start_telegram(env_path=env_path)
            elif action == "stop":
                state.stop_telegram()
            else:
                raise ValueError(f"Unknown telegram action: {action}")
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "set_provider":
            provider = str(req["provider"])
            model = req.get("model") or None
            agent.set_provider(provider, model=model)
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "set_task":
            task = str(req["task"])
            routing = agent._cfg.get("routing", {})
            if task not in routing:
                raise ValueError(f"Unknown task '{task}'")
            agent.set_provider(routing[task])
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "save_settings":
            updates: dict[str, str] = {}
            default_provider = str(req.get("default_provider") or "").strip()
            if default_provider:
                updates["DEFAULT_PROVIDER"] = default_provider
            for k, v in (req.get("keys") or {}).items():
                val = str(v).strip()
                if val:
                    updates[str(k)] = val
            if updates:
                upsert_env_vars(updates, env_path=env_path)
                for k, v in updates.items():
                    os.environ[k] = v
            if "stream" in req:
                agent._stream = bool(req["stream"])
            agent.reload_router(provider=default_provider or None)
            payload = build_status_payload(agent, env_path=env_path, state=state)
            payload["saved"] = True
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "clear_session":
            agent.clear_session()
            if state:
                state.active_thread_id = None
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "consolidate_memory":
            if hasattr(agent, "consolidate_memory"):
                await agent.consolidate_memory()
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "save_user_memory":
            if hasattr(agent, "_user_memory"):
                agent._user_memory.write_memory(str(req.get("content") or ""))
            payload = build_status_payload(agent, env_path=env_path, state=state)
            payload["saved"] = True
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "save_workspace":
            if hasattr(agent, "_workspace"):
                fname = str(req.get("file") or "").strip()
                content = str(req.get("content") or "")
                agent._workspace.write_file(fname, content)
            payload = build_status_payload(agent, env_path=env_path, state=state)
            payload["saved"] = True
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "run_heartbeat":
            if not state or not state.scheduler:
                raise ValueError("Scheduler unavailable")
            hb = await state.scheduler.run_heartbeat()
            _emit({"event": "heartbeat_result", "id": req_id, **hb})
            return

        if cmd == "reset_memory":
            agent.reset()
            if state:
                state.active_thread_id = None
            payload = build_status_payload(agent, env_path=env_path, state=state)
            if req_id is not None:
                payload["id"] = req_id
            _emit(payload)
            return

        if cmd == "run_skill":
            skill_name = str(req.get("skill", "")).strip()
            args = dict(req.get("args") or {})
            res = await agent._registry.call(skill_name, args)
            _emit({
                "event": "skill_result",
                "id": req_id,
                "skill": skill_name,
                "success": res.success,
                "output": str(res.output if res.success else (res.error or "Failed")),
                "latency_ms": round(res.latency_ms, 1),
            })
            return

        if cmd == "chat":
            message = str(req.get("message", "")).strip()
            image: Optional[str] = req.get("image") or None
            if not message and not image:
                raise ValueError("Empty message")

            def _on_token(delta: str) -> None:
                _emit({"event": "token", "id": req_id, "delta": delta})

            def _on_tool(phase: str, tool: str, success: Optional[bool]) -> None:
                payload: dict[str, Any] = {
                    "event": "tool_event",
                    "id": req_id,
                    "phase": phase,
                    "tool": tool,
                }
                if success is not None:
                    payload["success"] = success
                _emit(payload)

            run_kwargs: dict[str, Any] = {
                "user_input": message or "Describe this image.",
                "image": image,
                "stream": agent._stream if not image else False,
                "on_token": _on_token if (agent._stream and not image) else None,
            }
            sig_params = inspect.signature(agent.run).parameters
            if "on_tool" in sig_params:
                run_kwargs["on_tool"] = _on_tool
            if "verify" in sig_params and req.get("verify"):
                run_kwargs["verify"] = True

            result = await agent.run(**run_kwargs)
            tool_names = [tc.get("tool", "") for tc in result.tool_calls]
            proofs = getattr(result, "proofs", []) or []
            verified = bool(getattr(result, "verified", False))
            agreement_score = getattr(result, "agreement_score", None)

            if state and state.thread_store:
                if not state.active_thread_id:
                    created = state.thread_store.create_thread(provider=result.provider)
                    state.active_thread_id = created["id"]
                state.thread_store.append_turn(
                    thread_id=state.active_thread_id,
                    user_text=message or "Analyze attached image",
                    assistant_reply=result.reply,
                    provider=result.provider,
                    model=result.model,
                    tool_calls=tool_names,
                    latency_ms=result.latency_ms,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    image_path=image if isinstance(image, str) else None,
                    proofs=proofs,
                    verified=verified,
                    agreement_score=agreement_score,
                )

            _emit({
                "event": "done",
                "id": req_id,
                "reply": result.reply,
                "provider": result.provider,
                "model": result.model,
                "tool_calls": tool_names,
                "proofs": proofs,
                "verified": verified,
                "agreement_score": agreement_score,
                "latency_ms": round(result.latency_ms, 1),
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "was_streamed": result.was_streamed,
                "thread_id": state.active_thread_id if state else None,
            })
            if state and state.thread_store:
                _emit_threads(state)
            return

        if cmd == "bench":
            from LLM_Gateway.provider_router import BaseAdapter, Message, ProviderResponse

            sim = bool(req.get("sim", True))
            prompt = str(req.get("prompt") or "Explain threads vs asyncio in one sentence.")
            targets = [p for p in ("gemini", "openai", "anthropic", "groq") if p in agent.providers]

            async def _probe(name: str) -> dict[str, Any]:
                if sim:
                    idx = targets.index(name)
                    await asyncio.sleep(0.015 * (idx + 1))
                    return {
                        "provider": name,
                        "model": f"{name}-sim",
                        "latency_ms": round(15.0 * (idx + 1), 1),
                        "tokens": "16/22",
                        "status": "OK",
                    }
                try:
                    resp: ProviderResponse = await agent._router.get(name).chat(
                        [Message(role="user", content=prompt)], stream=False
                    )
                    return {
                        "provider": name,
                        "model": resp.model,
                        "latency_ms": round(resp.latency_ms, 1),
                        "tokens": f"{resp.input_tokens}/{resp.output_tokens}",
                        "status": "OK",
                    }
                except Exception as e:
                    return {
                        "provider": name,
                        "model": "-",
                        "latency_ms": 0.0,
                        "tokens": "-",
                        "status": f"ERR: {str(e)[:60]}",
                    }

            rows = await asyncio.gather(*(_probe(n) for n in targets))
            _emit({"event": "bench", "id": req_id, "rows": rows})
            return

        raise ValueError(f"Unknown command: {cmd}")
    except asyncio.CancelledError:
        _emit({"event": "cancelled", "id": req_id})
    except Exception as e:
        _emit({"event": "error", "id": req_id, "error": str(e)})


async def run_bridge_loop(config_path: str = "config.yaml", env_path: str = ".env") -> None:
    """Read newline-delimited JSON commands from stdin and emit JSON events on stdout."""
    agent = Agent(config_path=config_path)
    scheduler = RoutineScheduler(agent=agent, on_event=_emit)
    scheduler.start()
    state = BridgeState(thread_store=ThreadStore(), scheduler=scheduler)
    if (Path.home() / ".parmana" / "wa_auth" / "creds.json").exists():
        try:
            state.start_wa_bridge(env_path=env_path)
        except Exception:
            pass
    _emit(build_status_payload(agent, env_path=env_path, state=state))
    _emit_threads(state)

    async def _post_warmup_status() -> None:
        vec = getattr(agent, "_vector", None)
        ev = getattr(vec, "_ready_event", None)
        if ev is not None and not ev.is_set():
            await asyncio.to_thread(ev.wait, 10.0)
            _emit(build_status_payload(agent, env_path=env_path, state=state))

    warmup_task = asyncio.create_task(_post_warmup_status())
    loop = asyncio.get_running_loop()
    try:
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                if state.active_chat_task and not state.active_chat_task.done():
                    await state.active_chat_task
                break
            raw = line.strip()
            if not raw:
                continue
            try:
                req = json.loads(raw)
            except json.JSONDecodeError as e:
                _emit({"event": "error", "error": f"Invalid JSON: {e}"})
                continue

            cmd = req.get("cmd", "")
            if cmd == "cancel":
                if state.active_chat_task and not state.active_chat_task.done():
                    state.active_chat_task.cancel()
                else:
                    _emit({"event": "cancelled", "id": req.get("id")})
                continue

            if cmd == "chat":
                if state.active_chat_task and not state.active_chat_task.done():
                    await state.active_chat_task
                state.active_chat_req_id = req.get("id")
                state.active_chat_task = asyncio.create_task(
                    handle_command(agent, req, env_path=env_path, state=state)
                )
                continue

            await handle_command(agent, req, env_path=env_path, state=state)
    finally:
        if not warmup_task.done():
            warmup_task.cancel()
        if state.active_chat_task and not state.active_chat_task.done():
            state.active_chat_task.cancel()
        scheduler.stop()
        state.stop_telegram()
        state.stop_wa_bridge()
