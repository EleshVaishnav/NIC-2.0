"""Pramāṇa — Autonomous Heartbeats, Cron Routines & Folder Watchers.

Discovers Markdown routines under ./routines/*.md (or ~/.parmana/routines/):
- `schedule`: 5-field cron expression (e.g. "0 9 * * *", "*/15 * * * *")
- `watch`: directory path to monitor for new files
- `deliver`: comma-separated targets ("notify", "note", "telegram")
- `enabled`: bool (false by default for safe opt-in)
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
import yaml

from core.workspace import AgentWorkspace
from Skills.mac_actions import mac_action
from Skills.md_skills import _split_frontmatter

logger = logging.getLogger(__name__)


@dataclass
class RoutineSpec:
    name: str
    description: str
    prompt: str
    path: Path
    schedule: Optional[str] = None
    watch: Optional[str] = None
    deliver: list[str] = field(default_factory=lambda: ["notify"])
    enabled: bool = False
    last_run_at: Optional[float] = None
    last_status: str = "idle"
    last_preview: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "schedule": self.schedule or "",
            "watch": self.watch or "",
            "deliver": self.deliver,
            "enabled": self.enabled,
            "last_run_at": self.last_run_at,
            "last_status": self.last_status,
            "last_preview": self.last_preview,
        }


def _match_field(expr: str, value: int, minimum: int, maximum: int) -> bool:
    for part in expr.split(","):
        part = part.strip()
        if not part:
            continue
        if part == "*":
            return True
        step = 1
        if "/" in part:
            base, step_s = part.split("/", 1)
            step = max(1, int(step_s))
        else:
            base = part
        if base == "*":
            if (value - minimum) % step == 0:
                return True
        elif "-" in base:
            lo_s, hi_s = base.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo <= value <= hi and (value - lo) % step == 0:
                return True
        else:
            if int(base) == value:
                return True
    return False


def cron_matches(expr: str, when: Optional[dt.datetime] = None) -> bool:
    """Return True if a 5-field cron expression matches `when` (minute resolution)."""
    fields = (expr or "").split()
    if len(fields) != 5:
        return False
    now = when or dt.datetime.now()
    # Python weekday(): Mon=0..Sun=6 -> cron: Sun=0..Sat=6 (or Sun=7)
    cron_dow = (now.weekday() + 1) % 7
    dow_ok = _match_field(fields[4], cron_dow, 0, 7) or (
        cron_dow == 0 and _match_field(fields[4], 7, 0, 7)
    )
    return (
        _match_field(fields[0], now.minute, 0, 59)
        and _match_field(fields[1], now.hour, 0, 23)
        and _match_field(fields[2], now.day, 1, 31)
        and _match_field(fields[3], now.month, 1, 12)
        and dow_ok
    )


def discover_routines(routines_dir: str | Path = "routines") -> list[RoutineSpec]:
    dirs = [Path(routines_dir)]
    if str(routines_dir) == "routines":
        extra = Path.home() / ".parmana" / "routines"
        if extra.exists():
            dirs.append(extra)

    found: list[RoutineSpec] = []
    for root in dirs:
        if not root.exists():
            continue
        for path in sorted(root.glob("*.md")):
            raw = path.read_text(encoding="utf-8", errors="replace")
            meta, body = _split_frontmatter(raw)
            name = str(meta.get("name") or path.stem).strip()
            deliver_raw = meta.get("deliver", "notify")
            if isinstance(deliver_raw, str):
                deliver = [x.strip().lower() for x in deliver_raw.split(",") if x.strip()]
            elif isinstance(deliver_raw, list):
                deliver = [str(x).strip().lower() for x in deliver_raw if str(x).strip()]
            else:
                deliver = ["notify"]

            found.append(
                RoutineSpec(
                    name=name,
                    description=str(meta.get("description") or f"Routine {name}").strip(),
                    prompt=body,
                    path=path,
                    schedule=str(meta["schedule"]).strip() if meta.get("schedule") else None,
                    watch=str(meta["watch"]).strip() if meta.get("watch") else None,
                    deliver=deliver or ["notify"],
                    enabled=bool(meta.get("enabled", False)),
                )
            )
    return found


def _set_frontmatter_enabled(path: Path, enabled: bool) -> None:
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta, body = _split_frontmatter(raw)
    meta["enabled"] = bool(enabled)
    fm = yaml.safe_dump(meta, sort_keys=False).strip()
    path.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")


async def _deliver_output(spec: RoutineSpec, text: str) -> None:
    summary = " ".join(text.split())[:220]
    for target in spec.deliver:
        try:
            if target == "notify":
                mac_action("notify", target=f"Pramāṇa · {spec.name}", value=summary or "Done")
            elif target == "note":
                mac_action("create_note", target=f"Pramāṇa · {spec.name}", value=text)
            elif target == "telegram":
                token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
                chat_ids = [
                    x.strip()
                    for x in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").split(",")
                    if x.strip().isdigit()
                ]
                if token and chat_ids:
                    async with httpx.AsyncClient(timeout=10) as client:
                        for cid in chat_ids:
                            await client.post(
                                f"https://api.telegram.org/bot{token}/sendMessage",
                                json={"chat_id": int(cid), "text": f"[{spec.name}]\n\n{text[:3800]}"},
                            )
        except Exception as exc:
            logger.debug(f"Delivery target '{target}' skipped for '{spec.name}': {exc}")


class RoutineScheduler:
    """Lightweight background scheduler for cron + folder-watch Markdown routines."""

    def __init__(
        self,
        agent: Any,
        routines_dir: str | Path = "routines",
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
        workspace: Optional[AgentWorkspace] = None,
        heartbeat_interval: float = 1800.0,
    ):
        self._agent = agent
        self._dir = Path(routines_dir)
        self._on_event = on_event
        self._workspace = workspace or getattr(agent, "_workspace", None) or AgentWorkspace()
        self._heartbeat_interval = float(heartbeat_interval)
        self._last_heartbeat_at = time.time()
        self._routines: list[RoutineSpec] = discover_routines(self._dir)
        self._seen_files: dict[str, set[str]] = {}
        self._last_minute_key: dict[str, str] = {}
        self._task: Optional[asyncio.Task] = None
        self._snapshot_watch_dirs()

    def _snapshot_watch_dirs(self) -> None:
        for spec in self._routines:
            if not spec.watch:
                continue
            root = Path(os.path.expanduser(spec.watch))
            if root.exists() and root.is_dir():
                self._seen_files[spec.name] = {
                    p.name for p in root.iterdir() if not p.name.startswith(".")
                }

    def list_routines(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self._routines]

    def reload(self) -> list[dict[str, Any]]:
        prev = {r.name: r for r in self._routines}
        fresh = discover_routines(self._dir)
        for item in fresh:
            if item.name in prev:
                item.last_run_at = prev[item.name].last_run_at
                item.last_status = prev[item.name].last_status
                item.last_preview = prev[item.name].last_preview
        self._routines = fresh
        self._snapshot_watch_dirs()
        return self.list_routines()

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        spec = next((r for r in self._routines if r.name == name), None)
        if not spec:
            raise ValueError(f"Unknown routine: {name}")
        spec.enabled = bool(enabled)
        try:
            _set_frontmatter_enabled(spec.path, spec.enabled)
        except Exception as exc:
            logger.debug(f"Could not persist routine state: {exc}")
        return spec.to_dict()

    async def run_routine(self, name: str, context: str = "") -> dict[str, Any]:
        spec = next((r for r in self._routines if r.name == name), None)
        if not spec:
            raise ValueError(f"Unknown routine: {name}")

        prompt = spec.prompt if not context else f"{spec.prompt}\n\nTrigger context:\n{context}"
        spec.last_status = "running"
        try:
            res = await self._agent.run(user_input=prompt, stream=False)
            spec.last_run_at = time.time()
            spec.last_status = "ok"
            spec.last_preview = (res.reply or "")[:180]
            await _deliver_output(spec, res.reply)
        except Exception as exc:
            spec.last_run_at = time.time()
            spec.last_status = f"error: {exc}"
            spec.last_preview = str(exc)[:180]

        data = spec.to_dict()
        if self._on_event:
            self._on_event({"event": "routine_result", "routine": data})
        return data

    async def run_heartbeat(self) -> dict[str, Any]:
        """Evaluate active tasks in HEARTBEAT.md; alert only if action is needed."""
        self._last_heartbeat_at = time.time()
        tasks = self._workspace.active_heartbeat_tasks()
        if not tasks:
            return {"status": "idle", "reply": "HEARTBEAT_OK"}

        prompt = (
            "Evaluate this autonomous HEARTBEAT.md checklist using available tools.\n"
            "If nothing requires user attention, reply strictly with: HEARTBEAT_OK\n"
            "Otherwise reply concisely with what needs attention:\n\n"
            f"{tasks}"
        )
        res = await self._agent.run(user_input=prompt, stream=False)
        reply = (res.reply or "").strip()
        if "HEARTBEAT_OK" in reply and len(reply) < 40:
            return {"status": "ok", "reply": "HEARTBEAT_OK"}

        hb_spec = RoutineSpec(
            name="heartbeat",
            description="HEARTBEAT.md check",
            prompt=prompt,
            path=self._workspace.root / "HEARTBEAT.md",
            deliver=["notify", "telegram"],
            enabled=True,
        )
        await _deliver_output(hb_spec, reply)
        if self._on_event:
            self._on_event({"event": "heartbeat_alert", "reply": reply})
        return {"status": "alert", "reply": reply}

    async def tick(self, now: Optional[dt.datetime] = None) -> None:
        current = now or dt.datetime.now()
        minute_key = current.strftime("%Y-%m-%d %H:%M")

        if (
            self._heartbeat_interval > 0
            and (time.time() - self._last_heartbeat_at) >= self._heartbeat_interval
        ):
            await self.run_heartbeat()

        for spec in list(self._routines):
            if not spec.enabled:
                continue

            if spec.schedule and cron_matches(spec.schedule, current):
                if self._last_minute_key.get(spec.name) != minute_key:
                    self._last_minute_key[spec.name] = minute_key
                    await self.run_routine(spec.name)

            if spec.watch:
                root = Path(os.path.expanduser(spec.watch))
                if root.exists() and root.is_dir():
                    current_files = {
                        p.name for p in root.iterdir() if not p.name.startswith(".")
                    }
                    prev_files = self._seen_files.get(spec.name, set())
                    new_files = sorted(current_files - prev_files)
                    self._seen_files[spec.name] = current_files
                    if new_files:
                        paths = "\n".join(str(root / fname) for fname in new_files[:5])
                        await self.run_routine(spec.name, context=f"New file(s):\n{paths}")

    def start(self, interval_seconds: float = 20.0) -> None:
        if self._task is not None and not self._task.done():
            return

        async def _loop() -> None:
            while True:
                try:
                    await self.tick()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug(f"Scheduler tick error: {exc}")
                await asyncio.sleep(interval_seconds)

        self._task = asyncio.create_task(_loop())

    def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
