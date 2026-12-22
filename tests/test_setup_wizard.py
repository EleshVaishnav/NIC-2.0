"""Tests for core.setup_wizard first-run provider and API key setup."""

from pathlib import Path

from core.setup_wizard import (
    _KNOWN_PROVIDER_KEY_VARS,
    has_configured_provider,
    is_placeholder_value,
    read_env_dict,
    run_setup_wizard,
    upsert_env_vars,
)


def test_placeholder_detection_handles_env_example_defaults(tmp_path: Path, monkeypatch):
    for key in (*_KNOWN_PROVIDER_KEY_VARS, "DEFAULT_PROVIDER"):
        monkeypatch.delenv(key, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "DEFAULT_PROVIDER=openai\n"
        "OPENAI_API_KEY=sk-...\n"
        "GEMINI_API_KEY=AIza...\n",
        encoding="utf-8",
    )

    assert is_placeholder_value("sk-...") is True
    assert is_placeholder_value("AIza...") is True
    assert is_placeholder_value("AIzaSyRealKey12345") is False
    assert has_configured_provider(env_file) is False


def test_setup_wizard_saves_provider_and_api_key(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DEFAULT_PROVIDER", raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "# header\nDEFAULT_PROVIDER=openai\nGEMINI_API_KEY=AIza...\n",
        encoding="utf-8",
    )

    chosen = run_setup_wizard(
        env_path=env_file,
        selector=lambda title, opts: "gemini",
        key_prompter=lambda var: "AIzaSyTestRealKey999",
    )

    assert chosen == "gemini"
    parsed = read_env_dict(env_file)
    assert parsed["DEFAULT_PROVIDER"] == "gemini"
    assert parsed["GEMINI_API_KEY"] == "AIzaSyTestRealKey999"
    assert has_configured_provider(env_file) is True


def test_setup_wizard_supports_ollama_without_key(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DEFAULT_PROVIDER", raising=False)
    env_file = tmp_path / ".env"
    upsert_env_vars({"DEFAULT_PROVIDER": "openai"}, env_path=env_file)

    chosen = run_setup_wizard(
        env_path=env_file,
        selector=lambda title, opts: "ollama",
    )
    assert chosen == "ollama"
    assert has_configured_provider(env_file) is True
