"""Tests for local WhatsApp bridge Anti-Spam / No-Bulk protocol and read-only skills."""

from __future__ import annotations

import pytest

from Skills import wa_bridge_skill as wa


def _policy(**overrides) -> wa.AntiSpamPolicy:
    base = dict(
        min_cooldown_sec=3.0,
        max_per_minute=3,
        max_per_hour=15,
        max_per_day=30,
        dedup_window_sec=600,
        max_message_chars=1800,
        allow_external_send=False,
        allowed_send_jids={"919999900001@s.whatsapp.net"},
    )
    base.update(overrides)
    return wa.AntiSpamPolicy(**base)


def test_blocks_bulk_and_multi_recipient_targets(tmp_path):
    rate_file = tmp_path / "rate.json"
    pol = _policy(allow_external_send=True)

    for bad_target in [
        ["919999900001", "919999900002"],
        "919999900001, 919999900002",
        "919999900001;919999900002",
        "919999900001\n919999900002",
    ]:
        ok, _, reason = wa.check_outbound_policy(
            bad_target, "Hello", policy=pol, rate_path=rate_file, now_ms=10_000.0
        )
        assert not ok
        assert "BULK_BLOCKED" in reason


def test_blocks_broadcasts_newsletters_and_groups(tmp_path):
    rate_file = tmp_path / "rate.json"
    pol = _policy(allow_external_send=True)

    for target, code in [
        ("status@broadcast", "BROADCAST_BLOCKED"),
        ("12345@broadcast", "BROADCAST_BLOCKED"),
        ("12345@newsletter", "BROADCAST_BLOCKED"),
        ("12036300012345@g.us", "GROUP_BLOCKED"),
    ]:
        ok, _, reason = wa.check_outbound_policy(
            target, "Update", policy=pol, rate_path=rate_file, now_ms=10_000.0
        )
        assert not ok
        assert code in reason


def test_read_only_allowlist_mode_allows_self_and_allowlisted_only(tmp_path):
    rate_file = tmp_path / "rate.json"
    pol = _policy(allow_external_send=False)

    # Arbitrary customer blocked
    ok, _, reason = wa.check_outbound_policy(
        "918888877777", "Hello customer", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=10_000.0,
    )
    assert not ok
    assert "ALLOWLIST_BLOCKED" in reason

    # Self allowed
    ok_self, jid_self, _ = wa.check_outbound_policy(
        "self", "Draft ready", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=10_000.0,
    )
    assert ok_self
    assert jid_self == "919999911111@s.whatsapp.net"

    # Explicitly allowlisted JID allowed
    ok_papa, jid_papa, _ = wa.check_outbound_policy(
        "919999900001", "Draft saved in Gmail", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=10_000.0,
    )
    assert ok_papa
    assert jid_papa == "919999900001@s.whatsapp.net"


def test_allows_single_1to1_external_send_with_10digit_country_code(tmp_path, monkeypatch):
    monkeypatch.setenv("DEFAULT_COUNTRY_CODE", "91")
    rate_file = tmp_path / "rate.json"
    pol = _policy(allow_external_send=True)

    ok, jid, _ = wa.check_outbound_policy(
        "9876501234", "Hi", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=10_000.0,
    )
    assert ok
    assert jid == "919876501234@s.whatsapp.net"


def test_enforces_cooldown_rate_limits_and_dedup(tmp_path):
    rate_file = tmp_path / "rate.json"
    pol = _policy(min_cooldown_sec=3.0, max_per_minute=2, max_per_hour=4, max_per_day=5, dedup_window_sec=600)
    t0 = 1_700_000_000_000.0

    # Send 1 succeeds
    ok, jid, sig = wa.check_outbound_policy(
        "self", "Status 1", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=t0,
    )
    assert ok and jid
    wa.record_outbound_send(sig, rate_path=rate_file, now_ms=t0)

    # Cooldown blocks send 1s later
    ok2, _, reason2 = wa.check_outbound_policy(
        "self", "Status 2", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=t0 + 1_000.0,
    )
    assert not ok2
    assert "COOLDOWN_ACTIVE" in reason2

    # Duplicate exact text blocked even after cooldown (5s later)
    ok_dup, _, reason_dup = wa.check_outbound_policy(
        "self", "status   1", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=t0 + 5_000.0,
    )
    assert not ok_dup
    assert "DUPLICATE_BLOCKED" in reason_dup

    # Send 2 distinct message succeeds after cooldown
    ok3, _, sig3 = wa.check_outbound_policy(
        "self", "Status 2", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=t0 + 5_000.0,
    )
    assert ok3
    wa.record_outbound_send(sig3, rate_path=rate_file, now_ms=t0 + 5_000.0)

    # 3rd send inside same minute hits per-minute cap (max_per_minute=2)
    ok4, _, reason4 = wa.check_outbound_policy(
        "self", "Status 3", self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=t0 + 10_000.0,
    )
    assert not ok4
    assert "RATE_LIMIT_MINUTE" in reason4

    # Message length guard
    ok_long, _, reason_long = wa.check_outbound_policy(
        "self", "x" * 1900, self_jid="919999911111@s.whatsapp.net",
        policy=pol, rate_path=rate_file, now_ms=t0 + 70_000.0,
    )
    assert not ok_long
    assert "MESSAGE_TOO_LONG" in reason_long


