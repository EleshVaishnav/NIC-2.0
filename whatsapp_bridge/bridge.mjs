import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { createRequire } from "node:module";
import pino from "pino";
import QRCode from "qrcode";
import makeWASocket, {
  BufferJSON,
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
  fetchLatestWaWebVersion,
  normalizeMessageContent,
  useMultiFileAuthState,
} from "@whiskeysockets/baileys";
import { Boom } from "@hapi/boom";

const PORT = Number.parseInt(process.env.WA_BRIDGE_PORT || "8765", 10);
const HOST = "127.0.0.1";

const HOME = os.homedir();
const PARMANA_DIR = path.join(HOME, ".parmana");
const AUTH_DIR = process.env.WA_AUTH_DIR || path.join(PARMANA_DIR, "wa_auth");
const STORE_PATH = process.env.WA_STORE_PATH || path.join(PARMANA_DIR, "wa_store.json");
const RATE_PATH = process.env.WA_RATE_PATH || path.join(PARMANA_DIR, "wa_rate_state.json");
const MEDIA_CACHE_PATH = path.join(PARMANA_DIR, "wa_media_cache.json");
const MEDIA_DIR =
  process.env.WA_MEDIA_DIR || path.join(HOME, "Downloads", "PramanaInbox", "whatsapp");
const QR_PNG_PATH = path.join(PARMANA_DIR, "wa_qr.png");

fs.mkdirSync(AUTH_DIR, { recursive: true });
fs.mkdirSync(MEDIA_DIR, { recursive: true });
fs.mkdirSync(PARMANA_DIR, { recursive: true });

// ── Anti-Spam & No-Bulk Outbound Protocol ────────────────────────────────────
const POLICY = {
  minCooldownMs: Number.parseInt(process.env.WA_MIN_COOLDOWN_MS || "3000", 10),
  maxPerMinute: Number.parseInt(process.env.WA_MAX_PER_MIN || "3", 10),
  maxPerHour: Number.parseInt(process.env.WA_MAX_PER_HOUR || "15", 10),
  maxPerDay: Number.parseInt(process.env.WA_MAX_PER_DAY || "30", 10),
  dedupWindowSec: Number.parseInt(process.env.WA_DEDUP_SEC || "600", 10),
  maxMessageChars: Number.parseInt(process.env.WA_MAX_CHARS || "1800", 10),
  allowExternalSend: process.env.WA_ALLOW_EXTERNAL_SEND !== "0",
};

function loadAllowlistedJids() {
  const raw = (process.env.WA_ALLOWED_SEND_JIDS || "").trim();
  const out = new Set();
  for (const part of raw.split(",")) {
    const cleaned = part.trim();
    if (!cleaned) continue;
    out.add(normalizeJid(cleaned));
  }
  return out;
}

function normalizeJid(target) {
  const t = String(target || "").trim();
  if (!t) return "";
  if (t.includes("@")) return t;
  let digits = t.replace(/[^\d]/g, "");
  if (!digits) return t;
  if (digits.length === 10) {
    const cc = (process.env.DEFAULT_COUNTRY_CODE || "91").replace(/[^\d]/g, "") || "91";
    digits = `${cc}${digits}`;
  }
  return `${digits}@s.whatsapp.net`;
}

function loadRateState() {
  try {
    if (fs.existsSync(STORE_PATH)) {
      // ensure dir exists
    }
    if (fs.existsSync(RATE_PATH)) {
      const parsed = JSON.parse(fs.readFileSync(RATE_PATH, "utf8"));
      return {
        timestamps: Array.isArray(parsed.timestamps) ? parsed.timestamps : [],
        recentHashes: Array.isArray(parsed.recentHashes) ? parsed.recentHashes : [],
        lastSentAt: Number(parsed.lastSentAt || 0),
        blockedCount: Number(parsed.blockedCount || 0),
      };
    }
  } catch {
    // ignore corrupt file
  }
  return { timestamps: [], recentHashes: [], lastSentAt: 0, blockedCount: 0 };
}

function saveRateState(state) {
  try {
    fs.writeFileSync(RATE_PATH, JSON.stringify(state, null, 2), "utf8");
  } catch {
    // ignore
  }
}

