"""/resume and PDF uploads."""
from __future__ import annotations

import io
import logging

from pypdf import PdfReader
from telegram import Update
from telegram.ext import ContextTypes

from ..rank import summarize_resume
from . import command
from .start import after_resume

log = logging.getLogger(__name__)


@command("resume", "Upload or replace your resume (PDF)")
async def resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["awaiting"] = "resume"
    await update.effective_message.reply_text("Send your resume as a PDF and I'll use it to rank jobs.")


async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    doc = update.effective_message.document
    if not doc or doc.mime_type != "application/pdf":
        await update.effective_message.reply_text("Please send the resume as a PDF file.")
        return
    if doc.file_size and doc.file_size > 10 * 1024 * 1024:
        await update.effective_message.reply_text("That PDF is over 10 MB; please send a smaller one.")
        return
    await update.effective_message.reply_text("📄 Reading your resume…")
    data = await (await doc.get_file()).download_as_bytearray()
    try:
        text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(bytes(data))).pages)
    except Exception:  # noqa: BLE001
        log.exception("pdf parse failed")
        text = ""
    if len(text.strip()) < 200:
        await update.effective_message.reply_text(
            "I couldn't read text from that PDF (it may be a scanned image). Try exporting it as a text PDF.")
        return
    summary = await summarize_resume(text)
    db = context.bot_data["db"]
    uid = update.effective_user.id
    prefs = db.get_prefs(uid)
    prefs.resume_summary = summary
    db.save_prefs(uid, prefs)
    await update.effective_message.reply_text(f"Got it. Here's what I'll rank against:\n\n{summary}")
    await after_resume(update, context)
