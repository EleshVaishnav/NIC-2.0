"""Pramāṇa — Personal Mail, WhatsApp & Contacts Automation Skills.

Designed for local Mac automation:
- Email (Gmail IMAP/SMTP via GMAIL_EMAIL + GMAIL_APP_PASSWORD in .env, or Apple Mail.app fallback)
- WhatsApp (WhatsApp Desktop URL automation on macOS + Meta Cloud API when configured)
- Contacts lookup (macOS Contacts.app search by name -> email / phone)
"""

from __future__ import annotations

import asyncio
import email
import imaplib
import mimetypes
import os
import re
import smtplib
import subprocess
import sys
import threading
import time
import urllib.parse
from email.header import decode_header
from email.message import EmailMessage
from pathlib import Path
from typing import Optional, Union

import httpx

from Skills.registry import Skill, SkillParam, registry


def _decode_mime(val: Optional[str]) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts)


def _extract_body(msg: email.message.Message, max_chars: int = 4000) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if ctype == "text/plain" and "attachment" not in disp.lower():
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace").strip()[:max_chars]
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    text = re.sub(r"<[^>]+>", " ", payload.decode("utf-8", errors="replace"))
                    return " ".join(text.split())[:max_chars]
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            return payload.decode(charset, errors="replace").strip()[:max_chars]
    return ""


def _gmail_creds() -> tuple[str, str]:
    addr = os.getenv("GMAIL_EMAIL", "").strip()
    pw = "".join(os.getenv("GMAIL_APP_PASSWORD", "").split())
    return addr, pw


def _imap_host() -> str:
    explicit = os.getenv("IMAP_HOST", "").strip()
    if explicit:
        return explicit
    addr = os.getenv("GMAIL_EMAIL", "").strip().lower()
    if "@yahoo." in addr or "@ymail." in addr or "@rocketmail." in addr:
        return "imap.mail.yahoo.com"
    if "@outlook." in addr or "@hotmail." in addr or "@live." in addr:
        return "outlook.office365.com"
    return "imap.gmail.com"


def _smtp_host() -> str:
    explicit = os.getenv("SMTP_HOST", "").strip()
    if explicit:
        return explicit
    addr = os.getenv("GMAIL_EMAIL", "").strip().lower()
    if "@yahoo." in addr or "@ymail." in addr or "@rocketmail." in addr:
        return "smtp.mail.yahoo.com"
    if "@outlook." in addr or "@hotmail." in addr or "@live." in addr:
        return "smtp-mail.outlook.com"
    return "smtp.gmail.com"


def _drafts_mailbox(addr: str) -> str:
    explicit = os.getenv("IMAP_DRAFTS_MAILBOX", "").strip()
    if explicit:
        return explicit
    low = (addr or "").lower()
    if "@yahoo." in low or "@ymail." in low or "@rocketmail." in low:
        return "Draft"
    if "@outlook." in low or "@hotmail." in low or "@live." in low:
        return "Drafts"
    return '"[Gmail]/Drafts"'


def _normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    if len(digits) == 10:
        default_cc = re.sub(r"\D+", "", os.getenv("DEFAULT_COUNTRY_CODE", "91"))
        digits = f"{default_cc}{digits}"
    return digits


def contacts_search(query: str) -> str:
    """Search macOS Contacts.app by name and return matching emails and phone numbers."""
    q = (query or "").strip()
    if not q:
        return "Error: provide a contact name to search."
    if sys.platform != "darwin":
        # Cross-platform fallback: search cached WhatsApp contacts on local bridge
        try:
            wa_url = os.getenv("WA_BRIDGE_URL", "http://127.0.0.1:8765").rstrip("/")
            resp = httpx.get(f"{wa_url}/chats", params={"query": q, "limit": 8}, timeout=4.0)
            if resp.status_code == 200:
                chats = [c for c in (resp.json().get("chats") or []) if not str(c.get("jid", "")).endswith("@g.us")]
                if chats:
                    lines = []
                    for c in chats[:8]:
                        jid = str(c.get("jid", ""))
                        phone = jid.split("@", 1)[0].split(":", 1)[0]
                        lines.append(f"{c.get('name') or phone} | emails:  | phones: +{phone}")
                    return "\n".join(lines)
        except Exception:
            pass
        return f"No contact found for '{q}' (pass phone/email directly or ensure WhatsApp Bridge is running)."

    esc = q.replace("\\", "\\\\").replace('"', '\\"')
    script = (
        'tell application "Contacts"\n'
        f'set matched to (every person whose name contains "{esc}")\n'
        'if (count of matched) = 0 then return "No contact found"\n'
        'set cap to count of matched\n'
        'if cap > 8 then set cap to 8\n'
        'set outLines to {}\n'
        'repeat with p in items 1 thru cap of matched\n'
        'set pname to name of p\n'
        'set ems to {}\n'
        'repeat with e in emails of p\n'
        'set end of ems to value of e\n'
        'end repeat\n'
        'set phs to {}\n'
        'repeat with ph in phones of p\n'
        'set end of phs to value of ph\n'
        'end repeat\n'
        'set AppleScript\'s text item delimiters to ", "\n'
        'set end of outLines to (pname & " | emails: " & (ems as string) & " | phones: " & (phs as string))\n'
        'end repeat\n'
        'set AppleScript\'s text item delimiters to "\n"\n'
        'return outLines as string\n'
        'end tell'
    )
    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
    return res.stdout.strip() if res.returncode == 0 else f"Contacts error: {res.stderr.strip()}"