function checkAntiSpamSend(toRaw, messageRaw, selfJid, filePathRaw = "") {
  if (Array.isArray(toRaw)) {
    return { ok: false, reason: "BULK_BLOCKED: Array of recipients rejected; single target only." };
  }
  const toStr = String(toRaw || "").trim();
  if (!toStr) {
    return { ok: false, reason: "EMPTY_TARGET: Recipient JID or phone number required." };
  }
  if (/[,;\n]/.test(toStr)) {
    return {
      ok: false,
      reason: "BULK_BLOCKED: Multiple comma/newline targets rejected by anti-spam protocol.",
    };
  }
  const hasFile = Boolean(String(filePathRaw || "").trim());
  const text = String(messageRaw || "").trim();
  if (!text && !hasFile) {
    return { ok: false, reason: "EMPTY_MESSAGE: Cannot send blank message without file_path." };
  }
  if (text.length > POLICY.maxMessageChars) {
    return {
      ok: false,
      reason: `MESSAGE_TOO_LONG: Exceeds ${POLICY.maxMessageChars} chars limit.`,
    };
  }

  let targetJid = toStr;
  if (toStr.toLowerCase() === "self" && selfJid) {
    targetJid = selfJid;
  } else {
    targetJid = normalizeJid(toStr);
  }

  if (
    targetJid.includes("@broadcast") ||
    targetJid === "status@broadcast" ||
    targetJid.includes("@newsletter")
  ) {
    return {
      ok: false,
      reason: "BROADCAST_BLOCKED: Broadcast/status/newsletter sends are permanently disabled.",
    };
  }
  if (targetJid.endsWith("@g.us")) {
    return {
      ok: false,
      reason: "GROUP_BLOCKED: Sending to WhatsApp groups is blocked to prevent spam/bans.",
    };
  }

  const allowlist = loadAllowlistedJids();
  const selfUser = selfJid ? selfJid.split("@")[0].split(":")[0] : "";
  const targetUser = targetJid.split("@")[0].split(":")[0];
  const isSelf = Boolean(selfUser && targetUser === selfUser);
  const isAllowlisted = allowlist.has(targetJid) || Array.from(allowlist).some((j) => j.split("@")[0] === targetUser);

  if (!POLICY.allowExternalSend && !isSelf && !isAllowlisted) {
    return {
      ok: false,
      reason:
        "ALLOWLIST_BLOCKED: Read-only anti-spam mode is active. Outbound WhatsApp is restricted to self ('Note to Self') or WA_ALLOWED_SEND_JIDS.",
    };
  }

  const now = Date.now();
  const state = loadRateState();
  state.timestamps = state.timestamps.filter((ts) => now - ts < 86_400_000);
  state.recentHashes = state.recentHashes.filter(
    (entry) => now - entry.ts < POLICY.dedupWindowSec * 1000
  );

  if (state.lastSentAt && now - state.lastSentAt < POLICY.minCooldownMs) {
    const waitMs = POLICY.minCooldownMs - (now - state.lastSentAt);
    return {
      ok: false,
      reason: `COOLDOWN_ACTIVE: Wait ${Math.ceil(waitMs / 1000)}s before sending another message.`,
    };
  }

  const perMin = state.timestamps.filter((ts) => now - ts < 60_000).length;
  if (perMin >= POLICY.maxPerMinute) {
    return {
      ok: false,
      reason: `RATE_LIMIT_MINUTE: Max ${POLICY.maxPerMinute} messages/minute reached.`,
    };
  }

  const perHour = state.timestamps.filter((ts) => now - ts < 3_600_000).length;
  if (perHour >= POLICY.maxPerHour) {
    return {
      ok: false,
      reason: `RATE_LIMIT_HOUR: Max ${POLICY.maxPerHour} messages/hour reached.`,
    };
  }

  if (state.timestamps.length >= POLICY.maxPerDay) {
    return {
      ok: false,
      reason: `RATE_LIMIT_DAY: Max ${POLICY.maxPerDay} messages/day reached.`,
    };
  }

  const normText = text.toLowerCase().replace(/\s+/g, " ");
  const fileTag = hasFile ? path.basename(String(filePathRaw).trim()) : "";
  const sig = `${targetUser}::${normText}::${fileTag}`;
  if (state.recentHashes.some((e) => e.sig === sig)) {
    return {
      ok: false,
      reason: `DUPLICATE_BLOCKED: Identical message to ${targetUser} within ${POLICY.dedupWindowSec}s.`,
    };
  }

  return { ok: true, targetJid, sig, text };
}

function recordSuccessfulSend(sig) {
  const now = Date.now();
  const state = loadRateState();
  state.timestamps = state.timestamps.filter((ts) => now - ts < 86_400_000);
  state.recentHashes = state.recentHashes.filter(
    (entry) => now - entry.ts < POLICY.dedupWindowSec * 1000
  );
  state.timestamps.push(now);
  state.recentHashes.push({ sig, ts: now });
  state.lastSentAt = now;
  saveRateState(state);
}

