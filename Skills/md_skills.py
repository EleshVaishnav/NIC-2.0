"""Parmana — Markdown Skill Loader (SKILL.md compatible).

Discovers markdown skill files under ./skill_packs/ (or ~/.parmana/skills):
- `skill_packs/<name>/SKILL.md` and `skill_packs/*.md`
- Frontmatter `run:` defines a parameterized shell command skill registered directly into SkillRegistry.
- Markdown body defines a reusable skill playbook accessible via `get_skill_playbook`.
"""

from __future__ import annotations

import logging
import shlex
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Optional

import httpx
import yaml

from Skills.mac_actions import run_shell
from Skills.registry import Skill, SkillParam, SkillRegistry, registry

logger = logging.getLogger(__name__)


@dataclass
class MarkdownSkillSpec:
    name: str
    description: str
    instructions: str
    path: Path
    run_template: Optional[str] = None
    params: list[dict[str, Any]] = field(default_factory=list)


def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    text = raw.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, raw.strip()
    parts = text.split("\n---", 1)
    if len(parts) != 2:
        return {}, raw.strip()
    fm_text = parts[0][3:].strip()
    body = parts[1].strip()
    try:
        meta = yaml.safe_load(fm_text) or {}
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    return meta, body


def discover_md_skills(skills_dir: str | Path = "skill_packs") -> list[MarkdownSkillSpec]:
    dirs = [Path(skills_dir)]
    if str(skills_dir) == "skill_packs":
        user_dir = Path.home() / ".parmana" / "skills"
        if user_dir.exists():
            dirs.append(user_dir)

    candidates: list[Path] = []
    for root in dirs:
        if not root.exists():
            continue
        for child in sorted(root.iterdir()):
            if child.is_dir():
                skill_file = child / "SKILL.md"
                if skill_file.exists():
                    candidates.append(skill_file)
            elif child.is_file() and child.suffix.lower() == ".md":
                candidates.append(child)

    specs: list[MarkdownSkillSpec] = []
    for path in candidates:
        raw = path.read_text(encoding="utf-8", errors="replace")
        meta, body = _split_frontmatter(raw)
        default_name = path.parent.name if path.name.upper() == "SKILL.MD" else path.stem
        name = str(meta.get("name") or default_name).strip().replace("-", "_")
        desc = str(meta.get("description") or f"Markdown skill loaded from {path.name}").strip()
        run_cmd = meta.get("run")
        params_cfg = meta.get("params") or []
        specs.append(
            MarkdownSkillSpec(
                name=name,
                description=desc,
                instructions=body,
                path=path,
                run_template=str(run_cmd).strip() if run_cmd else None,
                params=list(params_cfg) if isinstance(params_cfg, list) else [],
            )
        )
    return specs


def load_md_skills(
    skills_dir: str | Path = "skill_packs",
    target_registry: Optional[SkillRegistry] = None,
) -> list[MarkdownSkillSpec]:
    reg = registry if target_registry is None else target_registry
    specs = discover_md_skills(skills_dir)
    playbooks: dict[str, MarkdownSkillSpec] = {s.name: s for s in specs}

    for spec in specs:
        if spec.run_template:
            skill_params = []
            for p in spec.params:
                if isinstance(p, dict) and p.get("name"):
                    skill_params.append(
                        SkillParam(
                            name=str(p["name"]),
                            type=str(p.get("type", "string")),
                            description=str(p.get("description", "")),
                            required=bool(p.get("required", False)),
                            default=p.get("default", ""),
                        )
                    )

            template = spec.run_template

            async def _runner(_tpl: str = template, **kwargs: Any) -> str:
                safe_args = {k: shlex.quote(str(v)) for k, v in kwargs.items()}
                try:
                    cmd = _tpl.format(**safe_args)
                except KeyError as e:
                    return f"Missing skill argument: {e}"
                return await run_shell(command=cmd)

            reg.register(
                Skill(
                    name=spec.name,
                    description=f"[SKILL.md] {spec.description}",
                    params=skill_params,
                    handler=_runner,
                    tags=["md_skill"],
                    timeout=30.0,
                )
            )

    if playbooks:
        names_list = ", ".join(sorted(playbooks.keys()))

        def get_skill_playbook(skill_name: str = "") -> str:
            """Load instructions for a SKILL.md playbook or list available SKILL.md skills."""
            key = (skill_name or "").strip().replace("-", "_")
            if not key:
                return "\n".join(
                    f"- {s.name}: {s.description} ({s.path})" for s in specs
                )
            spec = playbooks.get(key)
            if not spec:
                return f"Unknown SKILL.md '{skill_name}'. Available: {names_list}"
            return f"# {spec.name}\n{spec.description}\n\n{spec.instructions}"

        reg.register(
            Skill(
                name="get_skill_playbook",
                description=f"Read full instructions for a local SKILL.md skill ({names_list}).",
                params=[
                    SkillParam(
                        "skill_name",
                        "string",
                        f"Skill name ({names_list}), or empty to list all.",
                        required=False,
                        default="",
                    )
                ],
                handler=get_skill_playbook,
                tags=["md_skill", "playbook"],
            )
        )

    logger.debug(f"Loaded {len(specs)} markdown skill(s) from {skills_dir}")
    return specs


def _normalize_skill_url(source: str) -> str:
    if source.startswith("https://github.com/") and "/blob/" in source:
        return source.replace("https://github.com/", "https://raw.githubusercontent.com/").replace("/blob/", "/")
    return source


def install_md_skill(
    source: str,
    dest_root: Optional[Path] = None,
    target_registry: Optional[SkillRegistry] = None,
) -> MarkdownSkillSpec:
    """Install a local or remote SKILL.md pack into ~/.parmana/skills and hot-reload it."""
    src = (source or "").strip()
    if not src:
        raise ValueError("Skill source URL or path cannot be empty.")

    if src.startswith(("http://", "https://")):
        url = _normalize_skill_url(src)
        resp = httpx.get(url, timeout=15.0, follow_redirects=True)
        resp.raise_for_status()
        raw = resp.text
        fallback_name = Path(url.split("?")[0]).parent.name or Path(url.split("?")[0]).stem
    else:
        p = Path(src).expanduser().resolve()
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"SKILL.md not found: {p}")
        raw = p.read_text(encoding="utf-8")
        fallback_name = p.parent.name if p.name.upper() == "SKILL.MD" else p.stem

    meta, body = _split_frontmatter(raw)
    if not raw.strip() or not body.strip():
        raise ValueError("Invalid SKILL.md: empty content.")

    raw_name = str(meta.get("name") or fallback_name or "custom-skill").strip()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name).strip("-").lower() or "custom-skill"

    root = dest_root or (Path.home() / ".parmana" / "skills")
    skill_dir = root / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    target_file = skill_dir / "SKILL.md"
    target_file.write_text(raw, encoding="utf-8")

    loaded = load_md_skills(skills_dir=root, target_registry=target_registry)
    norm_name = raw_name.replace("-", "_")
    spec = next((s for s in loaded if s.name == norm_name or s.path == target_file), None)
    if spec is None:
        spec = MarkdownSkillSpec(
            name=norm_name,
            description=str(meta.get("description") or f"Installed skill {slug}"),
            instructions=body,
            path=target_file,
        )
    return spec


LOADED_MD_SKILLS = load_md_skills()
