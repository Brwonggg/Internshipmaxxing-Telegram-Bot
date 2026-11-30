"""Plain-English chat: an OpenAI model with tools that read and change the bot's state."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable

from . import llm, services
from .config import settings
from .db import DB
from .digest import MIN_SCORE

log = logging.getLogger(__name__)
HISTORY_LIMIT = 20  # messages kept between turns (user + assistant text only)
MAX_STEPS = 8

SYSTEM = """You are a personal job-hunting assistant inside Telegram. Every morning the bot sends the user a digest of internship/job postings from the last 24h (Singapore + remote), ranked against their resume.
The digest also has a "First-year programmes" section: insight days, discovery programmes, spring weeks and internships open to first-years (Singapore or virtual), listed until their deadline passes or they disappear.
You help them change what they track and how, and find jobs from recent digests.
Use the tools to act; never claim a change you didn't make with a tool. Keep replies short (1-4 lines), friendly, and plain text (Telegram). When listing jobs include the title, company and link.
Valid seniority values: internship, new_grad, junior, mid. Valid role_types: swe, data_ml_ai, product, design. Locations are free text such as singapore, remote, or a city.
Slash commands they can also use: /digest /poll /add /remove /edit /prefs /resume /status."""

TOOLS: list[dict[str, Any]] = [
    {"name": "get_prefs", "description": "Show the user's current preferences and tracked companies.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "update_prefs",
     "description": "Change preferences. Only pass the fields to change. List fields replace the old list, so include existing values to keep them.",
     "input_schema": {"type": "object", "properties": {
         "seniority": {"type": "array", "items": {"type": "string"}},
         "role_types": {"type": "array", "items": {"type": "string"}},
         "locations": {"type": "array", "items": {"type": "string"}},
         "discovery_count": {"type": "integer", "description": "How many 'other matches' to show (0-30)"},
         "max_tracked": {"type": "integer", "description": "How many tracked-company jobs to show (0-30)"},
         "digest_hour": {"type": "integer", "description": "Hour of day (0-23, Singapore time) for the digest"},
         "note": {"type": "string", "description": "Free-text 'what I want' note used for ranking; replaces the old note"},
     }}},
    {"name": "track_company", "description": "Start tracking a company (finds its job board automatically).",
     "input_schema": {"type": "object", "properties": {
         "name": {"type": "string"},
         "careers_url": {"type": "string", "description": "Optional careers page URL if the user gave one"}},
         "required": ["name"]}},
    {"name": "untrack_company", "description": "Stop tracking a company.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "send_company_polls", "description": "Re-send the company polls so the user can re-pick companies in bulk.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "run_digest_now", "description": "Scrape and send a fresh digest now (takes a few minutes).",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "search_recent_jobs",
     "description": "Search jobs from recent digests (including ones not shown because of the cap). Empty query lists the best recent ones.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Words to match in title/company/label, or empty"},
         "days": {"type": "integer", "description": "How far back (default 7)"},
         "limit": {"type": "integer", "description": "Max results (default 10)"}}}},
    {"name": "list_programmes",
     "description": "List the first-year programmes (insight days, discovery programmes, spring weeks, first-year internships) that are open now, nearest deadline first.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Words to match in name/company, or empty for all"}}}},
]


@dataclass
class ToolContext:
    db: DB
    user_id: int
    send_polls: Callable[[], Awaitable[int]]
    start_digest: Callable[[], None]


def _job_row(r) -> dict:
    return {"job_id": r["id"], "title": r["title"], "company": r["company"], "label": r["role_label"],
            "location": r["location"], "link": r["apply_url"] or r["url"]}


async def run_tool(ctx: ToolContext, name: str, args: dict) -> str:
    db, uid = ctx.db, ctx.user_id
    if name == "get_prefs":
        return json.dumps(services.prefs_dict(db, uid))
    if name == "update_prefs":
        prefs, problems = services.update_prefs(db, uid, **args)
        return json.dumps({"saved": services.prefs_dict(db, uid), "problems": problems})
    if name == "track_company":
        return await services.add_company(db, uid, args["name"], args.get("careers_url"))
    if name == "untrack_company":
        return services.remove_company(db, uid, args["name"])
    if name == "send_company_polls":
        n = await ctx.send_polls()
        return f"Sent {n} polls."
    if name == "run_digest_now":
        ctx.start_digest()
        return "Digest started; it will arrive in a few minutes."
    if name == "search_recent_jobs":
        q = (args.get("query") or "").lower().split()
        rows = db.recent_sent(uid, days=int(args.get("days") or 7))
        hits = [r for r in rows if (r["score"] or 0) >= MIN_SCORE
                and all(w in f"{r['title']} {r['company']} {r['role_label']}".lower() for w in q)]
        hits.sort(key=lambda r: r["score"] or 0, reverse=True)
        return json.dumps([{**_job_row(r), "score": r["score"], "why": r["reason"]}
                           for r in hits[: int(args.get("limit") or 10)]])
    if name == "list_programmes":
        q = (args.get("query") or "").lower().split()
        rows = [r for r in db.open_programmes(uid)
                if all(w in f"{r['title']} {r['company']} {r['role_label']}".lower() for w in q)]
        return json.dumps([{"name": r["role_label"] or r["title"], "company": r["company"], "link": r["url"],
                            "deadline": r["deadline"] or ("rolling" if r["rolling"] else "unknown"),
                            "why": r["reason"]} for r in rows])
    return f"Unknown tool {name}"


def _openai_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["input_schema"]}} for t in TOOLS]


async def chat(ctx: ToolContext, text: str) -> str:
    history = ctx.db.get_history(ctx.user_id)
    today = datetime.now(settings.tz).strftime("%A %d %B %Y, %H:%M")
    messages: list[dict] = ([{"role": "system", "content": SYSTEM}] + history
                            + [{"role": "user", "content": f"[{today} SGT] {text}"}])

    reply = "Sorry, I couldn't finish that. Try again or use a command."
    for _ in range(MAX_STEPS):
        resp = await llm.client().chat.completions.create(
            **llm.model_kwargs(settings.chat_model, 8000),
            tools=_openai_tools(),
            messages=messages,
        )
        msg = resp.choices[0].message
        if msg.refusal:
            reply = "I can't help with that one."
            break
        if not msg.tool_calls:
            reply = (msg.content or "").strip() or "Done."
            break
        messages.append({
            "role": "assistant", "content": msg.content,
            "tool_calls": [{"id": tc.id, "type": "function",
                            "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                           for tc in msg.tool_calls],
        })
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
                out = await run_tool(ctx, tc.function.name, args)
            except Exception as e:  # noqa: BLE001
                log.exception("tool %s failed", tc.function.name)
                out = f"Error: {e}"
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})

    # Persist only the plain text of this exchange; tool calls stay within the turn.
    history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
    history = history[-HISTORY_LIMIT:]
    while history and history[0]["role"] != "user":
        history.pop(0)
    ctx.db.save_history(ctx.user_id, history)
    return reply