// ── Local Message & Chat Store ───────────────────────────────────────────────
let store = { chats: {}, messages: {} };
try {
  if (fs.existsSync(STORE_PATH)) {
    const parsed = JSON.parse(fs.readFileSync(STORE_PATH, "utf8"));
    if (parsed && typeof parsed === "object") {
      store = {
        chats: parsed.chats || {},
        messages: parsed.messages || {},
      };
    }
  }
} catch {
  store = { chats: {}, messages: {} };
}

const rawMessageObjects = new Map(); // msgId -> full Baileys WAMessage for media download
try {
  if (fs.existsSync(MEDIA_CACHE_PATH)) {
    const entries = JSON.parse(fs.readFileSync(MEDIA_CACHE_PATH, "utf8"), BufferJSON.reviver);
    if (Array.isArray(entries)) {
      for (const item of entries) {
        if (item?.id && item?.msg) rawMessageObjects.set(item.id, item.msg);
      }
    }
  }
} catch {
  // ignore
}
let saveTimer = null;
function flushStoreSync() {
  try {
    fs.writeFileSync(STORE_PATH, JSON.stringify(store, null, 2), "utf8");
    const mediaArr = Array.from(rawMessageObjects.entries())
      .slice(-600)
      .map(([id, msg]) => ({ id, msg }));
    fs.writeFileSync(MEDIA_CACHE_PATH, JSON.stringify(mediaArr, BufferJSON.replacer), "utf8");
  } catch {
    // ignore
  }
}
function scheduleSaveStore() {
  if (saveTimer) return;
  saveTimer = setTimeout(() => {
    saveTimer = null;
    flushStoreSync();
  }, 400);
}

function extractMessageContent(msg) {
  const m = normalizeMessageContent(msg.message) || msg.message || {};
  if (m.protocolMessage || m.senderKeyDistributionMessage) {
    // ignore background key/protocol sync packets unless it contains an editedMessage
    if (m.protocolMessage?.editedMessage) {
      return extractMessageContent({ key: msg.key, message: m.protocolMessage.editedMessage });
    }
    return { text: "", mediaType: null, fileName: null, mimeType: null };
  }
  const text =
    m.conversation ||
    m.extendedTextMessage?.text ||
    m.imageMessage?.caption ||
    m.videoMessage?.caption ||
    m.documentMessage?.caption ||
    m.documentWithCaptionMessage?.message?.documentMessage?.caption ||
    m.editedMessage?.message?.extendedTextMessage?.text ||
    m.editedMessage?.message?.conversation ||
    m.buttonsResponseMessage?.selectedDisplayText ||
    m.templateButtonReplyMessage?.selectedDisplayText ||
    (m.pollCreationMessage ? `[Poll: ${m.pollCreationMessage.name || "Poll"}]` : "") ||
    (m.reactionMessage?.text ? `[Reaction: ${m.reactionMessage.text}]` : "") ||
    (m.stickerMessage ? "[Sticker]" : "") ||
    (m.locationMessage ? `[Location: ${m.locationMessage.name || ""}]` : "") ||
    "";

  let mediaType = null;
  let fileName = null;
  let mimeType = null;

  if (m.documentMessage) {
    mediaType = "document";
    fileName = m.documentMessage.fileName || "document.pdf";
    mimeType = m.documentMessage.mimetype || "application/pdf";
  } else if (m.documentWithCaptionMessage?.message?.documentMessage) {
    const doc = m.documentWithCaptionMessage.message.documentMessage;
    mediaType = "document";
    fileName = doc.fileName || "document.pdf";
    mimeType = doc.mimetype || "application/pdf";
  } else if (m.imageMessage) {
    mediaType = "image";
    mimeType = m.imageMessage.mimetype || "image/jpeg";
    fileName = `image_${msg.key.id}.jpg`;
  } else if (m.videoMessage || m.ptvMessage) {
    const v = m.videoMessage || m.ptvMessage;
    mediaType = "video";
    mimeType = v.mimetype || "video/mp4";
    fileName = `video_${msg.key.id}.mp4`;
  } else if (m.audioMessage) {
    mediaType = "audio";
    mimeType = m.audioMessage.mimetype || "audio/ogg";
    fileName = `audio_${msg.key.id}.ogg`;
  }

  return { text: String(text || "").trim(), mediaType, fileName, mimeType };
}

function toUnixSec(val) {
  if (!val) return 0;
  if (typeof val === "number") return Number.isFinite(val) ? val : 0;
  if (typeof val === "string") {
    const n = Number(val);
    return Number.isFinite(n) ? n : 0;
  }
  if (typeof val === "object") {
    if (typeof val.toNumber === "function") return val.toNumber();
    if (typeof val.low === "number") return val.low;
  }
  return 0;
}