def _resolve_contact_value(target: str, kind: str) -> str:
    """Resolve a contact name (or Markdown mailto link) to an email or phone."""
    val = (target or "").strip()
    if not val:
        return val
    if kind == "email" and "@" in val:
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", val)
        return m.group(0) if m else val
    if kind == "phone" and sum(c.isdigit() for c in val) >= 7:
        return val
    if sys.platform != "darwin":
        return val
    out = contacts_search(val)
    if kind == "email":
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", out)
        return m.group(0) if m else val
    m = re.search(r"(?:phones:\s*)([+\d][\d\s().-]{6,})", out)
    return m.group(1).strip() if m else val


_IMAP_LOCK = threading.Lock()
_IMAP_CONN: Optional[imaplib.IMAP4_SSL] = None
_IMAP_KEY: Optional[tuple[str, str, str]] = None


def _get_imap() -> imaplib.IMAP4_SSL:
    """Return a reused authenticated IMAP connection (auto-reconnects if closed)."""
    global _IMAP_CONN, _IMAP_KEY
    addr, pw = _gmail_creds()
    host = _imap_host()
    key = (host, addr, pw)
    if _IMAP_CONN is not None and _IMAP_KEY == key:
        try:
            typ, _ = _IMAP_CONN.noop()
            if typ == "OK":
                return _IMAP_CONN
        except Exception:
            pass
        try:
            _IMAP_CONN.logout()
        except Exception:
            pass
        _IMAP_CONN = None

    conn = imaplib.IMAP4_SSL(host)
    conn.login(addr, pw)
    _IMAP_CONN = conn
    _IMAP_KEY = key
    return conn


def _reset_imap() -> None:
    global _IMAP_CONN
    if _IMAP_CONN is not None:
        try:
            _IMAP_CONN.logout()
        except Exception:
            pass
        _IMAP_CONN = None


def _quote_mailbox(mailbox: str) -> str:
    mb = (mailbox or "INBOX").strip().strip('"')
    if any(ch in mb for ch in (" ", "[", "]", "&")):
        return f'"{mb}"'
    return mb


