"""/edit: tap-to-change preferences menu."""
from __future__ import annotations

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from .. import services
from . import command

SENIORITY = [("internship", "Internship"), ("new_grad", "New grad"), ("junior", "Junior"), ("mid", "Mid+")]
ROLES = [("swe", "Software eng"), ("data_ml_ai", "Data / ML / AI"), ("product", "Product"), ("design", "Design")]
LOCS = [("singapore", "Singapore"), ("remote", "Remote")]


def _main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [B("Seniority", callback_data="edit:sen"), B("Role types", callback_data="edit:role")],
        [B("Locations", callback_data="edit:loc"), B("Digest time", callback_data="edit:hour")],
        [B("How many jobs", callback_data="edit:count"), B("My note", callback_data="edit:note")],
        [B("✅ Done", callback_data="edit:done")],
    ])


def _toggle_menu(key: str, options, selected: list[str], extra=None) -> InlineKeyboardMarkup:
    rows = [[B(("✅ " if v in selected else "⬜ ") + label, callback_data=f"edit:{key}:t:{v}")]
            for v, label in options]
    rows += extra or []
    rows.append([B("« Back", callback_data="edit:menu")])
    return InlineKeyboardMarkup(rows)


@command("edit", "Change your preferences")
async def edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.bot_data["db"]
    await update.effective_message.reply_html(
        services.prefs_text(db, update.effective_user.id) + "\n\nWhat do you want to change?",
        reply_markup=_main_menu())


async def on_edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    db = context.bot_data["db"]
    uid = update.effective_user.id
    p = db.get_prefs(uid)
    parts = q.data.split(":")
    section = parts[1]

    def toggled(current: list[str], value: str) -> list[str]:
        new = [v for v in current if v != value] if value in current else current + [value]
        return new or current  # never allow an empty list

    if section == "done":
        await q.edit_message_text(services.prefs_text(db, uid), parse_mode="HTML")
        return
    if section == "menu":
        await q.edit_message_text(services.prefs_text(db, uid) + "\n\nWhat do you want to change?",
                                  parse_mode="HTML", reply_markup=_main_menu())
        return
    if section == "sen":
        if len(parts) == 4:
            services.update_prefs(db, uid, seniority=toggled(p.seniority, parts[3]))
            p = db.get_prefs(uid)
        await q.edit_message_text("Which seniority levels?", reply_markup=_toggle_menu("sen", SENIORITY, p.seniority))
    elif section == "role":
        if len(parts) == 4:
            services.update_prefs(db, uid, role_types=toggled(p.role_types, parts[3]))
            p = db.get_prefs(uid)
        await q.edit_message_text("Which kinds of roles?", reply_markup=_toggle_menu("role", ROLES, p.role_types))
    elif section == "loc":
        if len(parts) == 4:
            services.update_prefs(db, uid, locations=toggled(p.locations, parts[3]))
            p = db.get_prefs(uid)
        if len(parts) == 3 and parts[2] == "add":
            context.user_data["awaiting"] = "location"
            await q.edit_message_text("Type a city or country to add (e.g. “Hong Kong”).")
            return
        opts = LOCS + [(l, l.title()) for l in p.locations if l not in dict(LOCS)]
        await q.edit_message_text("Where?", reply_markup=_toggle_menu(
            "loc", opts, p.locations, extra=[[B("➕ Add a place", callback_data="edit:loc:add")]]))
    elif section == "hour":
        if len(parts) == 3:
            services.update_prefs(db, uid, digest_hour=int(parts[2]))
            p = db.get_prefs(uid)
        hours = [6, 7, 8, 9, 10, 12, 18, 21]
        rows = [[B(("✅ " if h == p.digest_hour else "") + f"{h:02d}:00", callback_data=f"edit:hour:{h}")
                 for h in hours[i:i + 4]] for i in (0, 4)]
        await q.edit_message_text("Digest time (Singapore):",
                                  reply_markup=InlineKeyboardMarkup(rows + [[B("« Back", callback_data="edit:menu")]]))
    elif section == "count":
        if len(parts) == 4:
            services.update_prefs(db, uid, **{parts[2]: int(parts[3])})
            p = db.get_prefs(uid)
        rows = [
            [B(("✅ " if n == p.max_tracked else "") + f"Tracked {n}", callback_data=f"edit:count:max_tracked:{n}")
             for n in (10, 15, 25)],
            [B(("✅ " if n == p.discovery_count else "") + f"Other {n}", callback_data=f"edit:count:discovery_count:{n}")
             for n in (0, 5, 10)],
        ]
        await q.edit_message_text("How many jobs per digest?",
                                  reply_markup=InlineKeyboardMarkup(rows + [[B("« Back", callback_data="edit:menu")]]))
    elif section == "note":
        context.user_data["awaiting"] = "note_edit"
        await q.edit_message_text(f"Current note: {p.note or '—'}\n\nSend the new note as a message.")