function recordChatMeta(c) {
  const id = c?.id;
  if (!id || id === "status@broadcast" || id.endsWith("@newsletter")) return;
  const existing = store.chats[id] || { jid: id, name: "", unreadCount: 0, lastTimestamp: 0 };
  const ts = toUnixSec(c.conversationTimestamp) || existing.lastTimestamp || 0;
  const name = c.name || c.notify || c.verifiedName || store.contacts?.[id] || existing.name || id.split("@")[0];
  store.chats[id] = {
    ...existing,
    jid: id,
    name,
    unreadCount: c.unreadCount ?? existing.unreadCount ?? 0,
    lastTimestamp: ts,
  };
}

function resolveSenderName(msg, jid) {
  if (msg.key?.fromMe) return "Me";
  const participant = msg.key?.participant || msg.participant || "";
  const lookupJid = jid.endsWith("@g.us") && participant ? participant : jid;
  return (
    msg.pushName ||
    store.contacts?.[lookupJid] ||
    store.contacts?.[msg.key?.participantAlt] ||
    (lookupJid ? lookupJid.split("@")[0].split(":")[0] : jid.split("@")[0])
  );
}

function recordBaileysMessages(messages, { isLiveNotify = false } = {}) {
  for (const msg of messages || []) {
    const jid = msg.key?.remoteJid;
    if (!jid || jid === "status@broadcast" || jid.endsWith("@newsletter")) continue;

    const msgId = msg.key?.id;
    if (!msgId) continue;

    const tsSec = toUnixSec(msg.messageTimestamp) || Math.floor(Date.now() / 1000);
    const { text, mediaType, fileName, mimeType } = extractMessageContent(msg);
    if (!text && !mediaType) continue;

    if (mediaType) {
      rawMessageObjects.set(msgId, msg);
      if (rawMessageObjects.size > 600) {
        const oldestKey = rawMessageObjects.keys().next().value;
        rawMessageObjects.delete(oldestKey);
      }
    }

    const existingChat = store.chats[jid] || { jid, name: "", unreadCount: 0, lastTimestamp: 0 };
    if (msg.pushName && !msg.key?.fromMe && !jid.endsWith("@g.us")) {
      existingChat.name = msg.pushName;
    } else if (!existingChat.name && store.contacts?.[jid]) {
      existingChat.name = store.contacts[jid];
    }
    if (msg.pushName && !msg.key?.fromMe && jid.endsWith("@g.us") && msg.key?.participant) {
      store.contacts = store.contacts || {};
      store.contacts[msg.key.participant] = msg.pushName;
    }
    if (tsSec >= (existingChat.lastTimestamp || 0)) {
      existingChat.lastTimestamp = tsSec;
      existingChat.lastMessagePreview = (text || `[${mediaType}]`).slice(0, 140);
    }

    const arr = store.messages[jid] || [];
    const isNew = !arr.some((x) => x.id === msgId);
    if (isNew) {
      if (isLiveNotify && !msg.key?.fromMe) {
        existingChat.unreadCount = Number(existingChat.unreadCount || 0) + 1;
      }
      arr.push({
        id: msgId,
        jid,
        fromMe: Boolean(msg.key?.fromMe),
        senderName: resolveSenderName(msg, jid),
        timestamp: tsSec,
        text,
        mediaType,
        fileName,
        mimeType,
        downloadedPath: null,
      });
      arr.sort((a, b) => a.timestamp - b.timestamp);
      if (arr.length > 200) arr.splice(0, arr.length - 200);
      store.messages[jid] = arr;
    }
    store.chats[jid] = existingChat;
  }
  scheduleSaveStore();
}

// ── WhatsApp Socket Connection ───────────────────────────────────────────────
const logger = pino({ level: process.env.WA_LOG_LEVEL || "silent" });
let sock = null;
let connectionStatus = "starting"; // starting | qr | connecting | connected | logged_out | error
let currentQrText = null;
let currentQrDataUrl = null;
let selfJid = null;
let lastError = null;
let reconnectTimer = null;
let connGen = 0;

async function safeLatestVersion() {
  try {
    const res = await Promise.race([
      fetchLatestWaWebVersion({}),
      new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), 3500)),
    ]);
    if (res?.version && Array.isArray(res.version)) return res.version;
  } catch {
    // fallback below
  }
  try {
    const res2 = await Promise.race([
      fetchLatestBaileysVersion(),
      new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), 2500)),
    ]);
    if (res2?.version) return res2.version;
  } catch {
    // fallback below
  }
  return [2, 3000, 1060075468];
}

