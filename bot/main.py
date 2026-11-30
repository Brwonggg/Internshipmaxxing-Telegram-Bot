"""Entry point:  python -m bot.main"""
from __future__ import annotations

import logging
from datetime import datetime

from telegram import BotCommand, Update
from telegram.constants import ChatAction
from telegram.ext import (ApplicationBuilder, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, PollAnswerHandler, TypeHandler, filters)

from . import agent, services
from .commands import load_all
from .commands.edit import on_edit_callback
from .commands.resume import on_document
from .commands.start import after_note
from .config import ROOT, settings
from .db import DB
from .digest import is_running, run_digest
from .polls import on_poll_answer, send_company_polls
from .seed import seed_companies

log = logging.getLogger("bot")
WATCHDOG_EVERY = 300  # seconds


# ---- access control: only allow-listed Telegram users ----------------------

async def gatekeeper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or user.id not in settings.allowed_user_ids:
        if update.effective_message and user:
            log.warning("ignored message from non-allowed user %s (%s)", user.id, user.username)
            await update.effective_message.reply_text(
                f"Sorry, this is a private bot. (Your Telegram id is {user.id}; the owner can add it "
                f"to ALLOWED_USER_IDS.)")
        raise ApplicationHandlerStop


# ---- daily schedule --------------------------------------------------------

def due_users(db: DB, now: datetime | None = None) -> list[int]:
    """Users whose digest hour has passed today (local time) and who haven't had one today.
    Checked every 5 minutes and again right after the Mac wakes, so a Mac asleep at 8:00 catches up."""
    now = now or datetime.now(settings.tz)
    due = []
    for r in db.users():
        uid = r["user_id"]
        prefs = db.get_prefs(uid)
        if not prefs.onboarded or now.hour < prefs.digest_hour:
            continue
        last = db.last_digest_at(uid)
        if last is None or last.astimezone(settings.tz).date() < now.date():
            due.append(uid)
    return due


async def watchdog(context: ContextTypes.DEFAULT_TYPE) -> None:
    if is_running():  # a digest is already being built; check again next tick
        return
    db: DB = context.bot_data["db"]
    users = due_users(db)
    if users:
        log.info("digest due for %s", users)
        await run_digest(context.bot, db, users)


# ---- chat --------------------------------------------------------

async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db: DB = context.bot_data["db"]
    uid = update.effective_user.id
    db.ensure_user(uid, update.effective_chat.id)
    text = update.effective_message.text.strip()
    awaiting = context.user_data.get("awaiting")

    if awaiting == "resume":
        await update.effective_message.reply_text("Please send your resume as a PDF file, or /skip.")
        return
    if awaiting in ("note", "note_edit"):
        services.update_prefs(db, uid, note=text)
        if awaiting == "note":
            await after_note(update, context)
        else:
            context.user_data.pop("awaiting", None)
            await update.effective_message.reply_text("Note saved. I'll use it when ranking jobs.")
        return
    if awaiting == "location":
        context.user_data.pop("awaiting", None)
        p = db.get_prefs(uid)
        services.update_prefs(db, uid, locations=p.locations + [text.lower()])
        await update.effective_message.reply_text(f"Added {text}. Use /edit to change more.")
        return

    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    ctx = agent.ToolContext(
        db=db, user_id=uid,
        send_polls=lambda: send_company_polls(context.bot, db, uid),
        start_digest=lambda: context.application.create_task(run_digest(context.bot, db, [uid], manual=True)),
    )
    try:
        reply = await agent.chat(ctx, text)
    except Exception:  # noqa: BLE001
        log.exception("chat failed")
        reply = "Something went wrong talking to the AI model. Commands like /edit and /prefs still work."
    await update.effective_message.reply_text(reply, disable_web_page_preview=True)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("handler error", exc_info=context.error)


# ---- wiring ----------------------------------------------------------------

async def post_init(app) -> None:
    db: DB = app.bot_data["db"]
    # Loads companies added to data/companies_seed.yaml since the last start (and their aliases).
    # Only new companies are probed, so this is quick after the first run.
    await seed_companies(db)
    commands = load_all()
    await app.bot.set_my_commands([BotCommand(c.name, c.description[:256]) for c in commands.values() if c.menu])


def build_app():
    if not settings.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set (copy .env.example to .env)")
    if not settings.allowed_user_ids:
        raise SystemExit("ALLOWED_USER_IDS is not set; message @userinfobot on Telegram to get your id")

    app = ApplicationBuilder().token(settings.telegram_token).post_init(post_init).build()
    app.bot_data["db"] = DB(settings.db_path)

    app.add_handler(TypeHandler(Update, gatekeeper), group=-1)
    for c in load_all().values():
        app.add_handler(CommandHandler(c.name, c.handler))
    app.add_handler(PollAnswerHandler(on_poll_answer))
    app.add_handler(CallbackQueryHandler(on_edit_callback, pattern=r"^edit:"))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)

    # If the Mac was asleep when a check was due, run it as soon as it wakes instead of skipping it
    # (misfire_grace_time=None), and merge several missed checks into one (coalesce).
    app.job_queue.run_repeating(watchdog, interval=WATCHDOG_EVERY, first=15, name="digest-watchdog",
                                job_kwargs={"misfire_grace_time": None, "coalesce": True})
    return app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(ROOT / "data" / "bot.log")],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    build_app().run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
