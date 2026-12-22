# ╔══════════════════════════════════════════════════════════════════╗
# ║           PARMANA — Skill: Sandboxed Code Runner                ║
# ║  Runs Python snippets in an isolated temp dir with stripped env  ║
# ║  and strict timeout (optional Docker isolation when enabled).    ║
# ╚══════════════════════════════════════════════════════════════════╝

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import tempfile

from core.config_loader import load_config
from Skills.registry import Skill, SkillParam, registry

logger = logging.getLogger(__name__)


def _load_cfg() -> dict:
    try:
        return load_config("config.yaml").get("skills", {}).get("code_runner", {})
    except Exception:
        return {}


_cfg = _load_cfg()
_ENABLED = _cfg.get("enabled", True)
_TIMEOUT = int(_cfg.get("timeout", 10))
_USE_DOCKER = bool(_cfg.get("use_docker", False))
_DOCKER_IMAGE = _cfg.get("docker_image", "python:3.11-slim")
_MAX_OUTPUT_CHARS = int(_cfg.get("max_output_chars", 4000))


def _sanitized_env() -> dict[str, str]:
    """Keep minimal locale/PATH vars and strip all secrets/API keys."""
    safe_keys = ("PATH", "LANG", "LC_ALL", "TMPDIR")
    return {k: os.environ[k] for k in safe_keys if k in os.environ}


def _truncate(text: str, limit: int = _MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


async def run_python(code: str, timeout: int = _TIMEOUT) -> str:
    """Execute Python code in an isolated directory with stripped environment."""
    if not code or not code.strip():
        return "Error: code cannot be empty."

    eff_timeout = max(1, min(int(timeout), _TIMEOUT))

    with tempfile.TemporaryDirectory(prefix="parmana_sandbox_") as tmpdir:
        if _USE_DOCKER and shutil.which("docker"):
            cmd = [
                "docker", "run", "--rm", "-i",
                "--network=none",
                "--memory=256m",
                "--cpus=1",
                "-v", f"{tmpdir}:/workspace:rw",
                "-w", "/workspace",
                _DOCKER_IMAGE,
                "python", "-I", "-c", code,
            ]
        else:
            cmd = [sys.executable, "-I", "-c", code]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=tmpdir,
            env=_sanitized_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=eff_timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return f"Error: execution timed out after {eff_timeout}s."

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()

    parts = [f"exit_code={proc.returncode}"]
    if stdout:
        parts.append(f"stdout:\n{_truncate(stdout)}")
    if stderr:
        parts.append(f"stderr:\n{_truncate(stderr)}")
    if not stdout and not stderr:
        parts.append("(no output)")
    return "\n".join(parts)


registry.register(Skill(
    name="run_python",
    description="Execute a Python snippet in an isolated sandbox (no API keys, strict timeout).",
    params=[
        SkillParam(
            name="code",
            type="string",
            description="Python source code to execute.",
            required=True,
        ),
        SkillParam(
            name="timeout",
            type="integer",
            description="Max execution time in seconds (1-10).",
            required=False,
            default=_TIMEOUT,
        ),
    ],
    handler=run_python,
    enabled=_ENABLED,
    tags=["code", "sandbox"],
    timeout=float(_TIMEOUT + 2),
))