def mail_unread(
    limit: int = 10,
    mailbox: str = "INBOX",
    only_unread: bool = True,
    query: str = "",
) -> str:
    """List or search emails from Gmail IMAP (or Apple Mail.app if configured)."""
    addr, pw = _gmail_creds()
    cap = max(1, min(int(limit), 25))
    q = (query or "").strip()

    if addr and pw:
        with _IMAP_LOCK:
            for attempt in range(2):
                try:
                    imap = _get_imap()
                    sel_typ, _ = imap.select(_quote_mailbox(mailbox), readonly=True)
                    if sel_typ != "OK" and mailbox != '"[Gmail]/All Mail"':
                        sel_typ, _ = imap.select('"[Gmail]/All Mail"', readonly=True)
                    if sel_typ != "OK":
                        return f"IMAP select failed for '{mailbox}'."

                    if q:
                        esc = q.replace('"', "")
                        # When searching by keyword, include read + unread unless explicitly constrained
                        typ, data = imap.search(None, "OR", "FROM", f'"{esc}"', "SUBJECT", f'"{esc}"')
                        if typ != "OK" or not data[0]:
                            typ, data = imap.search(None, "TEXT", f'"{esc}"')
                    else:
                        criterion = "UNSEEN" if only_unread else "ALL"
                        typ, data = imap.search(None, criterion)

                    if typ != "OK":
                        return f"IMAP search failed: {typ}"
                    ids = data[0].split()
                    if not ids:
                        if q:
                            return f"No emails matching '{q}' in {mailbox}."
                        return f"No {'unread ' if only_unread else ''}emails in {mailbox}."

                    recent_ids = list(reversed(ids[-cap:]))
                    id_set = b",".join(reversed(recent_ids))  # ascending for single batched fetch
                    _, msg_data = imap.fetch(
                        id_set, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
                    )

                    parsed_by_id: dict[str, str] = {}
                    for entry in msg_data or []:
                        if not isinstance(entry, tuple) or len(entry) < 2:
                            continue
                        meta_b, raw = entry[0], entry[1]
                        m_uid = re.match(rb"^(\d+)\s+", meta_b)
                        uid_str = m_uid.group(1).decode("ascii") if m_uid else ""
                        hdr = email.message_from_bytes(raw)
                        frm = _decode_mime(hdr.get("From"))
                        subj = _decode_mime(hdr.get("Subject")) or "(no subject)"
                        date = _decode_mime(hdr.get("Date"))
                        if uid_str:
                            parsed_by_id[uid_str] = f"- [id={uid_str}] **{subj}** — from `{frm}` ({date})"

                    lines = [
                        parsed_by_id[mid.decode("utf-8", errors="replace")]
                        for mid in recent_ids
                        if mid.decode("utf-8", errors="replace") in parsed_by_id
                    ]
                    return "\n".join(lines) if lines else "No email headers returned."
                except (imaplib.IMAP4.abort, OSError):
                    _reset_imap()
                    if attempt == 1:
                        raise

    if sys.platform == "darwin":
        script = (
            'tell application "Mail"\n'
            'if (count of accounts) = 0 then return "SETUP_REQUIRED"\n'
            'set outList to {}\n'
            f'set msgs to (messages of inbox whose read status is {str(not only_unread).lower()})\n'
            f'repeat with m in items 1 thru (min of {{count of msgs, {cap}}}) of msgs\n'
            'set end of outList to ("- [id=" & (id of m) & "] " & (subject of m) & " — " & (sender of m))\n'
            'end repeat\n'
            'set AppleScript\'s text item delimiters to "\n"\n'
            'return outList as string\n'
            'end tell'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=12)
        if res.returncode == 0 and res.stdout.strip() != "SETUP_REQUIRED":
            return res.stdout.strip() or "Inbox empty."

    return (
        "Email not configured yet. Add `GMAIL_EMAIL` and a Gmail App Password (`GMAIL_APP_PASSWORD`) "
        "to `.env`, or sign into Apple Mail.app."
    )


def mail_read(message_id: str, mailbox: str = "INBOX") -> str:
    """Read full subject, sender, and body of an email by id."""
    addr, pw = _gmail_creds()
    if not (addr and pw):
        return "Set GMAIL_EMAIL and GMAIL_APP_PASSWORD in .env to read full emails via IMAP."

    with _IMAP_LOCK:
        for attempt in range(2):
            try:
                imap = _get_imap()
                imap.select(_quote_mailbox(mailbox), readonly=True)
                typ, msg_data = imap.fetch(str(message_id).encode(), "(RFC822)")
                if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    return f"Email id '{message_id}' not found."
                msg = email.message_from_bytes(msg_data[0][1])
                frm = _decode_mime(msg.get("From"))
                subj = _decode_mime(msg.get("Subject"))
                date = _decode_mime(msg.get("Date"))
                body = _extract_body(msg)
                att_names: list[str] = []
                for part in msg.walk():
                    fname = part.get_filename()
                    if fname:
                        att_names.append(_decode_mime(fname))
                att_line = f"\nAttachments ({len(att_names)}): {', '.join(att_names)}" if att_names else ""
                return f"Subject: {subj}\nFrom: {frm}\nDate: {date}{att_line}\n\n{body}"
            except (imaplib.IMAP4.abort, OSError):
                _reset_imap()
                if attempt == 1:
                    raise
    return f"Email id '{message_id}' not found."


