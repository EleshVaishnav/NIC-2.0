"""Tests for ThreadStore and mac_bridge thread + Telegram controls."""

import asyncio
import json
from pathlib import Path

from core.mac_bridge import BridgeState, handle_command
from Memory.session_memory import SessionMemory
from Memory.thread_store import ThreadStore
from tests.test_mac_bridge import _DummyAgent


def test_thread_store_persists_and_restores_session(tmp_path: Path):
    store = ThreadStore(base_dir=tmp_path / "threads")
    created = store.create_thread(provider="gemini")
    store.append_turn(
        thread_id=created["id"],
        user_text="How do I check disk space on mac?",
        assistant_reply="Run df -h /",
        provider="gemini",
        model="gemini-3.5-flash-lite",
        tool_calls=["system_health"],
        latency_ms=420.0,
    )

    threads = store.list_threads()
    assert len(threads) == 1
    assert threads[0]["title"].startswith("How do I check disk space")

    session = SessionMemory()
    loaded = store.restore_session(created["id"], session)
    assert loaded is not None
    assert session.turn_count == 2
    assert store.delete_thread(created["id"]) is True
    assert store.list_threads() == []


def test_mac_bridge_threads_and_telegram_settings(tmp_path: Path, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=AIzaSyTest123\n", encoding="utf-8")

    agent = _DummyAgent()
    agent._session = SessionMemory()
    state = BridgeState(thread_store=ThreadStore(base_dir=tmp_path / "threads"))

    asyncio.run(handle_command(agent, {"id": 1, "cmd": "chat", "message": "check mac"}, env_path=env_file, state=state))
    events = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    done_ev = next(e for e in events if e["event"] == "done")
    threads_ev = next(e for e in events if e["event"] == "threads")
    assert done_ev["thread_id"] is not None
    assert len(threads_ev["threads"]) == 1

    asyncio.run(handle_command(
        agent,
        {"id": 2, "cmd": "save_telegram", "token": "123456:ABC-DEF", "allowed_user_ids": "999"},
        env_path=env_file,
        state=state,
    ))
    tg_status = json.loads(capsys.readouterr().out.strip())
    assert tg_status["saved"] is True
    assert tg_status["telegram_configured"] is True
    assert tg_status["telegram_allowed_ids"] == "999"
