"""Parmana — Native macOS & Workspace Action Skills.

Gives Parmana real hands on the local machine:
- list_files / read_file / write_file: inspect & edit local files cleanly
- run_shell: execute shell commands in a chosen working directory with timeout & safety guard
- mac_action: trigger native macOS integrations (clipboard, notifications, URLs, apps, Notes, Reminders)
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

from Skills.registry import Skill, SkillParam, registry
from core.workspace import AgentWorkspace

logger = logging.getLogger(__name__)

_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".build", ".pytest_cache"}
_MAX_OUTPUT_CHARS = 8000

_DANGEROUS_SHELL_PATTERNS = (
    re.compile(r"\brm\s+-[^\n]*r[^\n]*\s+/(?:\s|$|\*)"),
    re.compile(r":\(\)\s*\{\s*:\|\s*:\s*&\s*\}\s*;:"),
    re.compile(r"\bmkfs\b|\bdd\s+if=/dev/zero\s+of=/dev/"),
    re.compile(r"\bshutdown\b|\breboot\b|\bhalt\b"),
)


def _resolve_path(path: str) -> Path:
    return Path(os.path.expanduser(path)).resolve()


def _cap_text(text: str, limit: int = _MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def list_files(
    path: str = ".",
    pattern: str = "*",
    max_results: int = 60,
) -> str:
    """List files in a local folder matching an optional glob pattern."""
    root = _resolve_path(path)
    if not root.exists():
        return f"Error: path does not exist: {root}"
    if root.is_file():
        return str(root)

    limit = max(1, min(int(max_results), 200))
    matches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        rel_dir = Path(dirpath).relative_to(root)
        for fname in sorted(filenames):
            if fnmatch.fnmatch(fname, pattern):
                rel = str(rel_dir / fname) if str(rel_dir) != "." else fname
                matches.append(rel)
                if len(matches) >= limit:
                    return "\n".join(matches) + f"\n... [limit reached: {limit}]"

    return "\n".join(matches) if matches else f"(no files matching '{pattern}' in {root})"


def _extract_pdf_text(path: Path) -> str:
    if sys.platform == "darwin":
        swift_src = (
            "import Foundation\nimport PDFKit\nimport Vision\nimport AppKit\n"
            "let url = URL(fileURLWithPath: CommandLine.arguments[1])\n"
            "if let doc = PDFDocument(url: url) {\n"
            "  let maxPages = min(doc.pageCount, 5)\n"
            "  for i in 0..<maxPages {\n"
            "    guard let page = doc.page(at: i) else { continue }\n"
            "    let embedded = (page.string ?? \"\").trimmingCharacters(in: .whitespacesAndNewlines)\n"
            "    if !embedded.isEmpty {\n"
            "      print(\"--- Page \\(i+1) ---\\n\" + embedded)\n"
            "      continue\n"
            "    }\n"
            "    let bounds = page.bounds(for: .mediaBox)\n"
            "    let img = page.thumbnail(of: NSSize(width: max(800, bounds.width), height: max(1000, bounds.height)), for: .mediaBox)\n"
            "    guard let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { continue }\n"
            "    let req = VNRecognizeTextRequest()\n"
            "    req.recognitionLevel = .fast\n"
            "    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])\n"
            "    let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: \"\\n\")\n"
            "    if !ocr.isEmpty { print(\"--- Page \\(i+1) (OCR) ---\\n\" + ocr) }\n"
            "  }\n"
            "}\n"
        )
        res = subprocess.run(
            ["swift", "-", str(path)],
            input=swift_src,
            capture_output=True,
            text=True,
            timeout=25,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages[:10], 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"--- Page {idx} ---\n{txt}")
        if pages:
            return "\n".join(pages)
    except Exception:
        pass
    return "(binary PDF — could not extract text; attach file directly using path)"


def _extract_image_text(path: Path) -> str:
    if sys.platform == "darwin":
        swift_src = (
            "import Foundation\nimport Vision\nimport AppKit\n"
            "let url = URL(fileURLWithPath: CommandLine.arguments[1])\n"
            "guard let nsImg = NSImage(contentsOf: url),\n"
            "      let cg = nsImg.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(0) }\n"
            "let req = VNRecognizeTextRequest()\n"
            "req.recognitionLevel = .accurate\n"
            "try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])\n"
            "let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: \"\\n\")\n"
            "if !ocr.isEmpty { print(ocr) }\n"
        )
        res = subprocess.run(
            ["swift", "-", str(path)],
            input=swift_src,
            capture_output=True,
            text=True,
            timeout=20,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    # Cross-platform OCR for Windows / Linux: pytesseract -> Gemini Vision fallback
    try:
        import pytesseract
        from PIL import Image

        txt = pytesseract.image_to_string(Image.open(path)).strip()
        if txt:
            return txt
    except Exception:
        pass
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key and not api_key.startswith(("...", "your_")):
        try:
            from google import genai
            from google.genai import types
            import mimetypes

            mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[
                    types.Part.from_bytes(data=path.read_bytes(), mime_type=mime),
                    "Transcribe all readable text, numbers, names, dates, and table values line-by-line accurately.",
                ],
            )
            if resp and (resp.text or "").strip():
                return resp.text.strip()
        except Exception:
            pass
    return "(image file — no readable text extracted)"


def read_file(
    path: str,
    start_line: int = 1,
    max_lines: int = 200,
) -> str:
    """Read lines from a local text, PDF, or image (OCR) file with line numbers."""
    target = _resolve_path(path)
    if not target.exists():
        return f"Error: file not found: {target}"
    if target.is_dir():
        return f"Error: '{target}' is a directory. Use list_files instead."

    ext = target.suffix.lower()
    if ext == ".pdf":
        text = _extract_pdf_text(target)
        lines = text.splitlines()
    elif ext in {".png", ".jpg", ".jpeg", ".webp", ".heic", ".gif"}:
        text = _extract_image_text(target)
        lines = text.splitlines()
    else:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()

    start = max(1, int(start_line))
    count = max(1, min(int(max_lines), 500))
    end = min(len(lines), start - 1 + count)
    numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
    header = f"# {target} (lines {start}-{end} of {len(lines)})"
    return _cap_text(header + "\n" + "\n".join(numbered))


def write_file(
    path: str,
    content: str,
    append: bool = False,
) -> str:
    """Create, overwrite, or append to a local file."""
    target = _resolve_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with open(target, mode, encoding="utf-8") as f:
        f.write(content)
    action = "Appended" if append else "Wrote"
    return f"{action} {len(content)} chars to {target}"


async def run_shell(
    command: str,
    cwd: str = ".",
    timeout: int = 20,
) -> str:
    """Run a shell command in a working directory and capture stdout/stderr."""
    cmd = (command or "").strip()
    if not cmd:
        return "Error: command cannot be empty."

    for pat in _DANGEROUS_SHELL_PATTERNS:
        if pat.search(cmd):
            return "Blocked: potentially destructive system command rejected."

    workdir = _resolve_path(cwd)
    if not workdir.exists() or not workdir.is_dir():
        return f"Error: invalid working directory: {workdir}"

    eff_timeout = max(1, min(int(timeout), 60))
    proc = await asyncio.create_subprocess_shell(
        cmd,
        cwd=str(workdir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=eff_timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return f"Error: command timed out after {eff_timeout}s."

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()
    parts = [f"exit_code={proc.returncode}"]
    if stdout:
        parts.append(f"stdout:\n{_cap_text(stdout)}")
    if stderr:
        parts.append(f"stderr:\n{_cap_text(stderr)}")
    return "\n\n".join(parts)


def mac_action(
    action: str,
    target: str = "",
    value: str = "",
) -> str:
    """Perform native macOS desktop actions (clipboard, notify, open_url, open_app, create_note, list_notes, add_reminder, speak)."""
    act = (action or "").strip().lower()

    if act == "clipboard_read":
        if sys.platform == "darwin":
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=5)
            return _cap_text(res.stdout) if res.returncode == 0 else f"Error: {res.stderr}"
        if sys.platform == "win32":
            res = subprocess.run(["powershell", "-Command", "Get-Clipboard"], capture_output=True, text=True, timeout=5)
            return _cap_text(res.stdout) if res.returncode == 0 else f"Error: {res.stderr}"

    if act == "clipboard_write":
        if sys.platform == "darwin":
            res = subprocess.run(["pbcopy"], input=value or target, text=True, capture_output=True, timeout=5)
            return "Copied to clipboard." if res.returncode == 0 else f"Error: {res.stderr}"
        if sys.platform == "win32":
            res = subprocess.run(["clip"], input=value or target, text=True, capture_output=True, timeout=5)
            return "Copied to clipboard." if res.returncode == 0 else f"Error: {res.stderr}"

    if sys.platform != "darwin":
        if act == "open_url":
            import webbrowser
            url = (target or value).strip()
            if not url.startswith(("http://", "https://", "file://")):
                return "Error: open_url requires http://, https://, or file:// URL."
            webbrowser.open(url)
            return f"Opened URL: {url}"
        if act == "open_app" and sys.platform == "win32":
            file_or_app = (target or value).strip()
            if file_or_app:
                os.startfile(file_or_app)  # type: ignore[attr-defined]
                return f"Opened: {file_or_app}"
        if act == "notify":
            return f"Notification: {target or 'Parmana'} — {value or 'Done'}"
        return f"mac_action '{act}' requires macOS."

    if act == "notify":
        title = _escape_applescript(target or "Pramāṇa")
        body = _escape_applescript(value or target or "Done")
        subprocess.run(
            ["osascript", "-e", f'display notification "{body}" with title "{title}"'],
            check=True,
            timeout=5,
        )
        return f"Notification sent: {title}"

    if act == "open_url":
        url = (target or value).strip()
        if not url.startswith(("http://", "https://", "file://")):
            return "Error: open_url requires http://, https://, or file:// URL."
        subprocess.run(["open", url], check=True, timeout=5)
        return f"Opened URL: {url}"

    if act == "open_app":
        app_name = (target or value).strip()
        if not app_name:
            return "Error: specify application name in 'target'."
        subprocess.run(["open", "-a", app_name], check=True, timeout=5)
        return f"Launched app: {app_name}"

    if act == "create_note":
        title = _escape_applescript(target or "Pramāṇa Note")
        body_html = _escape_applescript((value or "").replace("\n", "<br>"))
        script = (
            'tell application "Notes"\n'
            'tell account "iCloud"\n'
            f'make new note at folder "Notes" with properties {{body:"<h1>{title}</h1><p>{body_html}</p>"}}\n'
            'end tell\n'
            'end tell'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            fallback = (
                'tell application "Notes"\n'
                f'make new note with properties {{body:"<h1>{title}</h1><p>{body_html}</p>"}}\n'
                'end tell'
            )
            res2 = subprocess.run(["osascript", "-e", fallback], capture_output=True, text=True, timeout=10)
            if res2.returncode != 0:
                return f"Notes error: {res2.stderr.strip()}"
        return f"Created Apple Note: {target or 'Pramāṇa Note'}"

    if act == "list_notes":
        script = (
            'tell application "Notes"\n'
            'set outList to {}\n'
            'repeat with n in (notes 1 thru (min of {count of notes, 15}))\n'
            'set end of outList to name of n\n'
            'end repeat\n'
            'return outList\n'
            'end tell'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        return res.stdout.strip() if res.returncode == 0 else f"Notes error: {res.stderr.strip()}"

    if act == "add_reminder":
        name = _escape_applescript(target or value or "Reminder")
        notes = _escape_applescript(value if target else "")
        script = (
            'tell application "Reminders"\n'
            f'make new reminder with properties {{name:"{name}", body:"{notes}"}}\n'
            'end tell'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        return f"Added reminder: {target or value}" if res.returncode == 0 else f"Reminders error: {res.stderr.strip()}"

    if act == "speak":
        msg = (value or target).strip()
        if not msg:
            return "Error: specify text to speak."
        subprocess.Popen(["say", msg])
        return f"Speaking: {msg[:80]}"

    return (
        "Unknown mac_action. Supported actions: "
        "clipboard_read, clipboard_write, notify, open_url, open_app, create_note, list_notes, add_reminder, speak"
    )


def workspace_read(file: str = "SOUL.md") -> str:
    """Read an OpenClaw-style workspace file (SOUL.md, USER.md, or HEARTBEAT.md)."""
    ws = AgentWorkspace()
    return ws.read_file(file) or f"({file} is empty)"


def workspace_write(file: str, content: str) -> str:
    """Update SOUL.md, USER.md, or HEARTBEAT.md persistently."""
    ws = AgentWorkspace()
    path = ws.write_file(file, content)
    return f"Updated {path}"


def register_mac_skills(target_registry: Optional[object] = None) -> None:
    reg = registry if target_registry is None else target_registry

    reg.register(Skill(
        name="list_files",
        description="List files in a local folder (supports ~ and glob patterns like '*.py').",
        params=[
            SkillParam("path", "string", "Directory path to list.", required=False, default="."),
            SkillParam("pattern", "string", "Filename glob pattern (e.g. '*.py').", required=False, default="*"),
            SkillParam("max_results", "number", "Max files to return (default 60).", required=False, default=60),
        ],
        handler=list_files,
        tags=["workspace", "files"],
    ))

    reg.register(Skill(
        name="read_file",
        description="Read a local text/code file with line numbers.",
        params=[
            SkillParam("path", "string", "File path to read."),
            SkillParam("start_line", "number", "1-based start line.", required=False, default=1),
            SkillParam("max_lines", "number", "Max lines to read.", required=False, default=200),
        ],
        handler=read_file,
        tags=["workspace", "files"],
    ))

    reg.register(Skill(
        name="write_file",
        description="Create, overwrite, or append text to a local file.",
        params=[
            SkillParam("path", "string", "File path to write."),
            SkillParam("content", "string", "Text content to write."),
            SkillParam("append", "boolean", "Append instead of overwriting.", required=False, default=False),
        ],
        handler=write_file,
        tags=["workspace", "files"],
    ))

    reg.register(Skill(
        name="run_shell",
        description="Run a terminal shell command on the user's Mac and return stdout/stderr.",
        params=[
            SkillParam("command", "string", "Shell command to run."),
            SkillParam("cwd", "string", "Working directory (default '.').", required=False, default="."),
            SkillParam("timeout", "number", "Timeout in seconds (max 60).", required=False, default=20),
        ],
        handler=run_shell,
        tags=["system", "shell"],
        timeout=65.0,
    ))

    reg.register(Skill(
        name="mac_action",
        description=(
            "Trigger native macOS actions: clipboard_read, clipboard_write, notify, "
            "open_url, open_app, create_note, list_notes, add_reminder, speak."
        ),
        params=[
            SkillParam(
                "action",
                "string",
                "Action to perform.",
                enum=[
                    "clipboard_read",
                    "clipboard_write",
                    "notify",
                    "open_url",
                    "open_app",
                    "create_note",
                    "list_notes",
                    "add_reminder",
                    "speak",
                ],
            ),
            SkillParam("target", "string", "Primary target (note title, app name, URL, reminder title).", required=False, default=""),
            SkillParam("value", "string", "Body/value (text for clipboard, notification, note body, speak).", required=False, default=""),
        ],
        handler=mac_action,
        tags=["macos", "automation"],
    ))

    reg.register(Skill(
        name="workspace_read",
        description="Read agent identity/user/heartbeat file (SOUL.md, USER.md, HEARTBEAT.md).",
        params=[
            SkillParam("file", "string", "Filename: SOUL.md, USER.md, or HEARTBEAT.md", required=False, default="SOUL.md"),
        ],
        handler=workspace_read,
        tags=["workspace", "memory"],
    ))

    reg.register(Skill(
        name="workspace_write",
        description="Persist updates to SOUL.md, USER.md, or HEARTBEAT.md across restarts.",
        params=[
            SkillParam("file", "string", "Filename: SOUL.md, USER.md, or HEARTBEAT.md"),
            SkillParam("content", "string", "Full markdown contents to save."),
        ],
        handler=workspace_write,
        tags=["workspace", "memory"],
    ))


register_mac_skills()
