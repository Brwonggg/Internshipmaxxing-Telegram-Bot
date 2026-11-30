"""First/second-year programmes: insight days, discovery programmes, spring weeks, and internships
open to early-year students.

Two parts:
  * a curated firm list (data/programmes_seed.yaml) whose careers boards are read in full every day,
    ignoring posting dates, because programmes stay open for weeks
  * keyword searches on MyCareersFuture and LinkedIn over the last 30 days
Every posting returned here has `programme_source=True` when it came from the firm list.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
import yaml

from ..config import ROOT
from ..models import JobPosting
from .ats import fetch_greenhouse
from .base import Company, SearchContext, parse_iso, polite_sleep, strip_html
from .boards import _linkedin_page, parse_mcf

log = logging.getLogger(__name__)
SEED_FILE = ROOT / "data" / "programmes_seed.yaml"

# Words that mark an early-years programme or a student role worth classifying.
PROGRAMME_WORDS = (r"insight|discovery|discover\b|spring week|launchpad|sneak peek|first[- ]year|1st[- ]year|"
                   r"second[- ]year|freshm[ae]n|sophomore|pre[- ]penultimate|futurefocus|future focus|\bexplore\b|"
                   r"early (careers?|years?|insights?)|open day|programme|program\b|bootcamp|fellowship")
STUDENT_WORDS = r"\bintern(ship)?s?\b|\bcampus\b|student|undergrad|summer analyst|spring analyst|apprentice"
PROGRAMME_RE = re.compile(PROGRAMME_WORDS, re.I)
STUDENT_RE = re.compile(f"{PROGRAMME_WORDS}|{STUDENT_WORDS}", re.I)
# Senior, PhD-only or graduate roles are never first-year programmes.
NOT_EARLY_RE = re.compile(r"\bsenior\b|\bsr\.?\b|\blead\b|\bmanager\b|\bdirector\b|\bvp\b|\bphd\b|postdoc|"
                          r"recruit|graduate (programme|program|role|opportunity)|\bgrads?\b|new grad|experienced", re.I)
SG_OR_VIRTUAL_RE = re.compile(r"singapore|\bsg\b|virtual|online|remote", re.I)

MCF_QUERIES = ["insight programme", "first year internship", "spring week", "discovery programme"]
LINKEDIN_QUERIES = ["insight programme", "first year internship", "discovery programme"]


@dataclass
class Firm:
    name: str
    ats: str
    slug: str | None = None


def load_firms() -> list[Firm]:
    groups = yaml.safe_load(SEED_FILE.read_text()) or {}
    return [Firm(i["name"], i["ats"], i.get("slug")) for items in groups.values() for i in items or []]


def is_early_candidate(title: str) -> bool:
    """Title looks like a programme or student role, and not a senior/PhD/graduate role."""
    return bool(STUDENT_RE.search(title)) and not NOT_EARLY_RE.search(title)


def keep(j: JobPosting) -> bool:
    """Student-level posting held in Singapore or virtually. Jane Street feed entries are university
    programmes by definition, so their names (FTTP, FOCUS, Portal) skip the title check."""
    early = j.source == "janestreet" or is_early_candidate(j.title)
    return early and bool(SG_OR_VIRTUAL_RE.search(f"{j.location} {j.title}") or j.remote)


# ---- Jane Street programmes feed -------------------------------------------

JANE_STREET_FEED = "https://www.janestreet.com/jobs/programs-endpoint.json"
JANE_STREET_OFFICES = {"SGP": "Singapore", "HKG": "Hong Kong", "NYC": "New York", "LDN": "London",
                       "Sydney": "Sydney", "OFF-SITE": "Off-site"}


def parse_janestreet_programmes(data: list, now: datetime | None = None) -> list[JobPosting]:
    """One posting per programme session. Sessions whose deadline has passed are skipped;
    'designate_as_virtual' sessions count as virtual."""
    now = now or datetime.now(timezone.utc)
    out = []
    for prog in data:
        cats = [c.lower() for c in prog.get("category_filter") or []]
        if "university" not in cats:  # skip PhD-only, pre-university and social events
            continue
        for s in prog.get("sessions") or []:
            deadline = parse_iso(s.get("deadline"))
            if not s.get("apply_page") or (deadline and deadline < now):
                continue
            office = s.get("office", "")
            loc = "Virtual" if s.get("designate_as_virtual") else JANE_STREET_OFFICES.get(office, office)
            page = s["apply_page"]
            url = page if page.startswith("http") else f"https://www.janestreet.com/join-jane-street{page}/"
            out.append(JobPosting(
                source="janestreet", external_id=s.get("id", page), company="Jane Street",
                title=f"{prog['name']} ({loc}{', ' + s['dates'] if s.get('dates') else ''})", location=loc,
                url=url, apply_url=url, posted_at=None, remote=loc == "Virtual",
                description=strip_html(s.get("custom_text") or s.get("additional_info") or "")[:1200],
                deadline=deadline.date().isoformat() if deadline else "",
            ))
    return out


async def fetch_janestreet(client: httpx.AsyncClient, firm: Firm) -> list[JobPosting]:
    r = await client.get(JANE_STREET_FEED)
    r.raise_for_status()
    return parse_janestreet_programmes(r.json())


# ---- Jibe careers sites (SIG) -----------------------------------------------

def parse_jibe(data: dict, company: str) -> list[JobPosting]:
    out = []
    for item in data.get("jobs", []):
        j = item.get("data") or {}
        loc = ", ".join(x for x in (j.get("city"), j.get("country")) if x) or j.get("location_name", "")
        out.append(JobPosting(
            source="jibe", external_id=str(j.get("req_id") or j.get("slug")), company=company,
            title=j.get("title", ""), location=loc, url=j.get("apply_url", ""), apply_url=j.get("apply_url"),
            posted_at=parse_iso((j.get("posted_date") or "").replace("+0000", "+00:00")),
            remote="virtual" in (j.get("title") or "").lower() or j.get("location_type") == "REMOTE",
            description=strip_html(j.get("description"))[:1500],
        ))
    return out


async def fetch_jibe(client: httpx.AsyncClient, firm: Firm) -> list[JobPosting]:
    out: list[JobPosting] = []
    for kw in ("discovery", "insight", "intern"):
        r = await client.get(f"{firm.slug}/api/jobs", params={"keywords": kw, "limit": 100})
        r.raise_for_status()
        out.extend(parse_jibe(r.json(), firm.name))
    return out


# ---- Greenhouse boards -------------------------------------------------------

async def fetch_gh(client: httpx.AsyncClient, firm: Firm) -> list[JobPosting]:
    return await fetch_greenhouse(client, Company(firm.name, "greenhouse", firm.slug))


FETCHERS = {"janestreet": fetch_janestreet, "jibe": fetch_jibe, "greenhouse": fetch_gh}


# ---- keyword searches -------------------------------------------------------

async def search_mcf(client: httpx.AsyncClient, since: datetime) -> list[JobPosting]:
    out: list[JobPosting] = []
    for q in MCF_QUERIES:
        r = await client.get("https://api.mycareersfuture.gov.sg/v2/jobs",
                             params={"search": q, "limit": 50, "page": 0, "sortBy": "new_posting_date"})
        r.raise_for_status()
        out.extend(j for j in parse_mcf(r.json()) if j.posted_at and j.posted_at >= since)
        await polite_sleep(0.3, 0.8)
    return out


async def search_linkedin(client: httpx.AsyncClient, days: int = 30, budget: int = 120) -> list[JobPosting]:
    import time
    deadline = time.monotonic() + budget
    out: list[JobPosting] = []
    for q in LINKEDIN_QUERIES:
        page = await _linkedin_page(client, {"location": "Singapore", "f_TPR": f"r{days * 86400}", "sortBy": "DD",
                                             "keywords": q, "start": 0}, deadline)
        if page is None:
            break  # rate-limited: keep what we have
        out.extend(page)
        await polite_sleep(4, 7)
    return out


# ---- the source ---------------------------------------------------------------

async def fetch_programmes(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    """Firm list plus keyword searches. Firms that loaded fine are recorded in ctx.programme_ok
    (used to tell a closed programme from a page that failed); failures in ctx.programme_failed."""
    sem = asyncio.Semaphore(6)

    async def one(firm: Firm) -> list[JobPosting]:
        fn = FETCHERS.get(firm.ats)
        if not fn:
            return []
        async with sem:
            try:
                jobs = await fn(client, firm)
            except Exception as e:  # noqa: BLE001 - one firm's site must not stop the rest
                log.warning("programmes: %s (%s) failed: %r", firm.name, firm.ats, e)
                ctx.programme_failed.add(firm.name)
                return []
        ctx.programme_ok.add(firm.name)
        for j in jobs:
            j.company = firm.name  # one name per firm, so expiry can match rows to firms
            j.programme_source = True
        return [j for j in jobs if keep(j)]

    since = datetime.now(timezone.utc) - timedelta(days=30)

    async def searches() -> list[JobPosting]:
        out: list[JobPosting] = []
        for name, fn in (("mcf search", lambda: search_mcf(client, since)), ("linkedin search", lambda: search_linkedin(client))):
            try:
                out.extend(await fn())
            except Exception as e:  # noqa: BLE001
                log.warning("programmes: %s failed: %r", name, e)
                ctx.programme_failed.add(name)
        return [j for j in out if keep(j)]

    batches = await asyncio.gather(*(one(f) for f in load_firms()), searches())
    ctx.programme_ok -= ctx.programme_failed  # a firm listed twice (Jane Street) counts as loaded only if both worked
    return [j for b in batches for j in b]
