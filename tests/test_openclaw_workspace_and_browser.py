"""Tests for OpenClaw-style workspace (SOUL/USER/HEARTBEAT), Heartbeat runner, and browser parser."""

import asyncio
from pathlib import Path

from core.agent import TurnResult
from core.scheduler import RoutineScheduler
from core.workspace import AgentWorkspace
from Skills.browser_skill import browser, parse_html_readable
from Skills.registry import SkillRegistry


def test_agent_workspace_defaults_update_and_heartbeat_tasks(tmp_path: Path):
    ws = AgentWorkspace(root=tmp_path)
    assert "Pramāṇa" in ws.read_file("SOUL.md")
    assert "Elesh" in ws.read_file("USER.md")
    assert ws.active_heartbeat_tasks() == ""

    ws.write_file("HEARTBEAT.md", "# Header\n- Check disk space\n")
    assert ws.active_heartbeat_tasks() == "- Check disk space"
    assert "SOUL.md" in ws.prompt_context()


def test_heartbeat_runner_respects_heartbeat_ok_and_alerts(tmp_path: Path):
    ws = AgentWorkspace(root=tmp_path)
    ws.write_file("HEARTBEAT.md", "- Check repo status\n")

    class _HbAgent:
        def __init__(self, reply: str):
            self._reply = reply
            self._workspace = ws

        async def run(self, user_input: str, stream: bool = False):
            return TurnResult(reply=self._reply, provider="gemini", model="flash")

    sched_ok = RoutineScheduler(agent=_HbAgent("HEARTBEAT_OK"), routines_dir=tmp_path / "r", workspace=ws)
    res_ok = asyncio.run(sched_ok.run_heartbeat())
    assert res_ok["status"] == "ok"

    sched_alert = RoutineScheduler(agent=_HbAgent("Disk usage 95% on /"), routines_dir=tmp_path / "r", workspace=ws)
    res_alert = asyncio.run(sched_alert.run_heartbeat())
    assert res_alert["status"] == "alert"
    assert "95%" in res_alert["reply"]


def test_browser_html_readable_parser_and_skill_registration():
    html = (
        "<html><head><title>Test</title><script>bad()</script></head>"
        "<body><h1>Hello Pramana</h1><p>OpenClaw style.</p>"
        '<a href="https://example.com">Docs</a></body></html>'
    )
    out = parse_html_readable(html)
    assert "Hello Pramana" in out
    assert "bad()" not in out
    assert "[Docs](https://example.com)" in out

    reg = SkillRegistry()
    from Skills.browser_skill import register_browser_skill

    register_browser_skill(reg)
    assert reg.has("browser")
