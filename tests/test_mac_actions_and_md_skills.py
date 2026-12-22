"""Tests for native Mac/workspace skills and Markdown SKILL.md loader."""

import asyncio
from pathlib import Path

from Skills.mac_actions import list_files, read_file, run_shell, write_file
from Skills.md_skills import load_md_skills
from Skills.registry import SkillRegistry


def test_workspace_file_tools_and_shell(tmp_path: Path):
    target = tmp_path / "notes" / "hello.txt"
    msg = write_file(str(target), "line1\nline2\nline3")
    assert "Wrote" in msg

    listed = list_files(str(tmp_path), pattern="*.txt")
    assert "hello.txt" in listed

    content = read_file(str(target), start_line=2, max_lines=2)
    assert "2: line2" in content
    assert "3: line3" in content

    out = asyncio.run(run_shell("echo parmana-ok", cwd=str(tmp_path)))
    assert "exit_code=0" in out
    assert "parmana-ok" in out

    blocked = asyncio.run(run_shell("rm -rf /", cwd=str(tmp_path)))
    assert "Blocked" in blocked


def test_md_skills_loader_discovers_and_registers_command_and_playbook(tmp_path: Path):
    pack = tmp_path / "hello-pack"
    pack.mkdir()
    (pack / "SKILL.md").write_text(
        "---\n"
        "name: echo_hello\n"
        "description: Echo a greeting\n"
        "run: \"echo hi {who}\"\n"
        "params:\n"
        "  - name: who\n"
        "    type: string\n"
        "    description: Target name\n"
        "    default: world\n"
        "---\n"
        "Use this skill when testing markdown packs.\n",
        encoding="utf-8",
    )

    reg = SkillRegistry()
    specs = load_md_skills(skills_dir=tmp_path, target_registry=reg)
    assert len(specs) == 1
    assert reg.has("echo_hello")
    assert reg.has("get_skill_playbook")

    pb = asyncio.run(reg.call("get_skill_playbook", {"skill_name": "echo_hello"}))
    assert pb.success
    assert "testing markdown packs" in pb.output

    res = asyncio.run(reg.call("echo_hello", {"who": "elesh"}))
    assert res.success
    assert "hi elesh" in res.output