def mail_download_attachments(
    message_id: str,
    save_dir: str = "~/Downloads/PramanaInbox/mail",
    mailbox: str = "INBOX",
) -> str:
    """Download all file/PDF attachments from an email by id into save_dir."""
    addr, pw = _gmail_creds()
    if not (addr and pw):
        return "Set GMAIL_EMAIL and GMAIL_APP_PASSWORD in .env to download email attachments."

    out_dir = Path(os.path.expanduser(save_dir)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []

    with _IMAP_LOCK:
        for attempt in range(2):
            try:
                imap = _get_imap()
                sel_typ, _ = imap.select(_quote_mailbox(mailbox), readonly=True)
                if sel_typ != "OK" and mailbox != '"[Gmail]/All Mail"':
                    imap.select('"[Gmail]/All Mail"', readonly=True)
                typ, msg_data = imap.fetch(str(message_id).encode(), "(RFC822)")
                if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    return f"Email id '{message_id}' not found."
                msg = email.message_from_bytes(msg_data[0][1])
                for part in msg.walk():
                    raw_name = part.get_filename()
                    if not raw_name:
                        continue
                    fname = re.sub(r"[^a-zA-Z0-9._-]", "_", _decode_mime(raw_name)) or f"att_{message_id}"
                    payload = part.get_payload(decode=True)
                    if not payload:
                        continue
                    dest = out_dir / f"{message_id}_{fname}"
                    dest.write_bytes(payload)
                    saved.append(str(dest))
                if not saved:
                    return f"No attachments found in email id '{message_id}'."
                return f"Downloaded {len(saved)} attachment(s):\n" + "\n".join(f"- {p}" for p in saved)
            except (imaplib.IMAP4.abort, OSError):
                _reset_imap()
                if attempt == 1:
                    raise
    return f"Email id '{message_id}' not found."


def mail_send(
    to: str,
    subject: str,
    body: str,
    draft_only: bool = False,
    attachments: Optional[Union[list[str], str]] = None,
) -> str:
    """Send an email (or save to Drafts if draft_only=True) via Gmail SMTP/IMAP, with optional attachments."""
    resolved_to = _resolve_contact_value(to, "email")
    if "@" not in resolved_to:
        return f"Error: could not resolve valid email address from '{to}'."

    addr, pw = _gmail_creds()
    if not (addr and pw):
        return (
            "Email not configured yet. Add `GMAIL_EMAIL` and `GMAIL_APP_PASSWORD` "
            "(Google Account -> Security -> App Passwords) to `.env`."
        )

    attachment_paths: list[Path] = []
    if attachments:
        raw_list = (
            [x.strip() for x in attachments.split(",") if x.strip()]
            if isinstance(attachments, str)
            else [str(x).strip() for x in attachments if str(x).strip()]
        )
        for raw_p in raw_list:
            p = Path(os.path.expanduser(raw_p)).resolve()
            if not p.exists() or not p.is_file():
                return f"Error: attachment not found: {raw_p}"
            attachment_paths.append(p)

    msg = EmailMessage()
    msg["From"] = addr
    msg["To"] = resolved_to
    msg["Subject"] = subject or "(no subject)"
    msg.set_content(body or "")

    for p in attachment_paths:
        ctype, encoding = mimetypes.guess_type(str(p))
        if ctype is None or encoding is not None:
            ctype = "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(
            p.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=p.name,
        )

    att_note = f" with {len(attachment_paths)} attachment(s)" if attachment_paths else ""
    if draft_only:
        with imaplib.IMAP4_SSL(_imap_host()) as imap:
            imap.login(addr, pw)
            drafts_box = _drafts_mailbox(addr)
            typ, _ = imap.append(drafts_box, None, imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            if typ != "OK" and drafts_box != "Drafts":
                imap.append("Drafts", None, imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        return f"Saved email draft to {resolved_to} (Subject: {msg['Subject']}){att_note}."

    with smtplib.SMTP_SSL(_smtp_host(), 465, timeout=45) as smtp:
        smtp.login(addr, pw)
        smtp.send_message(msg)
    return f"Email sent to {resolved_to} (Subject: {msg['Subject']}){att_note}."


async def whatsapp_send(
    to: str,
    message: str,
    auto_send: bool = False,
) -> str:
    """Send or pre-fill a WhatsApp message to a phone number or Contacts name."""
    raw_target = _resolve_contact_value(to, "phone")
    phone = _normalize_phone(raw_target)
    if len(phone) < 8:
        return f"Error: could not resolve phone number from '{to}'."
    text = (message or "").strip()
    if not text:
        return "Error: WhatsApp message cannot be empty."

    # 1. If Meta WhatsApp Cloud API is configured, send cleanly via API
    wa_token = os.getenv("WHATSAPP_TOKEN", "").strip()
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    if wa_token and phone_id:
        url = f"https://graph.facebook.com/v19.0/{phone_id}/messages"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {wa_token}"},
                json={
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": phone,
                    "type": "text",
                    "text": {"preview_url": False, "body": text[:4000]},
                },
            )
            resp.raise_for_status()
        return f"WhatsApp sent via Cloud API to +{phone}."

    # 2. Local WhatsApp Desktop URL handler (macOS or Windows)
    encoded = urllib.parse.quote(text)
    wa_url = f"whatsapp://send?phone={phone}&text={encoded}"
    if sys.platform == "win32":
        import webbrowser
        try:
            os.startfile(wa_url)  # type: ignore[attr-defined]
        except Exception:
            webbrowser.open(f"https://wa.me/{phone}?text={encoded}")
        return f"Opened WhatsApp chat for +{phone} with pre-filled message ready to send."

    if sys.platform != "darwin":
        return "WhatsApp Desktop automation requires macOS/Windows (use wa_safe_send with local bridge)."

    subprocess.run(["open", wa_url], check=True, timeout=8)

    if auto_send:
        await asyncio.sleep(1.5)
        script = (
            'tell application "WhatsApp" to activate\n'
            'delay 0.4\n'
            'tell application "System Events" to key code 36'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8)
        if res.returncode != 0:
            return (
                f"Opened WhatsApp chat for +{phone} with message pre-filled. "
                "Press Return to send (grant Accessibility permission to allow auto_send)."
            )
        return f"WhatsApp message sent via WhatsApp.app to +{phone}."

    return f"Opened WhatsApp chat for +{phone} with pre-filled message ready to send."


def register_mail_whatsapp_skills(target_registry: Optional[object] = None) -> None:
    reg = registry if target_registry is None else target_registry

    reg.register(Skill(
        name="contacts_search",
        description="Search macOS Contacts by name to find someone's email or phone number.",
        params=[SkillParam("query", "string", "Person's name to search.")],
        handler=contacts_search,
        tags=["contacts", "mail", "whatsapp"],
    ))

    reg.register(Skill(
        name="mail_unread",
        description="List or search emails from Gmail inbox (supports optional keyword query like 'github').",
        params=[
            SkillParam("limit", "number", "Max emails to return (default 10).", required=False, default=10),
            SkillParam("mailbox", "string", "Mailbox folder (default INBOX).", required=False, default="INBOX"),
            SkillParam("only_unread", "boolean", "Only unread emails (default true).", required=False, default=True),
            SkillParam("query", "string", "Optional keyword to search sender/subject (e.g. 'github').", required=False, default=""),
        ],
        handler=mail_unread,
        tags=["mail"],
        timeout=25.0,
    ))

    reg.register(Skill(
        name="mail_read",
        description="Read full body and list attachment filenames of an email by message id returned by mail_unread.",
        params=[
            SkillParam("message_id", "string", "Email ID from mail_unread."),
            SkillParam("mailbox", "string", "Mailbox folder (default INBOX).", required=False, default="INBOX"),
        ],
        handler=mail_read,
        tags=["mail"],
        timeout=25.0,
    ))

    reg.register(Skill(
        name="mail_download_attachments",
        description="Download all PDF/image attachments from an email ID into ~/Downloads/PramanaInbox/mail (or custom folder).",
        params=[
            SkillParam("message_id", "string", "Email ID from mail_unread."),
            SkillParam("save_dir", "string", "Destination folder (default ~/Downloads/PramanaInbox/mail).", required=False, default="~/Downloads/PramanaInbox/mail"),
            SkillParam("mailbox", "string", "Mailbox folder (default INBOX).", required=False, default="INBOX"),
        ],
        handler=mail_download_attachments,
        tags=["mail"],
        timeout=35.0,
    ))

    reg.register(Skill(
        name="mail_send",
        description="Send an email (or save draft) via Gmail, supporting file/PDF attachments.",
        params=[
            SkillParam("to", "string", "Recipient email address or Contact name."),
            SkillParam("subject", "string", "Email subject."),
            SkillParam("body", "string", "Plain text email body."),
            SkillParam("draft_only", "boolean", "Save to Drafts instead of sending (default false).", required=False, default=False),
            SkillParam("attachments", "string", "Optional comma-separated file paths (e.g. '~/Downloads/2.pdf, ~/Downloads/3.pdf').", required=False, default=""),
        ],
        handler=mail_send,
        tags=["mail"],
        timeout=50.0,
    ))

    reg.register(Skill(
        name="whatsapp_send",
        description="Open or send a WhatsApp message via WhatsApp Desktop (or Cloud API) by phone or Contact name.",
        params=[
            SkillParam("to", "string", "Phone number (e.g. +9198...) or Contact name."),
            SkillParam("message", "string", "Message text to send or pre-fill."),
            SkillParam("auto_send", "boolean", "If true, press Return inside WhatsApp.app after opening.", required=False, default=False),
        ],
        handler=whatsapp_send,
        tags=["whatsapp"],
        timeout=20.0,
    ))


register_mail_whatsapp_skills()
