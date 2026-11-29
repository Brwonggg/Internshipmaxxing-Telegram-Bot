from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from ..digest import run_digest
from . import command


@command("digest", "Get a digest right now")
async def digest_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.bot_data["db"]
    await update.effective_message.reply_text("🔎 Checking job boards… this takes a few minutes.")
    context.application.create_task(
        run_digest(context.bot, db, [update.effective_user.id], manual=True), update=update)
