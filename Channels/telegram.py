# ╔══════════════════════════════════════════════════════════════════╗
# ║           PARMANA — Channel: Telegram                           ║
# ║  Async Telegram bot via python-telegram-bot v21.                ║
# ║  Wired directly to Agent. Supports text, images, commands.      ║
# ╚══════════════════════════════════════════════════════════════════╝

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from core.agent import Agent
from core.config_loader import load_config
from Memory.thread_store import ThreadStore

logger = logging.getLogger(__name__)


# ── Config ────────────────────────────────────────────────────────────────────

def _load_cfg() -> dict:
    try:
        return load_config("config.yaml").get("telegram", {})
    except Exception:
        return {}

_cfg              = _load_cfg()
_ENABLED          = _cfg.get("enabled", False)
_PARSE_MODE       = _cfg.get("parse_mode", "Markdown")
_STREAM           = _cfg.get("stream", False)
_ALLOWED_USER_IDS: set[int] = set(_cfg.get("allowed_user_ids", []))
for _raw_id in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").split(","):
    _raw_id = _raw_id.strip()
    if _raw_id.isdigit():
        _ALLOWED_USER_IDS.add(int(_raw_id))


# ── Auth Guard ────────────────────────────────────────────────────────────────

def _is_allowed(update: Update) -> bool:
    allowed = set(_ALLOWED_USER_IDS)
    for raw_id in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").split(","):
        raw_id = raw_id.strip()
        if raw_id.isdigit():
            allowed.add(int(raw_id))
    if not allowed:
        return True  # open to all if no whitelist configured
    user = update.effective_user
    return user is not None and user.id in allowed


async def _deny(update: Update) -> None:
    await update.message.reply_text("⛔ Unauthorized.")


# ── Telegram Bot ──────────────────────────────────────────────────────────────

