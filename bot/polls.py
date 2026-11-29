"""Company-picking polls. Ticked = tracked. Each poll covers one group (max 10 options)."""
from __future__ import annotations

import json
import logging

from telegram import Bot, Update
from telegram.ext import ContextTypes

from .db import DB

log = logging.getLogger(__name__)
NONE_OPTION = "None from this group"
MAX_COMPANIES_PER_POLL = 9  # + the "none" option = Telegram's 10-option limit


async def send_company_polls(bot: Bot, db: DB, user_id: int, groups: list[str] | None = None) -> int:
    chat_id = db.chat_id(user_id)
    tracked = {r["id"] for r in db.tracked_companies(user_id)}
    await bot.send_message(
        chat_id,
        "🏢 <b>Pick the companies to track.</b>\nTick every company you want; leave the rest blank. "
        "If none in a group interest you, tick “None from this group”. You can re-vote any time.",
        parse_mode="HTML",
    )
    sent = 0
    for group, companies in db.company_groups().items():
        if groups and group not in groups:
            continue
        for part, start in enumerate(range(0, len(companies), MAX_COMPANIES_PER_POLL)):
            chunk = companies[start:start + MAX_COMPANIES_PER_POLL]
            names = [("⭐ " if c["id"] in tracked else "") + c["name"] for c in chunk]
            title = group if len(companies) <= MAX_COMPANIES_PER_POLL else f"{group} ({part + 1})"
            msg = await bot.send_poll(
                chat_id, f"Track which {title} companies?", names + [NONE_OPTION],
                is_anonymous=False, allows_multiple_answers=True,
            )
            db.save_poll(msg.poll.id, user_id, group, [c["id"] for c in chunk])
            sent += 1
    await bot.send_message(chat_id, "Missing a company? Use /add &lt;name&gt; or just tell me “track Revolut”.",
                           parse_mode="HTML")
    return sent


async def on_poll_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db: DB = context.bot_data["db"]
    ans = update.poll_answer
    row = db.get_poll(ans.poll_id)
    if row is None or row["user_id"] != ans.user.id:
        return
    company_ids: list[int] = json.loads(row["company_ids"])
    chosen = {company_ids[i] for i in ans.option_ids if i < len(company_ids)}  # index == len -> "none"
    for cid in company_ids:  # a re-vote (or retracted vote) replaces this poll's selection
        if cid in chosen:
            db.track(ans.user.id, cid)
        else:
            db.untrack(ans.user.id, cid)
    log.info("user %s poll %s -> tracking %d of %d", ans.user.id, row["group_name"], len(chosen), len(company_ids))
