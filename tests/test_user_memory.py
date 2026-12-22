"""Tests for UserProfileMemory (MEMORY.md + HISTORY.md + LLM consolidation) and scoped VectorMemory."""

import asyncio
from pathlib import Path

from core.prompt_manager import PromptManager
from Memory.session_memory import SessionMemory
from Memory.user_memory import UserProfileMemory
from Memory.vector_memory import VectorMemory


def test_user_profile_memory_consolidates_and_injects_into_prompt(tmp_path: Path):
    mem = UserProfileMemory(data_dir=tmp_path)
    assert mem.read_memory() == ""

    synced = []

    async def fake_llm(prompt: str) -> str:
        return (
            '{"history_entry": "[2026-12-16 23:45] User is building Pramana in Python & Swift.", '
            '"memory_update": "- Name: Elesh\\n- Building: Pramāṇa AI Harness (Python + SwiftUI)"}'
        )

    res = asyncio.run(
        mem.consolidate(
            turns=[
                {"role": "user", "content": "I am Elesh building Pramāṇa in Python and SwiftUI."},
                {"role": "assistant", "content": "Got it."},
            ],
            llm_call=fake_llm,
            vector_store_fn=synced.append,
        )
    )

    assert res["updated"] is True
    assert "Elesh" in mem.read_memory()
    assert "Pramana" in mem.history_path().read_text(encoding="utf-8")
    assert len(synced) == 1

    vm = VectorMemory.__new__(VectorMemory)
    vm._enabled = False
    pm = PromptManager(session=SessionMemory(), vector=vm, user_memory=mem)
    msgs = pm.build("hi", provider="gemini", model="flash")
    assert "Elesh" in msgs[0].content
    assert "User Profile Memory (MEMORY.md)" in msgs[0].content
