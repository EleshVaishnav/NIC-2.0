"""Shared YAML config loader with ${VAR:-default} environment expansion."""

from __future__ import annotations

import os
import re
from typing import Any

import yaml

_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


def _expand_env(value: Any) -> Any:
    """Recursively expand ${VAR:-default} and ${VAR} placeholders in loaded YAML."""
    if isinstance(value, str):
        def _replace(match: re.Match[str]) -> str:
            var, default = match.group(1), match.group(2)
            env_val = os.getenv(var)
            if env_val is not None and env_val != "":
                return env_val
            return default if default is not None else ""

        return _ENV_VAR_RE.sub(_replace, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def load_config(config_path: str = "config.yaml") -> dict[str, Any]:
    """Load YAML config and resolve environment placeholders."""
    with open(config_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return _expand_env(raw)
