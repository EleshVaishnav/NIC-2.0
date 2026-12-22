"""Tests for Mail, WhatsApp, and Contacts automation skills."""

import asyncio
from types import SimpleNamespace

import Skills.mail_whatsapp as mw
from Skills.registry import registry


def test_mail_and_whatsapp_skills_registered():
    for name in ("contacts_search", "mail_unread", "mail_read", "mail_download_attachments", "mail_send", "whatsapp_send"):
        assert registry.has(name)


def test_mail_unread_and_send_with_mocked_imap_smtp(monkeypatch):
    monkeypatch.setenv("GMAIL_EMAIL", "test.office@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd-efgh-ijkl-mnop")

    class _FakeIMAP:
        def __init__(self, host):
            self.host = host

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, pw):
            assert user == "test.office@example.com"

        def select(self, mailbox, readonly=True):
            return ("OK", [b"1"])

        def search(self, charset, criterion):
            return ("OK", [b"42"])

        def fetch(self, msg_id, spec):
            raw = b"From: alice@example.com\r\nSubject: Invoice Due\r\nDate: Mon, 1 Jan 2026 10:00:00 +0000\r\n\r\nHi Elesh"
            return ("OK", [(b"42 (RFC822)", raw)])

        def append(self, folder, flags, date_time, data):
            assert b"Invoice Reply" in data
            return ("OK", [])

    sent_msgs = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=20):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, pw):
            pass

        def send_message(self, msg):
            sent_msgs.append(msg)

    monkeypatch.setattr(mw.imaplib, "IMAP4_SSL", _FakeIMAP)
    monkeypatch.setattr(mw.smtplib, "SMTP_SSL", _FakeSMTP)

    inbox = mw.mail_unread(limit=5)
    assert "Invoice Due" in inbox
    assert "alice@example.com" in inbox

    full = mw.mail_read("42")
    assert "Hi Elesh" in full

    draft_res = mw.mail_send("alice@example.com", "Invoice Reply", "Draft body", draft_only=True)
    assert "Saved email draft" in draft_res

    send_res = mw.mail_send("alice@example.com", "Final Subject", "Hello Alice", draft_only=False)
    assert "Email sent" in send_res
    assert len(sent_msgs) == 1
    assert sent_msgs[0]["To"] == "alice@example.com"


def test_whatsapp_send_builds_macos_deeplink(monkeypatch):
    monkeypatch.setenv("DEFAULT_COUNTRY_CODE", "91")
    monkeypatch.delenv("WHATSAPP_TOKEN", raising=False)
    monkeypatch.delenv("WHATSAPP_PHONE_NUMBER_ID", raising=False)
    monkeypatch.setattr(mw.sys, "platform", "darwin")

    launched = []

    def fake_run(cmd, **kwargs):
        launched.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mw.subprocess, "run", fake_run)

    out = asyncio.run(mw.whatsapp_send("9876543210", "Hey, meeting at 5pm", auto_send=False))
    assert "+919876543210" in out
    assert launched == [["open", "whatsapp://send?phone=919876543210&text=Hey%2C%20meeting%20at%205pm"]]


def test_mail_send_supports_attachments_markdown_email_and_mismatched_xml(tmp_path, monkeypatch):
    from core.agent import _parse_tool_calls, _strip_tool_calls

    malformed = '<tool name="mail_send"><args>{"to":"a@b.com","subject":"Hi","body":"yo"}</args></Email>'
    calls = _parse_tool_calls(malformed)
    assert calls == [{"tool": "mail_send", "args": {"to": "a@b.com", "subject": "Hi", "body": "yo"}}]
    assert _strip_tool_calls(malformed) == ""

    pdf = tmp_path / "2.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake pdf")
    monkeypatch.setenv("GMAIL_EMAIL", "test.office@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")

    sent = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=45):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, pw):
            assert pw == "abcdefghijklmnop"

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(mw.smtplib, "SMTP_SSL", _FakeSMTP)
    res = mw.mail_send(
        to="[elesh0291@gmail.com](mailto:elesh0291@gmail.com)",
        subject="Lecture 2",
        body="Attached",
        draft_only=False,
        attachments=str(pdf),
    )
    assert "with 1 attachment(s)" in res
    assert sent[0]["To"] == "elesh0291@gmail.com"
    atts = list(sent[0].iter_attachments())
    assert len(atts) == 1
    assert atts[0].get_filename() == "2.pdf"


def test_yahoo_mail_auto_hosts_and_draft_folder(monkeypatch):
    monkeypatch.delenv("IMAP_HOST", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("IMAP_DRAFTS_MAILBOX", raising=False)
    monkeypatch.setenv("GMAIL_EMAIL", "agent.desk@yahoo.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "yahooapppass")

    assert mw._imap_host() == "imap.mail.yahoo.com"
    assert mw._smtp_host() == "smtp.mail.yahoo.com"
    assert mw._drafts_mailbox("agent.desk@yahoo.com") == "Draft"

    appended_boxes = []

    class _FakeYahooIMAP:
        def __init__(self, host):
            assert host == "imap.mail.yahoo.com"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, pw):
            assert user == "agent.desk@yahoo.com"

        def append(self, folder, flags, dt, data):
            appended_boxes.append(folder)
            return ("OK", [])

    monkeypatch.setattr(mw.imaplib, "IMAP4_SSL", _FakeYahooIMAP)
    res = mw.mail_send("broker@yahoo.com", "Policy", "Draft", draft_only=True)
    assert "Saved email draft" in res
    assert appended_boxes == ["Draft"]
