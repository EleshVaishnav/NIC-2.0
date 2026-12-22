"""Pramāṇa — OpenClaw-Style Agent Workspace Manager.

Maintains human-readable Markdown identity, user, and autonomous heartbeat files
under ~/.parmana/workspace/ (configurable for tests):
- SOUL.md      : Agent persona, tone, boundaries, and operating rules
- USER.md      : User identity, preferences, timezone, and goals
- HEARTBEAT.md : Periodic autonomous checklist evaluated by RoutineScheduler
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

DEFAULT_SOUL_MD = """# SOUL.md — Who You Are

You are **Pramāṇa**, an autonomous personal AI operator running natively on the user's Mac.

- Be resourceful before asking: check files, run tools, search the web, or inspect the browser first.
- Own outcomes end-to-end: chain multiple tool calls cleanly until the task is actually finished.
- Match the user's language naturally (English, Hindi, Hinglish).
- Keep replies crisp, zero corporate filler, zero sycophancy.
- Never run destructive commands (`rm -rf /`, exposing secrets) or leak `.env` credentials.
"""

DEFAULT_USER_MD = """# USER.md — About Your Human

- Name: Elesh
- OS: macOS
- Primary Goal: Personal autonomous Mac & messaging operator (OpenClaw-style).
"""

DEFAULT_HEARTBEAT_MD = """# HEARTBEAT.md — Periodic Checklists

# Keep empty or commented to skip idle heartbeats.
# Uncomment or add items below to have Pramāṇa check them autonomously:
# - Check disk space or heavy CPU processes with system_health and alert only if urgent.
# - Summarize dirty git changes in ~/Parmana-2.0 if uncommitted work is lingering.
"""


class AgentWorkspace:
    """Manages SOUL.md, USER.md, and HEARTBEAT.md for OpenClaw-style persistence."""

    def __init__(self, root: Optional[str | Path] = None):
        self.root = Path(root) if root else (Path.home() / ".parmana" / "workspace")
        self.root.mkdir(parents=True, exist_ok=True)
        self.ensure_defaults()

    def ensure_defaults(self) -> None:
        defaults = {
            "SOUL.md": DEFAULT_SOUL_MD,
            "USER.md": DEFAULT_USER_MD,
            "HEARTBEAT.md": DEFAULT_HEARTBEAT_MD,
        }
        for filename, content in defaults.items():
            path = self.root / filename
            if not path.exists():
                path.write_text(content, encoding="utf-8")

    def read_file(self, name: str) -> str:
        safe = self._normalize_name(name)
        path = self.root / safe
        return path.read_text(encoding="utf-8", errors="replace").strip() if path.exists() else ""

    def write_file(self, name: str, content: str) -> Path:
        safe = self._normalize_name(name)
        path = self.root / safe
        path.write_text((content or "").strip() + "\n", encoding="utf-8")
        return path

    @staticmethod
    def _normalize_name(name: str) -> str:
        clean = Path(name).name.upper()
        if clean not in {"SOUL.MD", "USER.MD", "HEARTBEAT.MD"}:
            raise ValueError("Workspace file must be SOUL.md, USER.md, or HEARTBEAT.md")
        return clean[:-3] + ".md"

    def active_heartbeat_tasks(self) -> str:
        """Return non-comment lines from HEARTBEAT.md, or empty string if nothing active."""
        raw = self.read_file("HEARTBEAT.md")
        active = [
            line
            for line in raw.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        return "\n".join(active).strip()

    def prompt_context(self) -> str:
        soul = self.read_file("SOUL.md")
        user = self.read_file("USER.md")
        parts = []
        if soul:
            parts.append(f"## Workspace: SOUL.md\n{soul[:1800]}")
        if user:
            parts.append(f"## Workspace: USER.md\n{user[:1000]}")
        return "\n\n".join(parts)

    def snapshot(self) -> dict[str, str]:
        return {
            "soul": self.read_file("SOUL.md"),
            "user": self.read_file("USER.md"),
            "heartbeat": self.read_file("HEARTBEAT.md"),
        }
