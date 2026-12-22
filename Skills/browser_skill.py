"""Pramāṇa — Native Browser Automation & Web Reader Skill.

Zero external browser binary bloat:
- `open`: opens URLs in Chrome / default macOS browser
- `read`: fetches live DOM text & top links via httpx + HTMLParser, or reads active Chrome/Safari tab text
- `active_tab`: reads active browser tab title & URL
- `js`: runs JavaScript (click, fill, extract) in the active Chrome/Safari tab on macOS
- `screenshot`: captures current screen to PNG for Vision inspection
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

import httpx

from Skills.registry import Skill, SkillParam, registry

_SKIP_TAGS = {"script", "style", "noscript", "svg", "head"}
_MAX_TEXT = 7000


class _ReadableHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self.text_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._cur_href: Optional[str] = None
        self._cur_link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]):
        low = tag.lower()
        if low in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if low == "a":
            href = dict(attrs).get("href")
            if href and href.startswith(("http://", "https://")):
                self._cur_href = href
                self._cur_link_text = []

    def handle_endtag(self, tag: str):
        low = tag.lower()
        if low in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if low == "a" and self._cur_href:
            label = " ".join("".join(self._cur_link_text).split())
            if label and len(self.links) < 15:
                self.links.append((label[:60], self._cur_href))
            self._cur_href = None
            self._cur_link_text = []

    def handle_data(self, data: str):
        if self._skip_depth > 0:
            return
        cleaned = " ".join(data.split())
        if cleaned:
            self.text_parts.append(cleaned)
            if self._cur_href is not None:
                self._cur_link_text.append(cleaned)


def parse_html_readable(html: str) -> str:
    parser = _ReadableHTMLParser()
    parser.feed(html)
    body = " ".join(parser.text_parts)
    if len(body) > _MAX_TEXT:
        body = body[:_MAX_TEXT] + f"\n... [truncated {len(body) - _MAX_TEXT} chars]"
    out = [body or "(empty page text)"]
    if parser.links:
        out.append("\n## Links\n" + "\n".join(f"- [{label}]({href})" for label, href in parser.links))
    return "\n".join(out)


def _osascript(script: str, timeout: int = 10) -> tuple[int, str, str]:
    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    return res.returncode, res.stdout.strip(), res.stderr.strip()


def _escape_as(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


async def browser(
    action: str = "read",
    url: str = "",
    value: str = "",
) -> str:
    """Inspect, open, script, or screenshot browser pages."""
    act = (action or "read").strip().lower()

    if act == "open":
        target = (url or value).strip()
        if not target.startswith(("http://", "https://")):
            return "Error: 'url' must start with http:// or https://"
        if sys.platform == "darwin":
            subprocess.run(["open", target], check=True, timeout=5)
            return f"Opened in browser: {target}"
        return f"URL ready: {target}"

    if act == "read":
        target = (url or "").strip()
        if target:
            if not target.startswith(("http://", "https://")):
                return "Error: 'url' must start with http:// or https://"
            async with httpx.AsyncClient(
                timeout=15.0,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) AppleWebKit/537.36 Chrome/126.0"},
            ) as client:
                resp = await client.get(target)
                resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            if "html" in ctype or "<html" in resp.text[:400].lower():
                return f"# {target} (HTTP {resp.status_code})\n\n" + parse_html_readable(resp.text)
            return f"# {target} (HTTP {resp.status_code})\n\n{resp.text[:_MAX_TEXT]}"

        if sys.platform != "darwin":
            return "Error: specify 'url' on non-macOS systems."
        chrome_script = (
            'tell application "Google Chrome"\n'
            'if (count of windows) > 0 then\n'
            'set t to active tab of front window\n'
            'return (title of t) & "\n" & (URL of t) & "\n\n" & (execute t javascript "document.body ? document.body.innerText.slice(0, 6000) : \'\'")\n'
            'end if\n'
            'end tell'
        )
        rc, out, err = _osascript(chrome_script)
        if rc == 0 and out:
            return out
        safari_script = (
            'tell application "Safari"\n'
            'if (count of documents) > 0 then\n'
            'return (name of front document) & "\n" & (URL of front document) & "\n\n" & (do JavaScript "document.body ? document.body.innerText.slice(0, 6000) : \'\'" in front document)\n'
            'end if\n'
            'end tell'
        )
        rc2, out2, err2 = _osascript(safari_script)
        return out2 if (rc2 == 0 and out2) else f"Browser read note: pass 'url' or open a Chrome/Safari tab ({err or err2})."

    if act == "active_tab":
        if sys.platform != "darwin":
            return "active_tab requires macOS."
        rc, out, _ = _osascript(
            'tell application "Google Chrome" to return (title of active tab of front window) & " | " & (URL of active tab of front window)'
        )
        if rc == 0 and out:
            return out
        rc2, out2, err2 = _osascript(
            'tell application "Safari" to return (name of front document) & " | " & (URL of front document)'
        )
        return out2 if (rc2 == 0 and out2) else f"No active Chrome/Safari tab found ({err2})."

    if act == "js":
        if sys.platform != "darwin":
            return "js execution requires macOS Chrome or Safari."
        js_code = (value or url).strip()
        if not js_code:
            return "Error: pass JavaScript code in 'value'."
        esc = _escape_as(js_code)
        rc, out, err = _osascript(
            f'tell application "Google Chrome" to execute active tab of front window javascript "{esc}"'
        )
        if rc == 0:
            return out or "(executed in Chrome)"
        rc2, out2, err2 = _osascript(
            f'tell application "Safari" to do JavaScript "{esc}" in front document'
        )
        return out2 or "(executed in Safari)" if rc2 == 0 else f"JS error: {err or err2}"

    if act == "screenshot":
        if sys.platform != "darwin":
            return "screenshot requires macOS."
        out_dir = Path("/tmp")
        out_path = out_dir / f"pramana_screen_{int(time.time())}.png"
        res = subprocess.run(["screencapture", "-x", str(out_path)], capture_output=True, text=True, timeout=10)
        return str(out_path) if res.returncode == 0 else f"Screenshot error: {res.stderr}"

    return "Unknown browser action. Supported: open, read, active_tab, js, screenshot"


def register_browser_skill(target_registry: Optional[object] = None) -> None:
    reg = registry if target_registry is None else target_registry
    reg.register(
        Skill(
            name="browser",
            description="Open URLs, read webpage text & links (or active Chrome/Safari tab), execute JS, or capture screen.",
            params=[
                SkillParam(
                    "action",
                    "string",
                    "Browser operation.",
                    enum=["open", "read", "active_tab", "js", "screenshot"],
                    required=False,
                    default="read",
                ),
                SkillParam("url", "string", "URL for open/read actions.", required=False, default=""),
                SkillParam("value", "string", "JavaScript snippet for 'js' action.", required=False, default=""),
            ],
            handler=browser,
            tags=["browser", "web"],
            timeout=20.0,
        )
    )


register_browser_skill()
