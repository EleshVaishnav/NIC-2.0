"""
Skills/wa_bridge_skill.py — Local WhatsApp Linked-Device Bridge + Anti-Spam Protocol

Connects to the local Baileys HTTP bridge on 127.0.0.1:8765 (never external relays)
so Parmana can:
  - Read WhatsApp chats & messages (`wa_list_chats`, `wa_read_chat`) — 100% read-only
  - Auto-download customer PDFs/photos (`wa_download_media` -> ~/Downloads/PramanaInbox/whatsapp/)
  - Inspect & enforce strict Anti-Spam / No-Bulk rules (`wa_policy_status`, `wa_safe_send`)
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from Skills.registry import Skill, SkillParam, registry

WA_BRIDGE_URL = os.getenv("WA_BRIDGE_URL", "http://127.0.0.1:8765").rstrip("/")
WA_RATE_PATH = Path(
    os.getenv("WA_RATE_PATH", str(Path.home() / ".parmana" / "wa_rate_state.json"))
).expanduser()


def normalize_jid(target: str) -> str:
    t = str(target or "").strip()
    if not t:
        return ""
    if "@" in t:
        return t
    digits = re.sub(r"[^\d]", "", t)
    if not digits:
        return t
    if len(digits) == 10:
        cc = re.sub(r"[^\d]", "", os.getenv("DEFAULT_COUNTRY_CODE", "91")) or "91"
        digits = f"{cc}{digits}"
    return f"{digits}@s.whatsapp.net"


def _jid_user(jid: str) -> str:
    return str(jid or "").split("@", 1)[0].split(":", 1)[0]


@dataclass
class AntiSpamPolicy:
    """Code-enforced anti-spam & no-bulk protocol for WhatsApp outbound messages."""

    min_cooldown_sec: float = float(os.getenv("WA_MIN_COOLDOWN_MS", "3000")) / 1000.0
    max_per_minute: int = int(os.getenv("WA_MAX_PER_MIN", "3"))
    max_per_hour: int = int(os.getenv("WA_MAX_PER_HOUR", "15"))
    max_per_day: int = int(os.getenv("WA_MAX_PER_DAY", "30"))
    dedup_window_sec: int = int(os.getenv("WA_DEDUP_SEC", "600"))
    max_message_chars: int = int(os.getenv("WA_MAX_CHARS", "1800"))
    allow_external_send: bool = os.getenv("WA_ALLOW_EXTERNAL_SEND", "1") != "0"
    allowed_send_jids: set[str] = field(default_factory=set)

    @classmethod
    def from_env(cls) -> "AntiSpamPolicy":
        raw = os.getenv("WA_ALLOWED_SEND_JIDS", "").strip()
        allowed = {normalize_jid(x) for x in raw.split(",") if x.strip()}
        return cls(
            min_cooldown_sec=float(os.getenv("WA_MIN_COOLDOWN_MS", "3000")) / 1000.0,
            max_per_minute=int(os.getenv("WA_MAX_PER_MIN", "3")),
            max_per_hour=int(os.getenv("WA_MAX_PER_HOUR", "15")),
            max_per_day=int(os.getenv("WA_MAX_PER_DAY", "30")),
            dedup_window_sec=int(os.getenv("WA_DEDUP_SEC", "600")),
            max_message_chars=int(os.getenv("WA_MAX_CHARS", "1800")),
            allow_external_send=os.getenv("WA_ALLOW_EXTERNAL_SEND", "1") != "0",
            allowed_send_jids=allowed,
        )


def load_rate_state(path: Path | None = None) -> dict[str, Any]:
    target = path or WA_RATE_PATH
    try:
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            return {
                "timestamps": list(data.get("timestamps", [])),
                "recentHashes": list(data.get("recentHashes", [])),
                "lastSentAt": float(data.get("lastSentAt", 0)),
                "blockedCount": int(data.get("blockedCount", 0)),
            }
    except Exception:
        pass
    return {"timestamps": [], "recentHashes": [], "lastSentAt": 0.0, "blockedCount": 0}


def save_rate_state(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or WA_RATE_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except Exception:
        pass


def check_outbound_policy(
    to: Any,
    message: str = "",
    *,
    self_jid: str | None = None,
    policy: AntiSpamPolicy | None = None,
    rate_path: Path | None = None,
    now_ms: float | None = None,
    file_path: str = "",
) -> tuple[bool, str, str]:
    """
    Validate an outbound WhatsApp send against strict anti-spam/no-bulk rules.
    Returns (allowed, resolved_jid_or_empty, reason_or_sig).
    """
    pol = policy or AntiSpamPolicy.from_env()

    if isinstance(to, (list, tuple, set)):
        return False, "", "BULK_BLOCKED: Array of recipients rejected; single target only."

    to_str = str(to or "").strip()
    if not to_str:
        return False, "", "EMPTY_TARGET: Recipient JID or phone number required."

    if re.search(r"[,;\n]", to_str):
        return (
            False,
            "",
            "BULK_BLOCKED: Multiple comma/newline targets rejected by anti-spam protocol.",
        )

    has_file = bool(str(file_path or "").strip())
    text = str(message or "").strip()
    if not text and not has_file:
        return False, "", "EMPTY_MESSAGE: Cannot send blank message without file_path."

    if len(text) > pol.max_message_chars:
        return False, "", f"MESSAGE_TOO_LONG: Exceeds {pol.max_message_chars} chars limit."

    if to_str.lower() == "self":
        if not self_jid:
            target_jid = "self@s.whatsapp.net"
        else:
            target_jid = self_jid
    else:
        target_jid = normalize_jid(to_str)

    if (
        "@broadcast" in target_jid
        or target_jid == "status@broadcast"
        or "@newsletter" in target_jid
    ):
        return (
            False,
            "",
            "BROADCAST_BLOCKED: Broadcast/status/newsletter sends are permanently disabled.",
        )

    if target_jid.endswith("@g.us"):
        return (
            False,
            "",
            "GROUP_BLOCKED: Sending to WhatsApp groups is blocked to prevent spam/bans.",
        )

    target_user = _jid_user(target_jid)
    self_user = _jid_user(self_jid or "")
    is_self = (to_str.lower() == "self") or bool(self_user and target_user == self_user)
    allowed_users = {_jid_user(j) for j in pol.allowed_send_jids}
    is_allowlisted = (target_jid in pol.allowed_send_jids) or (target_user in allowed_users)

    if not pol.allow_external_send and not is_self and not is_allowlisted:
        return (
            False,
            "",
            "ALLOWLIST_BLOCKED: Read-only anti-spam mode active. Outbound WhatsApp allowed only for 'self' or WA_ALLOWED_SEND_JIDS.",
        )

    now = float(now_ms if now_ms is not None else time.time() * 1000.0)
    state = load_rate_state(rate_path)
    timestamps = [float(ts) for ts in state["timestamps"] if now - float(ts) < 86_400_000]
    recent_hashes = [
        entry
        for entry in state["recentHashes"]
        if isinstance(entry, dict) and now - float(entry.get("ts", 0)) < pol.dedup_window_sec * 1000
    ]

    last_sent = float(state.get("lastSentAt", 0) or 0)
    if last_sent and (now - last_sent) < (pol.min_cooldown_sec * 1000.0):
        wait_sec = int(((pol.min_cooldown_sec * 1000.0) - (now - last_sent) + 999) // 1000)
        return False, "", f"COOLDOWN_ACTIVE: Wait {wait_sec}s before sending another message."

    per_min = sum(1 for ts in timestamps if now - ts < 60_000)
    if per_min >= pol.max_per_minute:
        return False, "", f"RATE_LIMIT_MINUTE: Max {pol.max_per_minute} messages/minute reached."

    per_hour = sum(1 for ts in timestamps if now - ts < 3_600_000)
    if per_hour >= pol.max_per_hour:
        return False, "", f"RATE_LIMIT_HOUR: Max {pol.max_per_hour} messages/hour reached."

    if len(timestamps) >= pol.max_per_day:
        return False, "", f"RATE_LIMIT_DAY: Max {pol.max_per_day} messages/day reached."

    norm_text = re.sub(r"\s+", " ", text.lower())
    file_tag = Path(file_path).name if has_file else ""
    sig = f"{target_user}::{norm_text}::{file_tag}" if has_file else f"{target_user}::{norm_text}"
    if any(entry.get("sig") == sig for entry in recent_hashes):
        return (
            False,
            "",
            f"DUPLICATE_BLOCKED: Identical message to {target_user} within {pol.dedup_window_sec}s.",
        )

    return True, target_jid, sig


def record_outbound_send(
    sig: str,
    *,
    dedup_window_sec: int = 600,
    rate_path: Path | None = None,
    now_ms: float | None = None,
) -> None:
    now = float(now_ms if now_ms is not None else time.time() * 1000.0)
    state = load_rate_state(rate_path)
    timestamps = [float(ts) for ts in state["timestamps"] if now - float(ts) < 86_400_000]
    recent_hashes = [
        entry
        for entry in state["recentHashes"]
        if isinstance(entry, dict) and now - float(entry.get("ts", 0)) < dedup_window_sec * 1000
    ]
    timestamps.append(now)
    recent_hashes.append({"sig": sig, "ts": now})
    state["timestamps"] = timestamps
    state["recentHashes"] = recent_hashes
    state["lastSentAt"] = now
    save_rate_state(state, rate_path)


async def _bridge_get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{WA_BRIDGE_URL}{path}", params=params or {})
        resp.raise_for_status()
        return resp.json()


async def _bridge_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(f"{WA_BRIDGE_URL}{path}", json=payload)
        return resp.json()


async def wa_policy_status() -> str:
    """Return current anti-spam protocol limits, usage, and WhatsApp bridge status."""
    pol = AntiSpamPolicy.from_env()
    state = load_rate_state()
    now = time.time() * 1000.0
    sent_min = sum(1 for ts in state["timestamps"] if now - float(ts) < 60_000)
    sent_day = sum(1 for ts in state["timestamps"] if now - float(ts) < 86_400_000)

    bridge_info = "bridge=offline (start WhatsApp Bridge in Settings -> Mail/WA)"
    try:
        st = await _bridge_get("/status")
        bridge_info = (
            f"bridge={st.get('status', 'unknown')} "
            f"connected={st.get('connected', False)} "
            f"chats_cached={st.get('chatsCached', 0)}"
        )
        if st.get("hasQr"):
            bridge_info += f" qr_ready=true (http://127.0.0.1:8765/qr?format=html)"
    except Exception:
        pass

    allowlist = ", ".join(sorted(pol.allowed_send_jids)) or "self-chat only"
    return (
        f"WhatsApp Anti-Spam Protocol:\n"
        f"- Mode: {'external-enabled (rate-limited)' if pol.allow_external_send else 'read-only + allowlist-only'}\n"
        f"- Allowlisted JIDs: {allowlist}\n"
        f"- Bulk/Groups/Broadcasts: BLOCKED permanently\n"
        f"- Limits: {pol.max_per_minute}/min, {pol.max_per_hour}/hr, {pol.max_per_day}/day, {pol.min_cooldown_sec:.0f}s cooldown, {pol.dedup_window_sec}s dedup\n"
        f"- Used today: {sent_day}/{pol.max_per_day} (last min: {sent_min}/{pol.max_per_minute}, blocked attempts: {state.get('blockedCount', 0)})\n"
        f"- Bridge: {bridge_info}"
    )


def _fmt_ts(ts: Any) -> str:
    try:
        val = int(ts or 0)
        if val <= 0:
            return ""
        from datetime import datetime
        return datetime.fromtimestamp(val).strftime("%d %b %H:%M")
    except Exception:
        return ""


def _devanagari_to_latin(text: str) -> str:
    """Lightweight Devanagari -> ASCII phonetic transliteration for Hindi group/contact lookup."""
    cmap = {
        "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
        "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
        "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
        "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
        "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
        "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
        "ष": "sh", "स": "s", "ह": "h", "क्ष": "ksh", "त्र": "tr", "ज्ञ": "gy",
        "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u",
        "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ं": "n", "ँ": "n", "ः": "h",
        "्": "", "़": "",
    }
    consonants = set("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह")
    matras = set("ािीुूेैोौ्")
    out: list[str] = []
    chars = list(text or "")
    for idx, ch in enumerate(chars):
        if ch in cmap:
            out.append(cmap[ch])
            # Add implicit 'a' schwa when followed by another consonant (basic Hindi readability)
            if ch in consonants and idx + 1 < len(chars):
                nxt = chars[idx + 1]
                if nxt not in matras and nxt not in (" ", "\t", "\n") and nxt in cmap:
                    out.append("a")
        else:
            out.append(ch.lower())
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _chat_matches_query(chat: dict[str, Any], query: str) -> bool:
    q = (query or "").strip().lower()
    if not q:
        return True
    name = str(chat.get("name") or "")
    jid = str(chat.get("jid") or "")
    preview = str(chat.get("lastMessagePreview") or "")
    blob = f"{name} {jid} {preview}".lower()
    if q in blob:
        return True
    latin_name = _devanagari_to_latin(name)
    latin_preview = _devanagari_to_latin(preview)
    latin_blob = f"{latin_name} {latin_preview}"
    if q in latin_blob:
        return True
    q_flat = re.sub(r"[\s_-]+", "", q)
    blob_flat = re.sub(r"[\s_-]+", "", f"{name} {latin_name}".lower())
    if q_flat and q_flat in blob_flat:
        return True
    tokens = [t for t in re.split(r"\s+", q) if len(t) >= 2 and t not in ("ji", "ka", "ke", "ki", "ko", "me", "se", "wala", "wale", "group", "chat")]
    return bool(tokens) and all(t in latin_blob or t in blob for t in tokens)


async def wa_list_chats(query: str = "", limit: int = 12, unread_only: bool = False) -> str:
    """List recent WhatsApp chats cached by the local bridge (100% read-only)."""
    try:
        params: dict[str, Any] = {"query": query, "limit": limit}
        if unread_only:
            params["unread_only"] = "1"
        data = await _bridge_get("/chats", params=params)
    except Exception as exc:
        return f"WhatsApp bridge unavailable ({exc}). Settings -> Mail/WA me WhatsApp Bridge start karo."

    chats = data.get("chats") or []
    note = ""
    if not chats and query:
        try:
            all_data = await _bridge_get("/chats", params={"limit": 50})
            all_chats = all_data.get("chats") or []
            fuzzy = [
                c for c in all_chats
                if _chat_matches_query(c, query) and (not unread_only or int(c.get("unreadCount") or 0) > 0)
            ]
            if fuzzy:
                chats = fuzzy[:limit]
            elif all_chats:
                chats = all_chats[:limit]
                note = f"No exact match for '{query}' (showing top {len(chats)} of {len(all_chats)} cached chats):\n"
        except Exception:
            pass

    if not chats:
        if unread_only:
            return "No unread WhatsApp chats right now."
        try:
            st = await _bridge_get("/status")
            cached = int(st.get("chatsCached") or 0)
            if st.get("connected"):
                if cached == 0:
                    return (
                        f"WhatsApp connected hai ({st.get('selfJid', '')}), par 0 chats cached hain. "
                        "Naya message aane par sync hoga, ya Settings -> Mail/WA me 'Re-Link QR' use karo."
                    )
                return f"WhatsApp connected ({cached} chats cached), par '{query}' se matching chat nahi mili."
            return f"WhatsApp bridge status={st.get('status', 'unknown')} (not linked yet). Scan QR at http://127.0.0.1:8765/qr?format=html"
        except Exception:
            return "No cached WhatsApp chats matched yet."

    lines = [f"{note}WhatsApp Chats ({len(chats)}):"]
    for i, c in enumerate(chats, 1):
        name = c.get("name") or c.get("jid")
        jid = c.get("jid", "")
        unread = int(c.get("unreadCount") or 0)
        badge = f" [UNREAD={unread}]" if unread > 0 else ""
        ts_label = _fmt_ts(c.get("lastTimestamp"))
        ts_part = f" ({ts_label})" if ts_label else ""
        preview = (c.get("lastMessagePreview") or "").replace("\n", " ")[:80]
        lines.append(f"{i}. {name} ({jid}){badge}{ts_part} — {preview}")
    return "\n".join(lines)


async def wa_read_chat(jid_or_name: str, limit: int = 15, unread_only: bool = False) -> str:
    """Read recent messages + attachment info from a WhatsApp contact/chat (read-only)."""
    target = (jid_or_name or "").strip()
    if not target:
        return "jid_or_name required."
    try:
        params: dict[str, Any] = {"jid": target, "limit": limit}
        if unread_only:
            params["unread_only"] = "1"
        data = await _bridge_get("/messages", params=params)
    except Exception as exc:
        return f"WhatsApp bridge unavailable ({exc})."

    msgs = data.get("messages") or []
    if not msgs and "@" not in target:
        # Try Devanagari/phonetic resolution against cached chat names
        try:
            all_data = await _bridge_get("/chats", params={"limit": 50})
            for c in all_data.get("chats") or []:
                if _chat_matches_query(c, target):
                    retry_params: dict[str, Any] = {"jid": c["jid"], "limit": limit}
                    if unread_only:
                        retry_params["unread_only"] = "1"
                    data = await _bridge_get("/messages", params=retry_params)
                    msgs = data.get("messages") or []
                    if msgs:
                        break
        except Exception:
            pass
    chat_name = data.get("chatName") or data.get("jid") or jid_or_name
    unread_total = int(data.get("unreadCount") or 0)
    if not msgs:
        return f"No {'unread ' if unread_only else ''}cached messages for '{jid_or_name}'."

    unread_start_idx = max(0, len(msgs) - unread_total) if (not unread_only and unread_total > 0) else 0
    # Present newest messages first so recent Today updates aren't buried below older unread items
    tagged = []
    from datetime import datetime
    today_str = datetime.now().strftime("%d %b")
    for idx, m in enumerate(msgs):
        who = "Me" if m.get("fromMe") else (m.get("senderName") or "Them")
        ts_str = _fmt_ts(m.get("timestamp"))
        is_today = bool(ts_str.startswith(today_str))
        day_tag = f"Today {ts_str[len(today_str):].strip()}" if is_today else ts_str
        ts_prefix = f"[{day_tag}] " if day_tag else ""
        unread_tag = "[UNREAD] " if (unread_only or (unread_total > 0 and idx >= unread_start_idx and not m.get("fromMe"))) else ""
        txt = (m.get("text") or "").strip()
        media = m.get("mediaType")
        fname = m.get("fileName")
        dl = m.get("downloadedPath")
        tag = ""
        if media:
            tag = f" [media={media}:{fname}"
            if dl:
                tag += f" saved={dl}"
            tag += f" id={m.get('id')}]"
        tagged.append(f"- {ts_prefix}{unread_tag}{who}: {txt}{tag}")

    tagged.reverse()
    lines = [
        f"Chat: {chat_name} ({data.get('jid', '')}) | unread={unread_total} | newest first ({len(msgs)} msgs):"
    ]
    lines.extend(tagged)
    return "\n".join(lines)


async def wa_download_media(jid_or_name: str, limit: int = 10) -> str:
    """Download recent PDFs/images from a WhatsApp chat to ~/Downloads/PramanaInbox/whatsapp/."""
    target = (jid_or_name or "").strip()
    if not target:
        return "jid_or_name required."
    if "@" not in target:
        try:
            all_data = await _bridge_get("/chats", params={"limit": 50})
            for c in all_data.get("chats") or []:
                if _chat_matches_query(c, target):
                    target = c["jid"]
                    break
        except Exception:
            pass
    try:
        data = await _bridge_post("/download", {"jid": target, "limit": limit})
    except Exception as exc:
        return f"WhatsApp bridge unavailable ({exc})."

    if not data.get("ok"):
        return f"Download error: {data.get('error', 'unknown')}"

    dl = data.get("downloaded") or []
    errs = data.get("errors") or []
    if not dl and not errs:
        return f"No recent media files found in chat '{jid_or_name}'."

    lines = [f"Downloaded {len(dl)} file(s) from {data.get('jid')}:"]
    for item in dl:
        lines.append(f"- {item.get('file')} ({item.get('mediaType', 'file')})")
    for err in errs:
        lines.append(f"- skipped {err.get('id')}: {err.get('error')}")
    return "\n".join(lines)


def _resolve_wa_send_file(raw_path: str) -> Path | None:
    raw = (raw_path or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    if p.exists() and p.is_file():
        return p.resolve()
    search_roots = [
        Path.home() / "Downloads" / "PramanaInbox" / "whatsapp",
        Path.home() / "Downloads",
    ]
    for root in search_roots:
        cand = (root / raw)
        if cand.exists() and cand.is_file():
            return cand.resolve()
    fname = Path(raw).name
    for root in search_roots:
        if not root.exists():
            continue
        for hit in root.rglob(fname):
            if hit.is_file():
                return hit.resolve()
    return None


async def wa_safe_send(to: str, message: str = "", file_path: str = "") -> str:
    """Send ONE 1-to-1 WhatsApp message (and optional single PDF/image file) checked by AntiSpamPolicy."""
    pol = AntiSpamPolicy.from_env()
    resolved_file_str = ""
    if (file_path or "").strip():
        if re.search(r"[,;\n]", file_path):
            return "BLOCKED by Anti-Spam Protocol: BULK_BLOCKED — only one file_path allowed per send."
        resolved_file = _resolve_wa_send_file(file_path)
        if resolved_file is None:
            return f"Error: file not found for WhatsApp send: {file_path}"
        resolved_file_str = str(resolved_file)

    self_jid = None
    try:
        st = await _bridge_get("/status")
        self_jid = st.get("selfJid")
    except Exception as exc:
        return f"WhatsApp bridge unavailable ({exc}). Anti-spam safe send aborted."

    target = str(to or "").strip()
    # Resolve contact name -> JID cleanly from cached chats when target has no digits/@ (and not comma-list)
    if target.lower() != "self" and "@" not in target and not re.search(r"[,;\n]", target) and sum(c.isdigit() for c in target) < 7:
        try:
            all_chats = (await _bridge_get("/chats", params={"limit": 50})).get("chats") or []
            matches = [
                c for c in all_chats
                if not str(c.get("jid", "")).endswith("@g.us") and _chat_matches_query(c, target)
            ]
            if len(matches) == 1:
                target = matches[0]["jid"]
            elif len(matches) > 1:
                opts = ", ".join(f"{m.get('name')} ({m.get('jid')})" for m in matches[:4])
                return f"Multiple contacts matched '{to}': {opts}. Exact phone number ya JID batao."
        except Exception:
            pass

    allowed, target_jid, reason_or_sig = check_outbound_policy(
        target, message, self_jid=self_jid, policy=pol, file_path=resolved_file_str
    )
    if not allowed:
        st_local = load_rate_state()
        st_local["blockedCount"] = int(st_local.get("blockedCount", 0)) + 1
        save_rate_state(st_local)
        return f"BLOCKED by Anti-Spam Protocol: {reason_or_sig}"

    payload: dict[str, Any] = {"to": target_jid, "message": message}
    if resolved_file_str:
        payload["file_path"] = resolved_file_str
    res = await _bridge_post("/send", payload)
    if not res.get("ok"):
        return f"Bridge rejected send: {res.get('error', 'unknown')}"
    record_outbound_send(reason_or_sig, dedup_window_sec=pol.dedup_window_sec)
    sent_note = f" + file '{res.get('file')}'" if res.get("file") else ""
    return f"WhatsApp message{sent_note} sent safely to {res.get('to', target_jid)}."


registry.register(
    Skill(
        name="wa_policy_status",
        description="Check WhatsApp bridge connection status, QR link availability, and Anti-Spam / No-Bulk limits.",
        params=[],
        handler=wa_policy_status,
        tags=["whatsapp", "safety"],
        timeout=15.0,
    )
)

registry.register(
    Skill(
        name="wa_list_chats",
        description="List recent WhatsApp chats with unread counts & timestamps (100% read-only). Set unread_only=true for unread chats.",
        params=[
            SkillParam("query", "string", "Optional contact name or phone/message search filter", required=False, default=""),
            SkillParam("limit", "integer", "Max chats to list (default 12)", required=False, default=12),
            SkillParam("unread_only", "boolean", "If true, list only chats with unread messages", required=False, default=False),
        ],
        handler=wa_list_chats,
        tags=["whatsapp", "read"],
        timeout=15.0,
    )
)

registry.register(
    Skill(
        name="wa_read_chat",
        description="Read recent or unread messages (with dates, sender names & attachment info) from a WhatsApp chat (read-only).",
        params=[
            SkillParam("jid_or_name", "string", "Contact name, phone number, or WhatsApp JID", required=True),
            SkillParam("limit", "integer", "Max recent messages to read (default 15)", required=False, default=15),
            SkillParam("unread_only", "boolean", "If true, return only unread incoming messages", required=False, default=False),
        ],
        handler=wa_read_chat,
        tags=["whatsapp", "read"],
        timeout=15.0,
    )
)

registry.register(
    Skill(
        name="wa_download_media",
        description="Download recent PDFs/photos from a WhatsApp chat into ~/Downloads/PramanaInbox/whatsapp/ and return paths.",
        params=[
            SkillParam("jid_or_name", "string", "Contact name, phone number, or WhatsApp JID", required=True),
            SkillParam("limit", "integer", "Scan last N messages for media (default 10)", required=False, default=10),
        ],
        handler=wa_download_media,
        tags=["whatsapp", "media"],
        timeout=25.0,
    )
)

registry.register(
    Skill(
        name="wa_safe_send",
        description="Send ONE 1-to-1 WhatsApp message AND/OR attach ONE PDF/image file via file_path (never just type a filename as text when asked to send a file). Bulk/groups/spam blocked.",
        params=[
            SkillParam("to", "string", "Single phone number (10-digit or +91...), contact name, 'self', or JID. No bulk lists or groups.", required=True),
            SkillParam("message", "string", "Text message or optional file caption", required=False, default=""),
            SkillParam("file_path", "string", "Local path (or filename in ~/Downloads/PramanaInbox/whatsapp/) of ONE PDF/photo/file to attach & send.", required=False, default=""),
        ],
        handler=wa_safe_send,
        tags=["whatsapp", "send"],
        timeout=20.0,
    )
)
