"""Tests for core.config_loader environment variable expansion and YAML loading."""

from pathlib import Path

from core.config_loader import load_config


def test_load_real_config_expands_placeholders(monkeypatch):
    monkeypatch.delenv("DEFAULT_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("AWS_REGION", raising=False)

    cfg = load_config("config.yaml")

    assert cfg["app"]["default_provider"] == "openai"
    assert cfg["memory"]["vector"]["embedding_model"] == "all-MiniLM-L6-v2"
    assert cfg["providers"]["bedrock"]["extra"]["region"] == "us-east-1"
    assert cfg["providers"]["cloudflare"]["default_model"] == "@cf/meta/llama-3.1-8b-instruct"


def test_load_config_uses_env_overrides(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "test_config.yaml"
    cfg_file.write_text(
        "app:\n"
        "  provider: ${MY_TEST_PROVIDER:-openai}\n"
        "  token: ${MY_TEST_TOKEN}\n"
        "nested:\n"
        "  - ${MY_LIST_ITEM:-fallback}\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("MY_TEST_PROVIDER", "groq")
    monkeypatch.setenv("MY_TEST_TOKEN", "secret-123")
    monkeypatch.delenv("MY_LIST_ITEM", raising=False)

    loaded = load_config(str(cfg_file))
    assert loaded["app"]["provider"] == "groq"
    assert loaded["app"]["token"] == "secret-123"
    assert loaded["nested"] == ["fallback"]