async function connectWhatsApp() {
  const myGen = ++connGen;
  clearTimeout(reconnectTimer);
  try {
    connectionStatus = "connecting";
    lastError = null;
    const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
    const version = await safeLatestVersion();
    if (myGen !== connGen) return;

    sock = makeWASocket({
      version,
      auth: state,
      logger,
      printQRInTerminal: false,
      browser: ["Parmana", "Desktop", "1.0.0"],
      syncFullHistory: false,
      shouldSyncHistoryMessage: () => true,
      markOnlineOnConnect: false, // stay passive & invisible to avoid unwanted presence signals
    });

    sock.ev.on("creds.update", () => {
      if (myGen === connGen) saveCreds();
    });

    sock.ev.on("connection.update", async (update) => {
      if (myGen !== connGen) return;
      const { connection, lastDisconnect, qr } = update;
      if (qr) {
        connectionStatus = "qr";
        currentQrText = qr;
        try {
          currentQrDataUrl = await QRCode.toDataURL(qr, { width: 320, margin: 2 });
          await QRCode.toFile(QR_PNG_PATH, qr, { width: 420, margin: 2 });
        } catch {
          currentQrDataUrl = null;
        }
      }
      if (connection === "open") {
        connectionStatus = "connected";
        currentQrText = null;
        currentQrDataUrl = null;
        selfJid = sock.user?.id || null;
        try {
          if (fs.existsSync(QR_PNG_PATH)) fs.unlinkSync(QR_PNG_PATH);
        } catch {
          // ignore
        }
      } else if (connection === "close") {
        const statusCode =
          lastDisconnect?.error instanceof Boom
            ? lastDisconnect.error.output?.statusCode
            : lastDisconnect?.error?.output?.statusCode;
        const shouldReconnect = statusCode !== DisconnectReason.loggedOut;
        if (!shouldReconnect) {
          connectionStatus = "logged_out";
          lastError = "WhatsApp session logged out from phone. Clear auth & scan QR again.";
        } else {
          connectionStatus = "reconnecting";
          lastError = lastDisconnect?.error?.message || "Connection closed, reconnecting";
          clearTimeout(reconnectTimer);
          reconnectTimer = setTimeout(() => {
            if (myGen === connGen) connectWhatsApp();
          }, 2500);
        }
      }
    });

    sock.ev.on("contacts.upsert", (contacts) => {
      store.contacts = store.contacts || {};
      for (const ct of contacts || []) {
        if (!ct?.id) continue;
        const cname = ct.name || ct.notify || ct.verifiedName;
        if (cname) {
          store.contacts[ct.id] = cname;
          if (store.chats[ct.id] && (!store.chats[ct.id].name || store.chats[ct.id].name === ct.id.split("@")[0])) {
            store.chats[ct.id].name = cname;
          }
        }
      }
      scheduleSaveStore();
    });

    sock.ev.on("contacts.update", (updates) => {
      store.contacts = store.contacts || {};
      for (const ct of updates || []) {
        if (!ct?.id) continue;
        const cname = ct.name || ct.notify || ct.verifiedName;
        if (cname) {
          store.contacts[ct.id] = cname;
          if (store.chats[ct.id]) store.chats[ct.id].name = cname;
        }
      }
      scheduleSaveStore();
    });

    sock.ev.on("chats.upsert", (chats) => {
      for (const c of chats || []) recordChatMeta(c);
      scheduleSaveStore();
    });

    sock.ev.on("chats.update", (chats) => {
      for (const c of chats || []) recordChatMeta(c);
      scheduleSaveStore();
    });

    sock.ev.on("messaging-history.set", ({ chats, contacts, messages }) => {
      store.contacts = store.contacts || {};
      for (const ct of contacts || []) {
        if (!ct?.id) continue;
        const cname = ct.name || ct.notify || ct.verifiedName;
        if (cname) store.contacts[ct.id] = cname;
      }
      for (const c of chats || []) recordChatMeta(c);
      recordBaileysMessages(messages);
      flushStoreSync();
    });

    sock.ev.on("messages.upsert", ({ messages, type }) => {
      recordBaileysMessages(messages, { isLiveNotify: type === "notify" });
      if (type === "notify") flushStoreSync();
    });
  } catch (err) {
    connectionStatus = "error";
    lastError = String(err?.message || err);
  }
}

// ── Local HTTP Server (127.0.0.1 only) ───────────────────────────────────────
function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  res.end(body);
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let data = "";
    req.on("data", (chunk) => {
      data += chunk;
      if (data.length > 1_048_576) {
        reject(new Error("Payload too large"));
      }
    });
    req.on("end", () => {
      try {
        resolve(data ? JSON.parse(data) : {});
      } catch (e) {
        reject(e);
      }
    });
    req.on("error", reject);
  });
}

function safeFileName(name) {
  return String(name || "attachment")
    .replace(/[^a-zA-Z0-9._-]/g, "_")
    .slice(0, 120);
}

