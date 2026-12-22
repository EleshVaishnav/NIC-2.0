"""Tests for Telegram PDF/attachment staging."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

from Channels.telegram import TelegramChannel
from core.agent import TurnResult
from Memory.session_memory import SessionMemory
from Memory.thread_store import ThreadStore


def test_telegram_stages_pdf_and_attaches_on_next_text(tmp_path: Path, monkeypatch):
    class _AgentStub:
        def __init__(self):
            self._session = SessionMemory()
            self.seen_prompts = []

        async def run(self, user_input: str, stream: bool = False):
            self.seen_prompts.append(user_input)
            return TurnResult(reply="Done.", provider="gemini", model="flash")

    agent = _AgentStub()
    ch = TelegramChannel.__new__(TelegramChannel)
    ch._agent = agent
    ch._threads = ThreadStore(base_dir=tmp_path / "threads")
    ch._staged_files = {}
    ch._inbox_dir = tmp_path / "inbox"
    ch._inbox_dir.mkdir(parents=True, exist_ok=True)

    saved = ch._stage_bytes("123", "Report.pdf", b"%PDF-1.4 sample")
    assert saved.exists()
    assert len(ch._staged_files["123"]) == 1

    replies = []

    class _FakeMsg:
        text = "Summarize attached PDF"

        class chat:
            @staticmethod
            async def send_action(_):
                return None

        async def reply_text(self, text, parse_mode=None):
            replies.append(text)

    update = SimpleNamespace(
        message=_FakeMsg(),
        effective_user=SimpleNamespace(id=123),
    )

    monkeypatch.setattr("Channels.telegram._is_allowed", lambda u: True)
    asyncio.run(ch._handle_text(update, SimpleNamespace()))

    assert len(agent.seen_prompts) == 1
    assert "Report.pdf" in agent.seen_prompts[0]
    assert ch._staged_files.get("123", []) == []
    assert replies and "Done." in replies[0]
