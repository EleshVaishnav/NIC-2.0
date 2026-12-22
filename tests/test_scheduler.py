"""Tests for RoutineScheduler cron matching, folder watching, and local SKILL.md install."""

import asyncio
import datetime as dt
from pathlib import Path

from core.agent import TurnResult
from core.scheduler import RoutineScheduler, cron_matches
from Skills.md_skills import install_md_skill
from Skills.registry import SkillRegistry


class _FakeSchedulerAgent:
    def __init__(self):
        self.calls = []

    async def run(self, user_input: str, stream: bool = False):
        self.calls.append(user_input)
        return TurnResult(reply="Routine check completed cleanly.", provider="gemini", model="flash")


def test_cron_matches_and_scheduler_runs_routine(tmp_path: Path):
    assert cron_matches("0 9 * * *", dt.datetime(2026, 12, 16, 9, 0)) is True
    assert cron_matches("0 9 * * *", dt.datetime(2026, 12, 16, 9, 1)) is False
    assert cron_matches("*/15 * * * *", dt.datetime(2026, 12, 16, 10, 30)) is True

    rdir = tmp_path / "routines"
    rdir.mkdir()
    (rdir / "check.md").write_text(
        "---\n"
        "name: quick_check\n"
        "description: Check folder\n"
        "schedule: \"30 10 * * *\"\n"
        "deliver: \"\"\n"
        "enabled: true\n"
        "---\n"
        "Report quick check.\n",
        encoding="utf-8",
    )

    agent = _FakeSchedulerAgent()
    sched = RoutineScheduler(agent=agent, routines_dir=rdir)
    asyncio.run(sched.tick(now=dt.datetime(2026, 12, 16, 10, 30)))
    # Second tick in the same minute does not duplicate
    asyncio.run(sched.tick(now=dt.datetime(2026, 12, 16, 10, 30)))

    assert len(agent.calls) == 1
    status = sched.list_routines()[0]
    assert status["last_status"] == "ok"


def test_install_md_skill_from_local_file(tmp_path: Path):
    src = tmp_path / "source.md"
    src.write_text(
        "---\n"
        "name: disk_peek\n"
        "description: Check root disk\n"
        "run: \"df -h /\"\n"
        "---\n"
        "Shows disk stats.\n",
        encoding="utf-8",
    )
    dest = tmp_path / "installed_skills"
    reg = SkillRegistry()
    spec = install_md_skill(str(src), dest_root=dest, target_registry=reg)
    assert spec.name == "disk_peek"
    assert reg.has("disk_peek")
    assert spec.path.exists()
    assert (dest / "disk_peek" / "SKILL.md").exists()