@pytest.mark.asyncio
async def test_readonly_skills_list_read_and_download(monkeypatch):
    async def fake_get(path, params=None):
        if path == "/chats":
            assert params is not None
            return {
                "ok": True,
                "chats": [
                    {
                        "jid": "919876543210@s.whatsapp.net",
                        "name": "Ramesh Policy",
                        "unreadCount": 2,
                        "lastTimestamp": 1797760000,
                        "lastMessagePreview": "Sir RC aur policy bhej di",
                    }
                ],
            }
        if path == "/messages":
            return {
                "ok": True,
                "jid": "919876543210@s.whatsapp.net",
                "chatName": "Ramesh Policy",
                "unreadCount": 1,
                "messages": [
                    {
                        "id": "MSG1",
                        "fromMe": False,
                        "senderName": "Ramesh",
                        "timestamp": 1797760000,
                        "text": "MH12AB1234 0-Dep link 9876543210",
                        "mediaType": "document",
                        "fileName": "rc.pdf",
                    }
                ],
            }
        return {"ok": True}

    async def fake_post(path, payload):
        assert path == "/download"
        return {
            "ok": True,
            "jid": "919876543210@s.whatsapp.net",
            "downloaded": [{"id": "MSG1", "file": "/tmp/rc.pdf", "mediaType": "document"}],
            "errors": [],
        }

    monkeypatch.setattr(wa, "_bridge_get", fake_get)
    monkeypatch.setattr(wa, "_bridge_post", fake_post)

    chats_out = await wa.wa_list_chats(query="Ramesh", unread_only=True)
    assert "Ramesh Policy" in chats_out
    assert "[UNREAD=2]" in chats_out

    read_out = await wa.wa_read_chat("Ramesh Policy", unread_only=True)
    assert "MH12AB1234" in read_out
    assert "[UNREAD]" in read_out
    assert "rc.pdf" in read_out

    dl_out = await wa.wa_download_media("Ramesh Policy")
    assert "/tmp/rc.pdf" in dl_out


@pytest.mark.asyncio
async def test_hindi_transliteration_matches_roman_query_without_rescan_msg(monkeypatch):
    async def fake_get(path, params=None):
        if path == "/chats":
            if (params or {}).get("query"):
                return {"ok": True, "chats": []}
            return {
                "ok": True,
                "chats": [
                    {
                        "jid": "120363168735807004@g.us",
                        "name": "ठाकुर श्री कुंज बिहारी जी 🙏🏻",
                        "unreadCount": 1,
                        "lastTimestamp": 1797744975,
                        "lastMessagePreview": "[image]",
                    }
                ],
            }
        if path == "/messages":
            if (params or {}).get("jid") == "120363168735807004@g.us":
                return {
                    "ok": True,
                    "jid": "120363168735807004@g.us",
                    "chatName": "ठाकुर श्री कुंज बिहारी जी 🙏🏻",
                    "unreadCount": 1,
                    "messages": [
                        {"id": "M1", "fromMe": False, "senderName": "Mandir", "timestamp": 1797744975, "text": "Jai Shri Krishna", "mediaType": "image", "fileName": "darshan.jpg"}
                    ],
                }
            return {"ok": True, "jid": (params or {}).get("jid"), "messages": []}
        return {"ok": True, "connected": True, "chatsCached": 224}

    monkeypatch.setattr(wa, "_bridge_get", fake_get)
    chats_out = await wa.wa_list_chats(query="thakur ji")
    assert "ठाकुर श्री कुंज बिहारी जी" in chats_out
    assert "Re-Link QR" not in chats_out

    read_out = await wa.wa_read_chat("thakur ji")
    assert "Jai Shri Krishna" in read_out


@pytest.mark.asyncio
async def test_wa_safe_send_supports_single_file_attachment_and_blocks_bulk_files(tmp_path, monkeypatch):
    pdf = tmp_path / "policy.pdf"
    pdf.write_bytes(b"%PDF-1.4 sample")

    monkeypatch.setenv("WA_ALLOW_EXTERNAL_SEND", "1")
    monkeypatch.setenv("DEFAULT_COUNTRY_CODE", "91")
    monkeypatch.setattr(wa, "WA_RATE_PATH", tmp_path / "rate.json")

    sent_payloads = []

    async def fake_get(path, params=None):
        return {"ok": True, "selfJid": "919999911111@s.whatsapp.net"}

    async def fake_post(path, payload):
        sent_payloads.append((path, payload))
        return {"ok": True, "sent": True, "to": payload["to"], "file": "policy.pdf"}

    monkeypatch.setattr(wa, "_bridge_get", fake_get)
    monkeypatch.setattr(wa, "_bridge_post", fake_post)

    # Multi-file comma list rejected
    bulk_res = await wa.wa_safe_send("9876501234", file_path=f"{pdf},{pdf}")
    assert "BULK_BLOCKED" in bulk_res

    # Missing file rejected
    miss_res = await wa.wa_safe_send("9876501234", file_path=str(tmp_path / "missing.pdf"))
    assert "not found" in miss_res

    # Single PDF attachment succeeds even with empty message
    ok_res = await wa.wa_safe_send("9876501234", "", file_path=str(pdf))
    assert "policy.pdf" in ok_res
    assert sent_payloads[0][1]["to"] == "919876501234@s.whatsapp.net"
    assert sent_payloads[0][1]["file_path"] == str(pdf.resolve())
