"""/poll, /add, /remove"""
from __future__ import annotations

import re

from telegram import Update
from telegram.ext import ContextTypes

from .. import services
from ..polls import send_company_polls
from . import command


@command("poll", "Re-pick tracked companies with polls")
async def poll(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_company_polls(context.bot, context.bot_data["db"], update.effective_user.id)


@command("add", "Track a company: /add Revolut [careers URL]")
async def add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args)
    if not text:
        await update.effective_message.reply_text("Usage: /add <company> [careers page URL]")
        return
    url_m = re.search(r"https?://\S+", text)
    url = url_m.group(0) if url_m else None
    name = text.replace(url, "").strip() if url else text
    await update.effective_message.reply_text(f"Looking up {name}…")
    msg = await services.add_company(context.bot_data["db"], update.effective_user.id, name, url)
    await update.effective_message.reply_text(msg)


@command("remove", "Stop tracking a company: /remove Shopee")
async def remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name = " ".join(context.args)
    db = context.bot_data["db"]
    if not name:
        names = services.list_tracked(db, update.effective_user.id)
        await update.effective_message.reply_text(
            "Usage: /remove <company>\nTracking: " + (", ".join(names) or "nothing yet"))
        return
    await update.effective_message.reply_text(services.remove_company(db, update.effective_user.id, name))
