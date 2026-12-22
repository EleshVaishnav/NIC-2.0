"""Tests for NIC 2.0 cross-platform Win/Mac PDF/contacts, Web UI API, and launchers."""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx

from Skills import mac_actions as ma
from Skills import mail_whatsapp as mw
from Skills.registry import SkillResult
import web_ui


def test_windows_pdf_extraction_uses_pypdf(tmp_path: Path, monkeypatch):
    import pypdf

    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    monkeypatch.setattr(ma.sys, "platform", "win32")

    class _FakePage:
        def extract_text(self):
            return "Quarterly Technical Report\nSection 1: Overview"

    class _FakeReader:
        def __init__(self, p):
            assert str(pdf) == p
            self.pages = [_FakePage()]

    monkeypatch.setattr(pypdf, "PdfReader", _FakeReader)

    out = ma._extract_pdf_text(pdf)
    assert "Quarterly Technical Report" in out
    assert "--- Page 1 ---" in out


def test_windows_contacts_search_uses_wa_bridge(monkeypatch):
    monkeypatch.setattr(mw.sys, "platform", "win32")
    monkeypatch.setattr(
        mw.httpx,
        "get",
        lambda url, params=None, timeout=4.0: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "chats": [
                    {"jid": "919999900001@s.whatsapp.net", "name": "Demo Contact"},
                    {"jid": "12345@g.us", "name": "Group Skip"},
                ]
            },
        ),
    )
    res = mw.contacts_search("Demo")
    assert "Demo Contact" in res
    assert "+919999900001" in res
    assert "Group Skip" not in res


def test_nic_web_ui_endpoints(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=AIzaTestKey123456\n", encoding="utf-8")

    class _FakeRouter:
        def list_providers(self):
            return ["gemini", "openai"]

    class _FakeRegistry:
        async def call(self, skill, args):
            return SkillResult(skill_name=skill, success=True, output=f"ran:{skill}:{args}", latency_ms=12.0)

    class _FakeAgent:
        _provider = "gemini"
        _stream = True
        _cfg = {"routing": {"code": "openai", "fast": "groq"}}
        _router = _FakeRouter()
        _registry = _FakeRegistry()

        def status(self):
            return {"provider": "gemini", "model": "gemini-2.5-flash", "providers_loaded": ["gemini"], "routing": self._cfg["routing"], "skills": [], "session_turns": 0, "vector_chunks": 0}

        def set_provider(self, prov):
            self._provider = prov

    class _FakeState:
        active_thread_id = None
        thread_store = None
        scheduler = None

        def telegram_running(self):
            return False

        def wa_running(self):
            return False

    class _FakeCtx:
        env_path = str(env_file)
        agent = _FakeAgent()
        state = _FakeState()

        def run_coro(self, coro, timeout=60.0):
            import asyncio
            return asyncio.run(coro)

    server = ThreadingHTTPServer(("127.0.0.1", 0), web_ui.make_handler(_FakeCtx()))
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        base = f"http://127.0.0.1:{port}"
        r_html = httpx.get(f"{base}/")
        assert r_html.status_code == 200
        assert "NIC 2.0" in r_html.text
        assert "Insurance" not in r_html.text

        r_st = httpx.get(f"{base}/api/status")
        assert r_st.status_code == 200
        assert r_st.json()["provider"] == "gemini"

        r_sk = httpx.post(f"{base}/api/skill", json={"skill": "calculator", "args": {"expression": "2+2"}})
        assert r_sk.status_code == 200
        assert r_sk.json()["success"] is True

        r_b = httpx.post(f"{base}/api/bench", json={"sim": True})
        assert r_b.status_code == 200
        assert len(r_b.json()["rows"]) == 2
    finally:
        server.shutdown()


def test_cross_platform_launchers_exist():
    root = Path(__file__).resolve().parent.parent
    for fname in ("install.bat", "start_windows.bat", "install_mac.sh", "start_mac.command"):
        assert (root / fname).exists(), f"Missing {fname}"
    assert (root / "NICMac" / "Package.swift").exists()
