"""Daily pipeline: scrape -> 24h window -> filter -> rank -> send."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from telegram import Bot
from telegram.constants import ParseMode

from . import filters
from .config import settings
from .db import DB
from .models import JobPosting, dedupe
from .rank import classify_programmes, rank_jobs
from .render import render_digest
from .sources import SOURCES, Company, SearchContext, make_client
from .sources.boards import company_matches

log = logging.getLogger(__name__)
MIN_SCORE = 60  # minimum fit score for a job to appear in the digest
_lock = asyncio.Lock()


def is_running() -> bool:
    return _lock.locked()


@dataclass
class Collected:
    jobs: list[JobPosting]
    ok: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    programme_ok: set[str] = field(default_factory=set)  # programme firms whose pages loaded this run


def window_start(db: DB, user_id: int, now: datetime | None = None) -> datetime:
    """Normally 24h. If the Mac was off for days, reach back to the last digest (max 72h)."""
    now = now or datetime.now(timezone.utc)
    last = db.last_digest_at(user_id)
    hours = 24
    if last:
        hours = min(72, max(24, (now - last).total_seconds() / 3600))
    return now - timedelta(hours=hours)


async def collect(db: DB, since: datetime, queries: list[str],
                  seniority_terms: list[str] | None = None) -> Collected:
    companies = [Company(r["name"], r["ats"], r["slug"]) for r in db.tracked_companies()]
    ctx = SearchContext(since=since, queries=queries, companies=companies,
                        seniority_terms=seniority_terms or ["intern"])
    result = Collected(jobs=[])
    async with make_client() as client:
        async def run(src):
            try:
                jobs = await asyncio.wait_for(src.fetch(client, ctx), src.timeout)
                partial = ", ".join(sorted(ctx.programme_failed)) if src.name == "programmes" else ""
                db.log_source(src.name, True, len(jobs), f"failed: {partial}" if partial else None)
                result.ok.append(src.name)
                return jobs
            except Exception as e:  # noqa: BLE001 - one broken scraper must not stop the digest
                log.warning("source %s failed: %r", src.name, e)
                db.log_source(src.name, False, 0, repr(e))
                result.failed.append(src.name)
                return []

        batches = await asyncio.gather(*(run(s) for s in SOURCES))
    result.jobs = [j for b in batches for j in b]
    result.programme_ok = set(ctx.programme_ok)
    return result


async def update_programmes(db: DB, user_id: int, jobs: list[JobPosting], ok_firms: set[str],
                            today: str | None = None) -> None:
    """Refresh the first-year programmes list: mark known ones as seen, classify new candidates,
    then close the ones that are over."""
    prefs = db.get_prefs(user_id)
    cands = dedupe([j for j in jobs if filters.programme_candidate(j)])
    new = []
    for j in cands:
        row = db.programme(user_id, j.dedup_key)
        if row is None:
            new.append(j)
        elif row["status"] == "open":
            db.programme_seen(user_id, j.dedup_key)
    for j, ok, rolling in (await classify_programmes(new, prefs) if new else []):
        db.add_programme(user_id, j, "open" if ok else "rejected", rolling)
    today = today or datetime.now(settings.tz).date().isoformat()
    closed = db.expire_programmes(user_id, today, ok_firms, {j.dedup_key for j in cands})
    log.info("programmes for %s: %d candidates, %d new, %d closed", user_id, len(cands), len(new), closed)


def is_open_programme(db: DB, user_id: int, j: JobPosting) -> bool:
    row = db.programme(user_id, j.dedup_key)
    return row is not None and row["status"] == "open"


def select(db: DB, user_id: int, jobs: list[JobPosting], since: datetime) -> list[JobPosting]:
    prefs = db.get_prefs(user_id)
    hours = (datetime.now(timezone.utc) - since).total_seconds() / 3600
    fresh = [j for j in jobs if j.posted_within(int(hours) + 1)]
    fresh = [j for j in fresh if j.posted_at and j.posted_at >= since]
    matched = [j for j in fresh if filters.passes(j, prefs)]
    unique = dedupe(matched)
    established_norms = db.tracked_norms(user_id, startups=False)
    startup_norms = db.tracked_norms(user_id, startups=True)
    out = []
    for j in unique:
        if db.already_sent(user_id, j.dedup_key) or is_open_programme(db, user_id, j):
            continue  # open programmes have their own section
        j.startup = company_matches(j.company, startup_norms)
        j.tracked = j.startup or company_matches(j.company, established_norms)
        out.append(j)
    return out


def build_sections(good: list[JobPosting], prefs) -> tuple[list[tuple[str, list[JobPosting]]], int]:
    """Digest order: established tracked companies, then tracked startups, then other matches.
    Returns the sections and how many tracked jobs were cut by the per-section cap."""
    established = [j for j in good if j.tracked and not j.startup]
    startups = [j for j in good if j.startup]
    others = [j for j in good if not j.tracked]
    sections = [
        ("🏢 <b>Tracked companies</b>", established[: prefs.max_tracked]),
        ("🚀 <b>Startups</b>", startups[: prefs.max_tracked]),
        ("🔭 <b>Other matches</b>", others[: prefs.discovery_count]),
    ]
    more = max(0, len(established) - prefs.max_tracked) + max(0, len(startups) - prefs.max_tracked)
    return sections, more


async def send_digest(bot: Bot, db: DB, user_id: int, jobs: list[JobPosting], checked: int,
                      failed: list[str], manual: bool = False) -> None:
    prefs = db.get_prefs(user_id)
    chat_id = db.chat_id(user_id)
    for j in jobs:
        db.store_job(j)
    ranked = await rank_jobs(jobs, prefs) if jobs else []
    early = [j for j in ranked if j.first_year_ok]
    for j in early:  # open to first-years: moves to the programmes section
        if db.programme(user_id, j.dedup_key) is None:
            db.add_programme(user_id, j, "open")
    for j in ranked:  # strict: drop anything not tech-aligned or weak
        if not j.aligned or j.score < MIN_SCORE:
            j.score = 0  # recorded as sent with score 0 so "show the rest" skips it
    good = [j for j in ranked if j.score >= MIN_SCORE and not j.first_year_ok]
    sections, more = build_sections(good, prefs)

    today = datetime.now(settings.tz).strftime("%a %d %b")
    text = render_digest(sections, today, more=more, programmes=db.open_programmes(user_id))
    await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    db.mark_programmes_shown(user_id)
    for j in ranked:  # everything ranked counts as delivered, so "show the rest" can find it
        db.mark_sent(user_id, j)
    db.set_last_digest(user_id)
    if failed:
        log.info("digest for %s sent; failed sources: %s", user_id, ", ".join(failed))


async def run_digest(bot: Bot, db: DB, user_ids: list[int] | None = None, manual: bool = False) -> None:
    """Scrape once, then build and send each user's digest."""
    async with _lock:
        user_ids = user_ids or [r["user_id"] for r in db.users() if db.get_prefs(r["user_id"]).onboarded]
        if not user_ids:
            return
        since = min(window_start(db, u) for u in user_ids)
        queries = sorted({q for u in user_ids for q in filters.queries_for(db.get_prefs(u))})
        terms = sorted({filters.SENIORITY_WORD.get(s, "") for u in user_ids for s in db.get_prefs(u).seniority} - {""})
        got = await collect(db, since, queries, terms)
        for u in user_ids:
            try:
                try:
                    await update_programmes(db, u, got.jobs, got.programme_ok)
                except Exception:  # noqa: BLE001 - the jobs digest still goes out
                    log.exception("programmes update for user %s failed", u)
                picked = select(db, u, got.jobs, window_start(db, u))
                await send_digest(bot, db, u, picked, checked=len(got.jobs), failed=got.failed, manual=manual)
            except Exception:  # noqa: BLE001
                log.exception("digest for user %s failed", u)
