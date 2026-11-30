"""Shared pieces for job source adapters.

Two kinds of source:
  * company boards (Greenhouse, Lever, ...): fetched once per tracked company
  * job boards (LinkedIn, MyCareersFuture, ...): searched by keyword, any company
Every adapter returns a list[JobPosting]. Errors are raised and logged by the caller.
"""
from __future__ import annotations

import asyncio
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import httpx

from ..models import JobPosting

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        timeout=httpx.Timeout(20.0),
        follow_redirects=True,
    )


@dataclass
class Company:
    name: str
    ats: str | None
    slug: str | None


@dataclass
class SearchContext:
    since: datetime                       # only jobs posted after this matter
    queries: list[str]                    # e.g. ["software engineer intern", "data intern"]
    companies: list[Company] = field(default_factory=list)  # tracked companies (all users)
    location: str = "Singapore"
    seniority_terms: list[str] = field(default_factory=lambda: ["intern"])
    # Filled in by the programmes source: firms whose pages loaded / failed this run
    programme_ok: set[str] = field(default_factory=set)
    programme_failed: set[str] = field(default_factory=set)


# A source is just an async callable plus a name.
FetchFn = Callable[[httpx.AsyncClient, SearchContext], Awaitable[list[JobPosting]]]


@dataclass
class Source:
    name: str
    fetch: FetchFn
    experimental: bool = False
    timeout: int = 180  # seconds before the digest stops waiting for this source


async def polite_sleep(lo: float = 0.8, hi: float = 2.0) -> None:
    await asyncio.sleep(random.uniform(lo, hi))


# ---- date helpers --------------------------------------------------------

def from_ms(ms: int | float | None) -> datetime | None:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc) if ms else None


def from_s(s: int | float | None) -> datetime | None:
    return datetime.fromtimestamp(s, tz=timezone.utc) if s else None


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


_REL = re.compile(r"(\d+|an?|one)\s*\+?\s*(second|minute|min|hour|hr|day|week|month)s?\s+ago", re.I)


def parse_relative(text: str, now: datetime | None = None) -> datetime | None:
    """'3 hours ago', 'Posted 2 Days Ago', 'Posted Today', 'Just posted' -> datetime."""
    now = now or datetime.now(timezone.utc)
    t = text.lower().strip()
    if any(w in t for w in ("just now", "just posted", "today", "moments ago")):
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    m = _REL.search(t)
    if not m:
        return None
    n_raw, unit = m.group(1).lower(), m.group(2).lower()
    n = 1 if n_raw in ("a", "an", "one") else int(n_raw)
    if "+" in t[m.start():m.end()]:
        n += 1  # "30+ days ago" -> definitely old
    delta = {
        "second": timedelta(seconds=n), "minute": timedelta(minutes=n), "min": timedelta(minutes=n),
        "hour": timedelta(hours=n), "hr": timedelta(hours=n), "day": timedelta(days=n),
        "week": timedelta(weeks=n), "month": timedelta(days=30 * n),
    }[unit]
    return now - delta


def is_sg_or_remote(*texts: str | None) -> bool:
    blob = " ".join(t for t in texts if t).lower()
    return "singapore" in blob or "remote" in blob or bool(re.search(r"\bsg\b|\bapac\b|asia", blob))


def strip_html(html: str | None) -> str:
    if not html:
        return ""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    return re.sub(r"\s+", " ", text).strip()
