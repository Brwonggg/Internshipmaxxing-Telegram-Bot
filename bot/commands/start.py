"""/start onboarding: resume -> what you want -> company polls."""
from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from ..polls import send_company_polls
from . import command

INTRO = (
    "👋 Hi! Every morning at 8:00 (Singapore time) I'll send you new internship postings from the last 24h, "
    "ranked for you, with direct apply links.\n\n"
    "Quick setup (3 steps):\n"
    "1️⃣ Send me your resume as a PDF (or /skip)."
)


@command("start", "Set up the bot")
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.bot_data["db"]
    db.ensure_user(update.effective_user.id, update.effective_chat.id)
    context.user_data["onboarding"] = True
    context.user_data["awaiting"] = "resume"
    await update.effective_message.reply_text(INTRO)


@command("skip", "Skip a setup step", menu=False)
async def skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    step = context.user_data.get("awaiting")
    if step == "resume":
        await after_resume(update, context)
    elif step == "note":
        await after_note(update, context)
    else:
        await update.effective_message.reply_text("Nothing to skip right now.")


async def after_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.user_data.get("onboarding"):
        context.user_data.pop("awaiting", None)
        return
    context.user_data["awaiting"] = "note"
    await update.effective_message.reply_text(
        "2️⃣ In a sentence or two, what are you looking for? e.g. “Backend or ML internships for summer, "
        "Python/Go, prefer product companies, no Mandarin-required roles”. (or /skip)")


async def after_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.bot_data["db"]
    uid = update.effective_user.id
    context.user_data.pop("awaiting", None)
    context.user_data.pop("onboarding", None)
    prefs = db.get_prefs(uid)
    prefs.onboarded = True
    db.save_prefs(uid, prefs)
    db.set_last_digest(uid)  # first scheduled digest is tomorrow morning
    await update.effective_message.reply_text("3️⃣ Last step: pick the companies to track.")
    await send_company_polls(context.bot, db, uid)
    await update.effective_message.reply_text(
        "✅ All set. Your first digest arrives at 8:00 tomorrow, or send /digest to get one now. "
        "You can talk to me normally any time, e.g. “also include new grad roles” or “stop tracking Shopee”.")
