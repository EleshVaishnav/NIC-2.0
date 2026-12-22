"""Pramāṇa — Human-Readable Long-Term User Memory (MEMORY.md + HISTORY.md).

Distills key user facts, preferences, and concise session summaries into readable
Markdown files under ./data/ and optionally syncs distilled facts into VectorMemory.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


class UserProfileMemory:
    """Manages persistent human-readable MEMORY.md and HISTORY.md files."""

    def __init__(self, data_dir: str | Path = "data"):
        self._dir = Path(data_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._running = False

    def memory_path(self, scope: str = "default") -> Path:
        safe = "".join(c for c in scope if c.isalnum() or c in ("-", "_")) or "default"
        return self._dir / ("MEMORY.md" if safe == "default" else f"MEMORY_{safe}.md")

    def history_path(self, scope: str = "default") -> Path:
        safe = "".join(c for c in scope if c.isalnum() or c in ("-", "_")) or "default"
        return self._dir / ("HISTORY.md" if safe == "default" else f"HISTORY_{safe}.md")

    def read_memory(self, scope: str = "default") -> str:
        path = self.memory_path(scope)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace").strip()

    def write_memory(self, content: str, scope: str = "default") -> None:
        with self._lock:
            self.memory_path(scope).write_text((content or "").strip() + "\n", encoding="utf-8")

    def append_history(self, entry: str, scope: str = "default") -> None:
        clean = (entry or "").strip()
        if not clean:
            return
        with self._lock:
            with open(self.history_path(scope), "a", encoding="utf-8") as f:
                f.write(clean + "\n")

    def clear(self, scope: str = "default") -> None:
        with self._lock:
            for p in (self.memory_path(scope), self.history_path(scope)):
                if p.exists():
                    p.unlink()

    def prompt_block(self, scope: str = "default", max_chars: int = 1200) -> str:
        text = self.read_memory(scope)
        if not text:
            return ""
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + "\n…"
        return f"## User Profile Memory (MEMORY.md)\n{text}"

    def parse_consolidation(self, raw_text: str, current_memory: str = "") -> tuple[str, str]:
        """Parse JSON {history_entry, memory_update} from an LLM consolidation response."""
        start = raw_text.find("{")
        end = raw_text.rfind("}") + 1
        if start == -1 or end <= start:
            raise ValueError("No JSON object found in consolidation output.")
        data = json.loads(raw_text[start:end])
        history_entry = str(data.get("history_entry") or "").strip()
        memory_update = str(data.get("memory_update") or current_memory).strip()
        return history_entry, memory_update

    async def consolidate(
        self,
        turns: list[dict[str, str]],
        llm_call: Callable[[str], Any],
        vector_store_fn: Optional[Callable[[str], Any]] = None,
        scope: str = "default",
    ) -> dict[str, Any]:
        """Distill recent conversation turns into MEMORY.md + HISTORY.md."""
        if not turns:
            return {"updated": False, "history_entry": "", "memory": self.read_memory(scope)}

        current_memory = self.read_memory(scope)
        chat_text = "\n".join(
            f"{t.get('role', 'user').upper()}: {t.get('content', '')[:400]}"
            for t in turns
            if t.get("content")
        )
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        prompt = (
            "You are Pramāṇa's memory distiller. Extract durable facts, preferences, tools, "
            "or ongoing projects about the USER (skip small talk).\n\n"
            f"## Current MEMORY.md\n{current_memory or '(empty)'}\n\n"
            f"## Recent Conversation\n{chat_text}\n\n"
            "Respond with strict JSON only:\n"
            "{\n"
            f'  "history_entry": "[{stamp}] concise 1-line session summary",\n'
            '  "memory_update": "full updated markdown bullet list of durable user facts"\n'
            "}"
        )

        try:
            raw_reply = await llm_call(prompt)
            history_entry, memory_update = self.parse_consolidation(str(raw_reply), current_memory)
            if history_entry:
                self.append_history(history_entry, scope=scope)
            changed = bool(memory_update and memory_update != current_memory)
            if changed:
                self.write_memory(memory_update, scope=scope)
                if vector_store_fn:
                    vector_store_fn(memory_update)
            return {"updated": changed, "history_entry": history_entry, "memory": self.read_memory(scope)}
        except Exception as exc:
            logger.debug(f"Memory consolidation skipped: {exc}")
            fallback_line = f"[{stamp}] {turns[-1].get('content', '')[:120]}"
            self.append_history(fallback_line, scope=scope)
            return {"updated": False, "history_entry": fallback_line, "memory": current_memory}