const server = http.createServer(async (req, res) => {
  try {
    const parsedUrl = new URL(req.url || "/", `http://${HOST}:${PORT}`);
    const pathname = parsedUrl.pathname;

    if (req.method === "GET" && pathname === "/status") {
      const rateState = loadRateState();
      const now = Date.now();
      const recent24h = rateState.timestamps.filter((ts) => now - ts < 86_400_000).length;
      return sendJson(res, 200, {
        ok: true,
        status: connectionStatus,
        connected: connectionStatus === "connected",
        selfJid,
        hasQr: Boolean(currentQrText),
        qrPngPath: fs.existsSync(QR_PNG_PATH) ? QR_PNG_PATH : null,
        lastError,
        chatsCached: Object.keys(store.chats).length,
        policy: {
          ...POLICY,
          allowedSendJids: Array.from(loadAllowlistedJids()),
          sentLast24h: recent24h,
        },
      });
    }

    if (req.method === "GET" && pathname === "/qr") {
      if (parsedUrl.searchParams.get("format") === "html") {
        const autoRefresh =
          connectionStatus !== "connected"
            ? '<meta http-equiv="refresh" content="2">'
            : "";
        let body = "";
        if (connectionStatus === "connected") {
          body = `<h2 style="color:#22ff75">Parmana WhatsApp Connected</h2><p style="color:#aaa">Linked (${selfJid || "active"}). Chats sync ho rahe hain — ye tab band kar sakte ho.</p>`;
        } else if (currentQrDataUrl) {
          body = `<h2>Parmana WhatsApp Link</h2><img src="${currentQrDataUrl}" style="border-radius:12px;background:#fff;padding:12px"/><p style="color:#aaa">Open WhatsApp &rarr; Linked Devices &rarr; Link a Device</p>`;
        } else {
          body = `<h2>Parmana WhatsApp Bridge</h2><p>Status: <b>${connectionStatus}</b> — generating QR, auto-refreshing every 2s...</p>`;
        }
        const html = `<!doctype html><html><head>${autoRefresh}<title>Parmana WhatsApp Link</title></head><body style="font-family:-apple-system,sans-serif;background:#111;color:#eee;display:flex;flex-direction:column;align-items:center;justify-content:center;height:100vh;margin:0">${body}</body></html>`;
        res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
        return res.end(html);
      }
      return sendJson(res, 200, {
        ok: true,
        status: connectionStatus,
        qr: currentQrText,
        qrDataUrl: currentQrDataUrl,
        qrPngPath: fs.existsSync(QR_PNG_PATH) ? QR_PNG_PATH : null,
      });
    }

    if (req.method === "GET" && pathname === "/chats") {
      const limit = Math.min(50, Math.max(1, Number.parseInt(parsedUrl.searchParams.get("limit") || "15", 10)));
      const query = (parsedUrl.searchParams.get("query") || "").trim().toLowerCase();
      const unreadOnly = parsedUrl.searchParams.get("unread_only") === "1";
      let chats = Object.values(store.chats);
      if (unreadOnly) {
        chats = chats.filter((c) => Number(c.unreadCount || 0) > 0);
      }
      if (query) {
        chats = chats.filter(
          (c) =>
            String(c.name || "").toLowerCase().includes(query) ||
            String(c.jid || "").toLowerCase().includes(query) ||
            String(c.lastMessagePreview || "").toLowerCase().includes(query)
        );
      }
      chats.sort((a, b) => (b.lastTimestamp || 0) - (a.lastTimestamp || 0));
      return sendJson(res, 200, { ok: true, chats: chats.slice(0, limit) });
    }

    if (req.method === "GET" && pathname === "/messages") {
      const jidOrQuery = (parsedUrl.searchParams.get("jid") || "").trim();
      const limit = Math.min(50, Math.max(1, Number.parseInt(parsedUrl.searchParams.get("limit") || "20", 10)));
      const unreadOnly = parsedUrl.searchParams.get("unread_only") === "1";
      if (!jidOrQuery) {
        return sendJson(res, 400, { ok: false, error: "jid query parameter is required" });
      }
      let targetJid = jidOrQuery;
      if (!store.messages[targetJid]) {
        const norm = normalizeJid(jidOrQuery);
        if (store.messages[norm]) {
          targetJid = norm;
        } else {
          const q = jidOrQuery.toLowerCase();
          const matchedChat = Object.values(store.chats).find(
            (c) =>
              String(c.name || "").toLowerCase().includes(q) ||
              String(c.jid || "").toLowerCase().includes(q)
          );
          if (matchedChat) targetJid = matchedChat.jid;
        }
      }
      const chatMeta = store.chats[targetJid] || {};
      const unreadCount = Number(chatMeta.unreadCount || 0);
      const allMsgs = store.messages[targetJid] || [];
      let msgs;
      if (unreadOnly && unreadCount > 0) {
        const incoming = allMsgs.filter((m) => !m.fromMe);
        msgs = incoming.slice(-Math.min(limit, unreadCount));
      } else {
        msgs = allMsgs.slice(-limit);
      }
      return sendJson(res, 200, {
        ok: true,
        jid: targetJid,
        chatName: chatMeta.name || targetJid,
        unreadCount,
        messages: msgs,
      });
    }

    if (req.method === "POST" && pathname === "/download") {
      const body = await readJsonBody(req);
      const jid = String(body.jid || "").trim();
      const messageIds = Array.isArray(body.message_ids) ? body.message_ids : null;
      const onlyLast = Math.min(20, Math.max(1, Number(body.limit || 10)));

      if (!jid) {
        return sendJson(res, 400, { ok: false, error: "jid is required" });
      }
      let resolvedJid = jid;
      if (!store.messages[resolvedJid]) {
        const norm = normalizeJid(jid);
        if (store.messages[norm]) resolvedJid = norm;
        else {
          const q = jid.toLowerCase();
          const c = Object.values(store.chats).find(
            (x) => String(x.name || "").toLowerCase().includes(q) || String(x.jid || "").includes(q)
          );
          if (c) resolvedJid = c.jid;
        }
      }

      const allChatMsgs = store.messages[resolvedJid] || [];
      const msgs = allChatMsgs.slice(-onlyLast);
      const targetMedia = msgs.filter((item) => {
        if (!item.mediaType) return false;
        if (messageIds && !messageIds.includes(item.id)) return false;
        if (item.downloadedPath && fs.existsSync(item.downloadedPath)) return false;
        return !rawMessageObjects.has(item.id);
      });

      // If raw media objects aren't in cache yet (e.g. synced before cache or restarted), pull on-demand from phone
      if (targetMedia.length > 0 && sock && connectionStatus === "connected") {
        try {
          const anchor = targetMedia[targetMedia.length - 1];
          const tsMs = (Number(anchor.timestamp || Math.floor(Date.now() / 1000)) + 2) * 1000;
          await sock.fetchMessageHistory?.(
            Math.max(20, onlyLast + 5),
            { remoteJid: resolvedJid, id: anchor.id, fromMe: Boolean(anchor.fromMe) },
            tsMs
          );
        } catch {
          // ignore on-demand fetch error
        }
        // Also try placeholder resend for individual missing items
        for (const tm of targetMedia.slice(-5)) {
          if (!rawMessageObjects.has(tm.id)) {
            sock.requestPlaceholderResend?.({
              remoteJid: resolvedJid,
              id: tm.id,
              fromMe: Boolean(tm.fromMe),
            }).catch(() => {});
          }
        }
        const deadline = Date.now() + 4500;
        while (Date.now() < deadline && targetMedia.some((tm) => !rawMessageObjects.has(tm.id))) {
          await new Promise((r) => setTimeout(r, 250));
        }
      }

      const downloaded = [];
      const errors = [];

      for (const item of msgs) {
        if (!item.mediaType) continue;
        if (messageIds && !messageIds.includes(item.id)) continue;
        if (item.downloadedPath && fs.existsSync(item.downloadedPath)) {
          downloaded.push({ id: item.id, file: item.downloadedPath, cached: true });
          continue;
        }
        const raw = rawMessageObjects.get(item.id);
        if (!raw) {
          errors.push({ id: item.id, error: "Pre-cache media (synced before local media cache). New photos/PDFs download across restarts; forward once or Re-Link QR to backfill old media." });
          continue;
        }
        try {
          const buffer = await downloadMediaMessage(
            raw,
            "buffer",
            {},
            { logger, reuploadRequest: sock?.updateMediaMessage }
          );
          const chatSlug = safeFileName(store.chats[resolvedJid]?.name || resolvedJid.split("@")[0]);
          const targetDir = path.join(MEDIA_DIR, chatSlug);
          fs.mkdirSync(targetDir, { recursive: true });
          const outName = `${item.timestamp}_${safeFileName(item.fileName || item.id)}`;
          const outPath = path.join(targetDir, outName);
          fs.writeFileSync(outPath, buffer);
          item.downloadedPath = outPath;
          downloaded.push({ id: item.id, file: outPath, mediaType: item.mediaType });
        } catch (err) {
          errors.push({ id: item.id, error: String(err?.message || err) });
        }
      }
      scheduleSaveStore();
      return sendJson(res, 200, { ok: true, jid: resolvedJid, downloaded, errors });
    }

    if (req.method === "POST" && pathname === "/send") {
      const body = await readJsonBody(req);
      if (connectionStatus !== "connected" || !sock) {
        return sendJson(res, 503, { ok: false, error: `WhatsApp not connected (status=${connectionStatus})` });
      }
      const rawFilePath = String(body.file_path || "").trim();
      const guard = checkAntiSpamSend(body.to, body.message, selfJid, rawFilePath);
      if (!guard.ok) {
        const st = loadRateState();
        st.blockedCount = (st.blockedCount || 0) + 1;
        saveRateState(st);
        return sendJson(res, 403, { ok: false, blocked: true, error: guard.reason });
      }

      let waPayload = { text: guard.text };
      let sentFile = null;
      if (rawFilePath) {
        if (/[,;\n]/.test(rawFilePath)) {
          return sendJson(res, 400, { ok: false, error: "BULK_BLOCKED: Only one file_path allowed per send." });
        }
        const resolved = rawFilePath.startsWith("~/")
          ? path.join(HOME, rawFilePath.slice(2))
          : path.resolve(rawFilePath);
        if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
          return sendJson(res, 404, { ok: false, error: `File not found: ${rawFilePath}` });
        }
        const stFile = fs.statSync(resolved);
        if (stFile.size > 25 * 1024 * 1024) {
          return sendJson(res, 400, { ok: false, error: "FILE_TOO_LARGE: Max 25MB per file." });
        }
        const buf = fs.readFileSync(resolved);
        const ext = path.extname(resolved).toLowerCase();
        const fileName = path.basename(resolved);
        const mimeMap = {
          ".pdf": "application/pdf",
          ".jpg": "image/jpeg",
          ".jpeg": "image/jpeg",
          ".png": "image/png",
          ".webp": "image/webp",
          ".mp4": "video/mp4",
          ".txt": "text/plain",
          ".csv": "text/csv",
          ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        };
        const mimetype = mimeMap[ext] || "application/octet-stream";
        const captionOpt = guard.text ? { caption: guard.text } : {};
        if ([".jpg", ".jpeg", ".png", ".webp"].includes(ext)) {
          waPayload = { image: buf, mimetype, ...captionOpt };
        } else if (ext === ".mp4") {
          waPayload = { video: buf, mimetype, ...captionOpt };
        } else {
          waPayload = { document: buf, mimetype, fileName, ...captionOpt };
        }
        sentFile = fileName;
      }

      try {
        await sock.sendMessage(guard.targetJid, waPayload);
      } catch (sendErr) {
        console.error("[WA_SEND_ERR]", guard.targetJid, sendErr?.output || sendErr?.data || "", sendErr?.stack || sendErr);
        return sendJson(res, 502, {
          ok: false,
          error: `WhatsApp send failed: ${sendErr?.message || sendErr}`,
          detail: sendErr?.output?.payload || sendErr?.data || null,
        });
      }
      recordSuccessfulSend(guard.sig);
      return sendJson(res, 200, { ok: true, sent: true, to: guard.targetJid, file: sentFile });
    }

    if (req.method === "POST" && pathname === "/relink") {
      connGen++;
      clearTimeout(reconnectTimer);
      const oldSock = sock;
      sock = null;
      if (oldSock) {
        try {
          await Promise.race([
            oldSock.logout?.().catch(() => {}),
            new Promise((r) => setTimeout(r, 700)),
          ]);
        } catch {
          // ignore
        }
        try {
          oldSock.end?.(undefined);
        } catch {
          // ignore
        }
      }
      try {
        fs.rmSync(AUTH_DIR, { recursive: true, force: true });
        fs.mkdirSync(AUTH_DIR, { recursive: true });
      } catch {
        // ignore
      }
      currentQrText = null;
      currentQrDataUrl = null;
      selfJid = null;
      lastError = null;
      connectionStatus = "connecting";
      setTimeout(() => {
        connectWhatsApp();
      }, 250);
      return sendJson(res, 200, { ok: true, status: "relinking" });
    }

    if (req.method === "POST" && pathname === "/logout") {
      try {
        await sock?.logout();
      } catch {
        // ignore
      }
      try {
        fs.rmSync(AUTH_DIR, { recursive: true, force: true });
        fs.mkdirSync(AUTH_DIR, { recursive: true });
      } catch {
        // ignore
      }
      connectionStatus = "logged_out";
      return sendJson(res, 200, { ok: true, status: "logged_out" });
    }

    return sendJson(res, 404, { ok: false, error: "Not found" });
  } catch (err) {
    return sendJson(res, 500, { ok: false, error: String(err?.message || err) });
  }
});

server.listen(PORT, HOST, () => {
  console.log(JSON.stringify({ event: "bridge_listening", host: HOST, port: PORT }));
  connectWhatsApp();
});

process.on("SIGINT", () => {
  flushStoreSync();
  process.exit(0);
});

process.on("SIGTERM", () => {
  flushStoreSync();
  process.exit(0);
});
