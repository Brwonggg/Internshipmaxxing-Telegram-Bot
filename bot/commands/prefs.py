from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from .. import services
from . import command


@command("prefs", "Show your preferences")
async def prefs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_html(services.prefs_text(context.bot_data["db"], update.effective_user.id))