class TelegramChannel:
    """
    Telegram interface for Parmana.

    Commands:
        /start          — greeting + status
        /new            — clear session memory
        /status         — show agent status
        /provider <name> — switch LLM provider
        /model <name>   — switch model
        /skills         — list available skills
        /help           — command reference

    Messages:
        Text            — routed to agent.run()
        Photo           — routed to agent.run() with vision
        Document (image) — same as photo

    Inline:
        Callback buttons for quick provider switching.
    """

    def __init__(self, agent: Agent, token: Optional[str] = None):
        self._agent = agent
        self._threads = ThreadStore()
        self._staged_files: dict[str, list[str]] = {}
        self._inbox_dir = Path.home() / "Downloads" / "PramanaInbox"
        self._inbox_dir.mkdir(parents=True, exist_ok=True)
        self._token = token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        if not self._token:
            raise ValueError("TELEGRAM_BOT_TOKEN not set.")

        self._app = (
            Application.builder()
            .token(self._token)
            .build()
        )
        self._register_handlers()

    # ── Handler Registration ──────────────────────────────────────────────────

    def _register_handlers(self) -> None:
        app = self._app

        # Commands
        app.add_handler(CommandHandler("start",    self._cmd_start))
        app.add_handler(CommandHandler("new",      self._cmd_new))
        app.add_handler(CommandHandler("status",   self._cmd_status))
        app.add_handler(CommandHandler("provider", self._cmd_provider))
        app.add_handler(CommandHandler("model",    self._cmd_model))
        app.add_handler(CommandHandler("skills",   self._cmd_skills))
        app.add_handler(CommandHandler("help",     self._cmd_help))

        # Inline button callbacks
        app.add_handler(CallbackQueryHandler(self._callback_handler))

        # Messages: text
        app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self._handle_text)
        )

        # Messages: photos & any documents (PDFs, images, text)
        app.add_handler(MessageHandler(filters.PHOTO, self._handle_photo))
        app.add_handler(MessageHandler(filters.Document.ALL, self._handle_document))

        logger.debug("Telegram handlers registered.")

    # ── Commands ──────────────────────────────────────────────────────────────

    async def _cmd_start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)
        status = self._agent.status()
        text = (
            f"*Pramāṇa* online.\n"
            f"Provider: `{status['provider']}`\n"
            f"Skills: `{', '.join(status['skills']) or 'none'}`\n\n"
            f"Send a message to begin. /help for commands."
        )
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    async def _cmd_new(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)
        uid = str(update.effective_user.id if update.effective_user else "anon")
        self._staged_files.pop(uid, None)
        self._agent.clear_session()
        await update.message.reply_text("Session cleared. Fresh context.")

    async def _cmd_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)
        s = self._agent.status()
        lines = [
            f"*Provider:* `{s['provider']}`",
            f"*Loaded:* `{', '.join(s['providers_loaded'])}`",
            f"*Skills:* `{', '.join(s['skills'])}`",
            f"*Session:* `{s['session']}`",
            f"*Vector:* `{s['vector']}`",
        ]
        await update.message.reply_text(
            "\n".join(lines), parse_mode=ParseMode.MARKDOWN
        )

    async def _cmd_provider(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)

        args = ctx.args
        if args:
            provider = args[0].lower()
            try:
                self._agent.set_provider(provider)
                await update.message.reply_text(f"Provider → `{provider}`", parse_mode=ParseMode.MARKDOWN)
            except Exception as e:
                await update.message.reply_text(f"Error: {e}")
        else:
            # Show inline keyboard of available providers
            providers = self._agent.providers
            buttons = [
                [InlineKeyboardButton(p, callback_data=f"provider:{p}")]
                for p in providers
            ]
            markup = InlineKeyboardMarkup(buttons)
            await update.message.reply_text("Select a provider:", reply_markup=markup)

    async def _cmd_model(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)
        args = ctx.args
        if not args:
            await update.message.reply_text("Usage: /model <model_name>")
            return
        model = args[0]
        provider = self._agent._default_provider
        try:
            self._agent.set_provider(provider, model=model)
            await update.message.reply_text(
                f"Model → `{model}` on `{provider}`", parse_mode=ParseMode.MARKDOWN
            )
        except Exception as e:
            await update.message.reply_text(f"Error: {e}")

    async def _cmd_skills(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)
        skills = self._agent.skills
        if not skills:
            await update.message.reply_text("No skills enabled.")
            return
        lines = [f"• `{s}`" for s in skills]
        await update.message.reply_text(
            "*Enabled skills:*\n" + "\n".join(lines),
            parse_mode=ParseMode.MARKDOWN,
        )

    async def _cmd_help(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)
        text = (
            "*Pramāṇa Commands*\n\n"
            "/start — status\n"
            "/new — clear session\n"
            "/status — detailed agent status\n"
            "/provider [name] — switch provider\n"
            "/model <name> — switch model\n"
            "/skills — list tools\n"
            "/help — this message\n\n"
            "Send any text or image to chat."
        )
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

    # ── Message Handlers ──────────────────────────────────────────────────────

    async def _handle_text(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)

        user_input = update.message.text.strip()
        if not user_input:
            return

        await update.message.chat.send_action(ChatAction.TYPING)

        uid = str(update.effective_user.id if update.effective_user else "anon")
        tid = f"tg_{uid}"
        if self._agent._session.turn_count == 0:
            self._threads.restore_session(tid, self._agent._session)

        staged = self._staged_files.pop(uid, [])
        if staged:
            files_block = "\n".join(f"- {p}" for p in staged)
            user_input = (
                f"{user_input}\n\nAttached files (use read_file to inspect PDFs/screenshots & "
                f"pass comma-separated paths in mail_send attachments):\n{files_block}"
            )

        try:
            result = await self._agent.run(
                user_input=user_input,
                stream=False,  # Telegram edits message for streaming — handled separately
            )
            self._threads.append_turn(
                thread_id=tid,
                user_text=user_input,
                assistant_reply=result.reply,
                provider=result.provider,
                model=result.model,
                tool_calls=[tc.get("tool", "") for tc in result.tool_calls],
                latency_ms=result.latency_ms,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            )
            await self._send_reply(update, result.reply, result)
        except Exception as e:
            logger.exception(f"Agent error on text message: {e}")
            await update.message.reply_text(f"Error: {e}")

    def _stage_bytes(self, uid: str, filename: str, data: bytes) -> Path:
        safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).name) or "file.bin"
        target = self._inbox_dir / f"{uid}_{int(time.time())}_{safe_name}"
        target.write_bytes(data)
        self._staged_files.setdefault(uid, []).append(str(target))
        return target

    async def _run_staged_prompt(self, update: Update, uid: str, caption: str) -> None:
        staged = self._staged_files.pop(uid, [])
        files_block = "\n".join(f"- {p}" for p in staged)
        prompt = (
            f"{caption}\n\nAttached files (use read_file to inspect PDFs/screenshots & "
            f"pass comma-separated paths in mail_send attachments):\n{files_block}"
        )
        tid = f"tg_{uid}"
        if self._agent._session.turn_count == 0:
            self._threads.restore_session(tid, self._agent._session)
        result = await self._agent.run(user_input=prompt, stream=False)
        self._threads.append_turn(
            thread_id=tid,
            user_text=prompt,
            assistant_reply=result.reply,
            provider=result.provider,
            model=result.model,
            tool_calls=[tc.get("tool", "") for tc in result.tool_calls],
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        await self._send_reply(update, result.reply, result)

    async def _handle_photo(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)

        uid = str(update.effective_user.id if update.effective_user else "anon")
        photo = update.message.photo[-1]
        image_bytes = await self._download_file(photo.file_id, ctx)
        saved = self._stage_bytes(uid, f"photo_{photo.file_unique_id}.jpg", image_bytes)

        caption = (update.message.caption or "").strip()
        if not caption:
            cnt = len(self._staged_files.get(uid, []))
            await update.message.reply_text(
                f"📎 Saved `{saved.name}` ({cnt} file(s) ready). Send more docs or send broker/instructions.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            await self._run_staged_prompt(update, uid, caption)
        except Exception as e:
            logger.exception(f"Agent error on photo: {e}")
            await update.message.reply_text(f"Error: {e}")

    async def _handle_document(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_allowed(update):
            return await _deny(update)

        uid = str(update.effective_user.id if update.effective_user else "anon")
        doc = update.message.document
        raw_bytes = await self._download_file(doc.file_id, ctx)
        saved = self._stage_bytes(uid, doc.file_name or f"doc_{doc.file_unique_id}", raw_bytes)

        caption = (update.message.caption or "").strip()
        if not caption:
            cnt = len(self._staged_files.get(uid, []))
            await update.message.reply_text(
                f"📎 Saved `{saved.name}` ({cnt} file(s) ready). Send more docs or send broker/instructions.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            await self._run_staged_prompt(update, uid, caption)
        except Exception as e:
            logger.exception(f"Agent error on document: {e}")
            await update.message.reply_text(f"Error: {e}")

    # ── Inline Callbacks ──────────────────────────────────────────────────────

    async def _callback_handler(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()

        data = query.data or ""
        if data.startswith("provider:"):
            provider = data.split(":", 1)[1]
            try:
                self._agent.set_provider(provider)
                await query.edit_message_text(f"Provider → `{provider}`", parse_mode=ParseMode.MARKDOWN)
            except Exception as e:
                await query.edit_message_text(f"Error: {e}")

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _download_file(self, file_id: str, ctx: ContextTypes.DEFAULT_TYPE) -> bytes:
        file = await ctx.bot.get_file(file_id)
        buf = io.BytesIO()
        await file.download_to_memory(buf)
        return buf.getvalue()

    async def _send_reply(
        self,
        update: Update,
        text: str,
        result: "TurnResult",
    ) -> None:
        """
        Send reply with optional provider footer.
        Splits long messages to respect Telegram's 4096 char limit.
        """
        footer = ""
        if _cfg.get("show_provider", False):
            footer = f"\n\n_via {result.provider}/{result.model}_"

        full_text = text + footer
        parse_mode = _PARSE_MODE if _PARSE_MODE in ("Markdown", "HTML") else None

        # Telegram max message length
        chunk_size = 4000
        chunks = [full_text[i:i+chunk_size] for i in range(0, len(full_text), chunk_size)]

        for chunk in chunks:
            try:
                await update.message.reply_text(chunk, parse_mode=parse_mode)
            except Exception:
                # If markdown parse fails, send as plain text
                await update.message.reply_text(chunk, parse_mode=None)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def set_commands(self) -> None:
        """Register bot commands with Telegram (shows in UI menu)."""
        commands = [
            BotCommand("start",    "Status and greeting"),
            BotCommand("new",      "Clear session memory"),
            BotCommand("status",   "Detailed agent status"),
            BotCommand("provider", "Switch LLM provider"),
            BotCommand("model",    "Switch model"),
            BotCommand("skills",   "List enabled tools"),
            BotCommand("help",     "Command reference"),
        ]
        await self._app.bot.set_my_commands(commands)
        logger.info("Telegram bot commands registered.")

    def run_polling(self) -> None:
        """Start the bot in polling mode (blocking)."""
        logger.info("Starting Telegram bot (polling)...")

        async def post_init(app: Application) -> None:
            await self.set_commands()

        self._app.post_init = post_init
        self._app.run_polling(drop_pending_updates=True)

    async def run_webhook(
        self,
        webhook_url: str,
        listen: str = "0.0.0.0",
        port: int = 8443,
        cert_path: Optional[str] = None,
        key_path: Optional[str] = None,
    ) -> None:
        """Start the bot in webhook mode (non-blocking, for production)."""
        logger.info(f"Starting Telegram bot (webhook) at {webhook_url}")
        await self.set_commands()
        await self._app.run_webhook(
            listen=listen,
            port=port,
            url_path=self._token,
            webhook_url=f"{webhook_url}/{self._token}",
            cert=cert_path,
            key=key_path,
        )
