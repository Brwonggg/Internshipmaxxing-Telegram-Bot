from __future__ import annotations

from datetime import datetime
from html import escape

from telegram import Update
from telegram.ext import ContextTypes

from ..config import settings
from ..sources import SOURCES
from . import command


@command("status", "Last run and health of each job source")
async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.bot_data["db"]
    last = db.last_digest_at(update.effective_user.id)
    lines = ["📊 <b>Status</b>",
             f"Last digest: {last.astimezone(settings.tz):%a %d %b %H:%M} SGT" if last else "Last digest: never"]
    rows = {r["source"]: r for r in db.source_status()}
    exp = {s.name for s in SOURCES if s.experimental}
    for s in SOURCES:
        r = rows.get(s.name)
        tag = " (experimental)" if s.name in exp else ""
        if not r:
            lines.append(f"⚪ {s.name}{tag}: not run yet")
            continue
        when = datetime.fromisoformat(r["ran_at"]).astimezone(settings.tz).strftime("%d %b %H:%M")
        if r["ok"] and r["error"]:  # ran, but some pages failed (e.g. a programme firm's site)
            lines.append(f"🟡 {s.name}{tag}: {r['count']} postings ({when}); {escape(r['error'][:120])}")
        elif r["ok"]:
            lines.append(f"🟢 {s.name}{tag}: {r['count']} postings ({when})")
        else:
            lines.append(f"🔴 {s.name}{tag}: failed {when}: {escape((r['error'] or '')[:120])}")
    await update.effective_message.reply_html("\n".join(lines))
