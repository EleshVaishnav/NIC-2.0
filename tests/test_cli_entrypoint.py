"""Tests for default CLI entrypoint behavior in main.py."""

from typer.testing import CliRunner

import main


def test_default_entrypoint_launches_cli_without_subcommand(monkeypatch):
    called = {}

    def _fake_start_cli(**kwargs):
        called.update(kwargs)

    monkeypatch.setattr(main, "_start_cli", _fake_start_cli)
    runner = CliRunner()

    res = runner.invoke(main.app, ["--provider", "groq", "--model", "llama-3.1-70b-versatile"])
    assert res.exit_code == 0
    assert called["provider"] == "groq"
    assert called["model"] == "llama-3.1-70b-versatile"


def test_subcommands_still_route_without_triggering_default_cli(monkeypatch):
    called = []
    monkeypatch.setattr(main, "_start_cli", lambda **kw: called.append(kw))
    runner = CliRunner()

    res = runner.invoke(main.app, ["--help"])
    assert res.exit_code == 0
    assert called == []
