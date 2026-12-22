"""Interactive first-run & /setup wizard for choosing provider and saving API key to .env."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Optional

from rich.console import Console
from rich.prompt import Prompt

from core.cli_menu import select_option

# (provider_id, label, env_var_or_None, hint)
PROVIDER_SPECS: list[tuple[str, str, Optional[str], str]] = [
    ("gemini", "Google Gemini (free tier via AI Studio)", "GEMINI_API_KEY", "Get key: https://aistudio.google.com/app/api-keys"),
    ("openai", "OpenAI (GPT-4o)", "OPENAI_API_KEY", "Get key: https://platform.openai.com/api-keys"),
    ("anthropic", "Anthropic (Claude)", "ANTHROPIC_API_KEY", "Get key: https://console.anthropic.com/"),
    ("groq", "Groq (fast, free tier)", "GROQ_API_KEY", "Get key: https://console.groq.com/keys"),
    ("openrouter", "OpenRouter (multi-model)", "OPENROUTER_API_KEY", "Get key: https://openrouter.ai/keys"),
    ("deepseek", "DeepSeek", "DEEPSEEK_API_KEY", "Get key: https://platform.deepseek.com/"),
    ("xai", "xAI (Grok)", "XAI_API_KEY", "Get key: https://console.x.ai/"),
    ("mistral", "Mistral", "MISTRAL_API_KEY", "Get key: https://console.mistral.ai/"),
    ("ollama", "Ollama (local, no API key needed)", None, "Run 'ollama serve' locally — no key required."),
]

_SPEC_BY_ID = {pid: (label, env_var, hint) for pid, label, env_var, hint in PROVIDER_SPECS}

_PLACEHOLDER_PREFIXES = (
    "...",
    "sk-...",
    "sk-ant-...",
    "aiza...",
    "gsk_...",
    "sk-or-...",
    "xai-...",
    "fw_...",
    "your_",
    "your-",
)


def is_placeholder_value(val: Optional[str]) -> bool:
    """Return True if an env value is missing, empty, or an env.example placeholder."""
    if val is None:
        return True
    cleaned = val.strip().strip('"').strip("'").lower()
    if not cleaned:
        return True
    return any(cleaned == p or cleaned.startswith(p) for p in _PLACEHOLDER_PREFIXES)


def read_env_dict(env_path: str | Path = ".env") -> dict[str, str]:
    """Parse key=value pairs from a .env file (ignoring comments and inline comments)."""
    path = Path(env_path)
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, raw_val = stripped.split("=", 1)
        key = key.strip()
        # Strip inline '# comment' only when unquoted
        val = raw_val.strip()
        if val and val[0] not in ('"', "'") and " #" in val:
            val = val.split(" #", 1)[0].strip()
        result[key] = val.strip('"').strip("'")
    return result


_KNOWN_PROVIDER_KEY_VARS = {
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
    "XAI_API_KEY",
    "FIREWORKS_API_KEY",
    "DASHSCOPE_API_KEY",
    "BYTEPLUS_API_KEY",
    "MOONSHOT_API_KEY",
    "STEPFUN_API_KEY",
    "CHUTES_API_KEY",
    "VENICE_API_KEY",
    "ZAI_API_KEY",
    "OPENCODE_API_KEY",
    "MINIMAX_API_KEY",
    "ZHIPUAI_API_KEY",
    "QIANFAN_ACCESS_KEY",
    "AWS_ACCESS_KEY_ID",
}


def has_configured_provider(env_path: str | Path = ".env") -> bool:
    """Return True if .env has at least one real LLM provider key or ollama configured."""
    file_env = read_env_dict(env_path)

    default_prov = file_env.get("DEFAULT_PROVIDER", "").strip().lower()
    if default_prov == "ollama":
        return True

    for env_var in _KNOWN_PROVIDER_KEY_VARS:
        if not is_placeholder_value(file_env.get(env_var)):
            return True

    return False


def upsert_env_vars(updates: dict[str, str], env_path: str | Path = ".env") -> None:
    """Update or insert key=value pairs in .env while preserving existing lines/comments."""
    path = Path(env_path)
    if not path.exists():
        example = path.parent / "env.example"
        if example.exists():
            path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            path.write_text("", encoding="utf-8")

    lines = path.read_text(encoding="utf-8").splitlines()
    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}={remaining.pop(key)}")
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def run_setup_wizard(
    env_path: str | Path = ".env",
    console: Optional[Console] = None,
    selector: Optional[Callable[..., Optional[str]]] = None,
    key_prompter: Optional[Callable[[str], str]] = None,
) -> Optional[str]:
    """
    Ask the user to pick a provider and enter its API key, then persist to .env
    and update os.environ immediately. Returns chosen provider name or None if cancelled.
    """
    out = console or Console(highlight=False)
    pick_fn = selector or select_option

    out.print("[bold]Pramāṇa Setup[/bold] [dim]— choose your provider and API key[/dim]")
    options = [(pid, label) for pid, label, _, _ in PROVIDER_SPECS]
    provider = pick_fn("Step 1/2 · Select Provider", options)
    if not provider:
        return None

    _, env_var, hint = _SPEC_BY_ID[provider]
    updates: dict[str, str] = {"DEFAULT_PROVIDER": provider}

    if env_var:
        if hint:
            out.print(f"[dim]{hint}[/dim]")
        existing = read_env_dict(env_path).get(env_var, "")
        has_existing = not is_placeholder_value(existing)

        if key_prompter is not None:
            api_key = key_prompter(env_var).strip()
        else:
            suffix = " (Enter to keep existing)" if has_existing else ""
            api_key = Prompt.ask(
                f"Step 2/2 · Enter {env_var}{suffix}",
                password=True,
            ).strip()

        if api_key:
            updates[env_var] = api_key
        elif has_existing:
            updates[env_var] = existing
        else:
            out.print("[yellow]No API key entered — setup cancelled.[/yellow]")
            return None
    else:
        out.print(f"[dim]{hint}[/dim]")

    upsert_env_vars(updates, env_path=env_path)
    for k, v in updates.items():
        os.environ[k] = v

    out.print(f"[green]✓ Saved {provider} to {env_path}[/green]")
    return provider
