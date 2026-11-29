"""Actions shared by slash commands and the chat agent's tools."""
from __future__ import annotations

from dataclasses import asdict

from .db import DB
from .models import Prefs
from .sources.ats import resolve_board
from .sources.base import make_client

VALID = {
    "seniority": {"internship", "new_grad", "junior", "mid"},
    "role_types": {"swe", "data_ml_ai", "product", "design"},
}


async def add_company(db: DB, user_id: int, name: str, careers_url: str | None = None) -> str:
    name = name.strip()
    existing = db.find_company(name)
    if existing and existing["ats"] and not careers_url:
        db.track(user_id, existing["id"])
        return f"Tracking {existing['name']} (source: {existing['ats']})."
    async with make_client() as client:
        ats, slug = await resolve_board(client, name, careers_url=careers_url)
    cid = db.upsert_company(name, ats=ats, slug=slug)
    db.track(user_id, cid)
    if ats == "linkedin":
        return (f"Tracking {name}. I couldn't find a public job board for them, so I'll find their jobs "
                f"through LinkedIn and the other boards. If you send their careers page URL I can watch it directly.")
    return f"Tracking {name}. Found their {ats.title()} board, so I'll check it directly every day."


def remove_company(db: DB, user_id: int, name: str) -> str:
    row = db.find_company(name)
    if row is None:
        tracked = [r["name"] for r in db.tracked_companies(user_id)]
        close = [t for t in tracked if name.lower() in t.lower()]
        if len(close) == 1:
            row = db.find_company(close[0])
    if row is None:
        return f"I'm not tracking anything called “{name}”."
    db.untrack(user_id, row["id"])
    return f"Stopped tracking {row['name']}."


def list_tracked(db: DB, user_id: int) -> list[str]:
    return [r["name"] for r in db.tracked_companies(user_id)]


def update_prefs(db: DB, user_id: int, **changes) -> tuple[Prefs, list[str]]:
    """Apply validated changes; returns (new prefs, list of problems)."""
    prefs = db.get_prefs(user_id)
    problems = []
    for key, val in changes.items():
        if val is None:
            continue
        if key in VALID:
            vals = [v.strip().lower() for v in val]
            bad = [v for v in vals if v not in VALID[key]]
            if bad:
                problems.append(f"{key}: unknown {bad}; allowed {sorted(VALID[key])}")
                continue
            if vals:
                setattr(prefs, key, vals)
        elif key == "locations":
            locs = [v.strip().lower() for v in val if v.strip()]
            if locs:
                prefs.locations = locs
        elif key in ("discovery_count", "max_tracked"):
            setattr(prefs, key, max(0, min(30, int(val))))
        elif key == "digest_hour":
            prefs.digest_hour = max(0, min(23, int(val)))
        elif key == "note":
            prefs.note = str(val)[:1000]
        else:
            problems.append(f"unknown setting {key}")
    db.save_prefs(user_id, prefs)
    return prefs, problems


def prefs_text(db: DB, user_id: int) -> str:
    p = db.get_prefs(user_id)
    tracked = list_tracked(db, user_id)
    return "\n".join([
        "⚙️ <b>Your preferences</b>",
        f"• Seniority: {', '.join(p.seniority)}",
        f"• Role types: {', '.join(p.role_types)}",
        f"• Locations: {', '.join(p.locations)}",
        f"• Digest time: {p.digest_hour:02d}:00 (Singapore)",
        f"• Tracked jobs shown: up to {p.max_tracked} · other matches: {p.discovery_count}",
        f"• Note: {p.note or '—'}",
        f"• Resume: {'on file' if p.resume_summary else 'not uploaded (/resume)'}",
        f"• Tracking {len(tracked)} companies: {', '.join(tracked) or '— (use /poll)'}",
    ])


def prefs_dict(db: DB, user_id: int) -> dict:
    d = asdict(db.get_prefs(user_id))
    d["resume_summary"] = d["resume_summary"][:300]
    d["tracked_companies"] = list_tracked(db, user_id)
    return d
