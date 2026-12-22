"""Parmana — Persistent Chat Thread Store.

Saves conversation threads as JSON files under ./data/threads/ so chats
survive app restarts and can be resumed with full SessionMemory context.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from Memory.session_memory import SessionMemory


def _derive_title(text: str, max_len: int = 44) -> str:
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return "New Chat"
    return clean if len(clean) <= max_len else clean[: max_len - 1].rstrip() + "…"


class ThreadStore:
    def __init__(self, base_dir: str | Path = "data/threads"):
        self._dir = Path(os.path.expanduser(str(base_dir)))
        self._dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, thread_id: str) -> Path:
        safe_id = "".join(ch for ch in thread_id if ch.isalnum() or ch in ("-", "_"))
        if not safe_id:
            raise ValueError("Invalid thread ID")
        return self._dir / f"{safe_id}.json"

    def _write(self, data: dict[str, Any]) -> None:
        target = self._path_for(data["id"])
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)

    def create_thread(self, title: str = "New Chat", provider: str = "") -> dict[str, Any]:
        now = time.time()
        thread = {
            "id": uuid.uuid4().hex[:12],
            "title": title,
            "created_at": now,
            "updated_at": now,
            "provider": provider,
            "messages": [],
        }
        self._write(thread)
        return thread

    def get_thread(self, thread_id: str) -> Optional[dict[str, Any]]:
        path = self._path_for(thread_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def append_turn(
        self,
        thread_id: str,
        user_text: str,
        assistant_reply: str,
        provider: str = "",
        model: str = "",
        tool_calls: Optional[list[str]] = None,
        latency_ms: float = 0.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        image_path: Optional[str] = None,
        proofs: Optional[list[dict[str, Any]]] = None,
        verified: bool = False,
        agreement_score: Optional[float] = None,
    ) -> dict[str, Any]:
        thread = self.get_thread(thread_id) or {
            "id": thread_id,
            "title": _derive_title(user_text),
            "created_at": time.time(),
            "updated_at": time.time(),
            "provider": provider,
            "messages": [],
        }
        msgs = thread.setdefault("messages", [])
        if not msgs or thread.get("title") in ("", "New Chat"):
            thread["title"] = _derive_title(user_text)

        user_entry: dict[str, Any] = {"role": "user", "text": user_text}
        if image_path:
            user_entry["image_path"] = image_path
        msgs.append(user_entry)

        assistant_entry: dict[str, Any] = {
            "role": "assistant",
            "text": assistant_reply,
            "provider": provider,
            "model": model,
            "tool_calls": tool_calls or [],
            "latency_ms": round(latency_ms, 1),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        if proofs:
            assistant_entry["proofs"] = proofs
        if verified:
            assistant_entry["verified"] = True
        if agreement_score is not None:
            assistant_entry["agreement_score"] = agreement_score
        msgs.append(assistant_entry)
        thread["updated_at"] = time.time()
        if provider:
            thread["provider"] = provider
        self._write(thread)
        return thread

    def list_threads(self, limit: int = 40) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for path in self._dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                msgs = data.get("messages") or []
                items.append({
                    "id": data["id"],
                    "title": data.get("title") or "New Chat",
                    "updated_at": float(data.get("updated_at", 0.0)),
                    "provider": data.get("provider", ""),
                    "message_count": len(msgs),
                })
            except Exception:
                continue
        items.sort(key=lambda x: x["updated_at"], reverse=True)
        return items[:limit]

    def delete_thread(self, thread_id: str) -> bool:
        path = self._path_for(thread_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def restore_session(self, thread_id: str, session: SessionMemory) -> Optional[dict[str, Any]]:
        thread = self.get_thread(thread_id)
        if not thread:
            return None
        session.clear(keep_system=True)
        for msg in thread.get("messages", []):
            role = msg.get("role")
            text = msg.get("text", "")
            if role == "user":
                session.add_user(text)
            elif role == "assistant":
                session.add_assistant(
                    content=text,
                    provider=msg.get("provider", ""),
                    model=msg.get("model", ""),
                    input_tokens=int(msg.get("input_tokens") or 0),
                    output_tokens=int(msg.get("output_tokens") or 0),
                )
        return thread
