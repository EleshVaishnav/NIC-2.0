"""Tests for Skills.code_runner sandboxed execution."""

import asyncio

import Skills.code_runner  # noqa: F401
from Skills.registry import registry


def test_run_python_executes_and_strips_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-do-not-leak")

    res = asyncio.run(
        registry.call(
            "run_python",
            {"code": "import os; print(2 + 3, os.getenv('OPENAI_API_KEY', 'STRIPPED'))"},
        )
    )
    assert res.success is True
    assert "exit_code=0" in res.output
    assert "5 STRIPPED" in res.output
    assert "sk-secret-do-not-leak" not in res.output


def test_run_python_enforces_timeout():
    res = asyncio.run(
        registry.call(
            "run_python",
            {"code": "import time; time.sleep(5)", "timeout": 1},
        )
    )
    assert res.success is True
    assert "timed out" in res.output
