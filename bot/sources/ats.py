"""Company applicant-tracking-system boards: public JSON APIs with exact posting dates."""
from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import urlparse

import httpx

from ..models import JobPosting
from .base import (Company, SearchContext, from_ms, is_sg_or_remote, parse_iso, parse_relative,
                   strip_html)

log = logging.getLogger(__name__)


# ---- Greenhouse ------------------------------------------------------------

def parse_greenhouse(data: dict, company: str, token: str) -> list[JobPosting]:
    out = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        posted = parse_iso(j.get("first_published")) or parse_iso(j.get("updated_at"))
        out.append(JobPosting(
            source="greenhouse", external_id=str(j["id"]), company=company, title=j.get("title", ""),
            location=loc, url=j.get("absolute_url", ""), apply_url=j.get("absolute_url"),
            posted_at=posted, remote="remote" in loc.lower(),
            description=strip_html(j.get("content"))[:1500],
        ))
    return out


async def fetch_greenhouse(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{c.slug}/jobs", params={"content": "true"})
    r.raise_for_status()
    return parse_greenhouse(r.json(), c.name, c.slug or "")


# ---- Lever -----------------------------------------------------------------

def parse_lever(data: list, company: str) -> list[JobPosting]:
    out = []
    for j in data:
        cats = j.get("categories") or {}
        loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
        out.append(JobPosting(
            source="lever", external_id=j["id"], company=company, title=j.get("text", ""),
            location=loc, url=j.get("hostedUrl", ""), apply_url=j.get("applyUrl"),
            posted_at=from_ms(j.get("createdAt")),
            remote=(j.get("workplaceType") == "remote") or "remote" in loc.lower(),
            description=(j.get("descriptionPlain") or "")[:1500],
        ))
    return out


async def fetch_lever(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    r = await client.get(f"https://api.lever.co/v0/postings/{c.slug}", params={"mode": "json"})
    r.raise_for_status()
    return parse_lever(r.json(), c.name)


# ---- Ashby -----------------------------------------------------------------

def parse_ashby(data: dict, company: str) -> list[JobPosting]:
    out = []
    for j in data.get("jobs", []):
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        loc = " / ".join(l for l in locs if l)
        out.append(JobPosting(
            source="ashby", external_id=j.get("id", ""), company=company, title=j.get("title", ""),
            location=loc, url=j.get("jobUrl", ""), apply_url=j.get("applyUrl") or j.get("jobUrl"),
            posted_at=parse_iso(j.get("publishedAt")),
            remote=(j.get("workplaceType") or "").lower() == "remote" or "remote" in loc.lower(),
            description=(j.get("descriptionPlain") or "")[:1500],
        ))
    return out


async def fetch_ashby(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{c.slug}")
    r.raise_for_status()
    return parse_ashby(r.json(), c.name)


# ---- SmartRecruiters -------------------------------------------------------

def parse_smartrecruiters(data: dict, company: str, slug: str) -> list[JobPosting]:
    out = []
    for j in data.get("content", []):
        loc_d = j.get("location") or {}
        loc = ", ".join(x for x in (loc_d.get("city"), loc_d.get("country")) if x)
        url = f"https://jobs.smartrecruiters.com/{slug}/{j['id']}"
        out.append(JobPosting(
            source="smartrecruiters", external_id=str(j["id"]), company=company, title=j.get("name", ""),
            location=loc, url=url, apply_url=url, posted_at=parse_iso(j.get("releasedDate")),
            remote=bool(loc_d.get("remote")),
        ))
    return out


async def fetch_smartrecruiters(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    out: list[JobPosting] = []
    for offset in range(0, 1000, 100):  # big employers (e.g. Grab) list several hundred roles
        r = await client.get(f"https://api.smartrecruiters.com/v1/companies/{c.slug}/postings",
                             params={"limit": 100, "offset": offset})
        r.raise_for_status()
        data = r.json()
        out.extend(parse_smartrecruiters(data, c.name, c.slug or ""))
        if offset + 100 >= data.get("totalFound", 0):
            break
    return out


# ---- Workable --------------------------------------------------------------

def parse_workable(data: dict, company: str) -> list[JobPosting]:
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    out = []
    for j in data.get("jobs", []):
        locs = j.get("locations") or [{"city": j.get("city"), "country": j.get("country")}]
        loc = " / ".join(", ".join(x for x in (l.get("city"), l.get("country")) if x) for l in locs)
        day = parse_iso(j.get("published_on") or j.get("created_at"))
        # Workable gives only a date; a job dated today/yesterday counts as posted at the end of that day.
        posted = min(now, day + timedelta(hours=23, minutes=59)) if day else None
        out.append(JobPosting(
            source="workable", external_id=j.get("shortcode", ""), company=company, title=j.get("title", ""),
            location=loc, url=j.get("url") or j.get("shortlink", ""), apply_url=j.get("application_url"),
            posted_at=posted, remote=bool(j.get("telecommuting")),
            description=f"{j.get('department', '')} {j.get('employment_type', '')}".strip(),
        ))
    return out


async def fetch_workable(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    r = await client.get(f"https://apply.workable.com/api/v1/widget/accounts/{c.slug}")
    r.raise_for_status()
    return parse_workable(r.json(), c.name)


# ---- Workday ---------------------------------------------------------------
# slug = the "cxs" API base, e.g. https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External

def workday_api_from_url(url: str) -> str | None:
    """https://acme.wd3.myworkdayjobs.com/en-US/External -> cxs API base."""
    p = urlparse(url)
    if "myworkdayjobs.com" not in p.netloc:
        return None
    tenant = p.netloc.split(".")[0]
    parts = [x for x in p.path.split("/") if x and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)]
    if not parts:
        return None
    return f"https://{p.netloc}/wday/cxs/{tenant}/{parts[0]}"


def parse_workday(data: dict, company: str, base: str) -> list[JobPosting]:
    site_root = base.replace("/wday/cxs/", "/").rsplit("/", 2)[0]
    site = base.rstrip("/").rsplit("/", 1)[-1]
    out = []
    for j in data.get("jobPostings", []):
        path = j.get("externalPath", "")
        url = f"{site_root}/{site}{path}" if path else site_root
        out.append(JobPosting(
            source="workday", external_id=path or j.get("title", ""), company=company,
            title=j.get("title", ""), location=j.get("locationsText", ""), url=url, apply_url=url,
            posted_at=parse_relative(j.get("postedOn", "")),
            remote="remote" in (j.get("locationsText") or "").lower(),
        ))
    return out


async def fetch_workday(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    base = c.slug or ""
    r = await client.post(f"{base}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "intern"})
    r.raise_for_status()
    return parse_workday(r.json(), c.name, base)


# ---- Amazon (own careers API) ---------------------------------------------

def parse_amazon(data: dict) -> list[JobPosting]:
    from datetime import datetime, timezone
    out = []
    for j in data.get("jobs", []):
        posted = None
        try:
            posted = datetime.strptime(j.get("posted_date", ""), "%B %d, %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        url = "https://www.amazon.jobs" + j.get("job_path", "")
        out.append(JobPosting(
            source="amazon", external_id=str(j.get("id_icims") or j.get("id")), company="Amazon",
            title=j.get("title", ""), location=j.get("normalized_location") or j.get("location", ""),
            url=url, apply_url=url, posted_at=posted,
            description=strip_html(j.get("basic_qualifications"))[:800],
        ))
    return out


async def fetch_amazon(client: httpx.AsyncClient, c: Company) -> list[JobPosting]:
    r = await client.get("https://www.amazon.jobs/en/search.json", params={
        "base_query": "intern", "loc_query": "Singapore", "sort": "recent", "result_limit": 50})
    r.raise_for_status()
    jobs = parse_amazon(r.json())
    # amazon.jobs only gives a date (no time). A job dated today/yesterday is treated as posted
    # at the end of that day so the 24h window doesn't drop it unfairly.
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    for j in jobs:
        if j.posted_at:
            j.posted_at = min(now, j.posted_at + timedelta(hours=23, minutes=59))
    return jobs


BOARD_FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workday": fetch_workday,
    "workable": fetch_workable,
    "amazon": fetch_amazon,
}


async def fetch_company_boards(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    """Fetch every tracked company that has a direct board. Failures for one company don't stop others."""
    sem = asyncio.Semaphore(6)

    async def one(c: Company) -> list[JobPosting]:
        fn = BOARD_FETCHERS.get(c.ats or "")
        if not fn:
            return []
        async with sem:
            try:
                jobs = await fn(client, c)
            except Exception as e:  # noqa: BLE001
                log.warning("board %s (%s/%s) failed: %s", c.name, c.ats, c.slug, e)
                return []
        return [j for j in jobs if is_sg_or_remote(j.location, j.title) or j.remote]

    results = await asyncio.gather(*(one(c) for c in ctx.companies))
    return [j for batch in results for j in batch]


# ---- Resolver: find a company's board from its name -----------------------

def slug_candidates(name: str, hint: str | None = None) -> list[str]:
    base = re.sub(r"[^a-z0-9 ]+", "", name.lower()).strip()
    cands = [hint] if hint else []
    cands += [base.replace(" ", ""), base.replace(" ", "-")]
    seen, out = set(), []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


async def resolve_board(client: httpx.AsyncClient, name: str, hint: str | None = None,
                        careers_url: str | None = None) -> tuple[str, str]:
    """Return (ats, slug). Probes Greenhouse, Lever, Ashby, SmartRecruiters, Workable; falls back to ('linkedin', name) when no public board is found."""
    if careers_url:
        wd = workday_api_from_url(careers_url)
        if wd:
            return "workday", wd
        host = urlparse(careers_url).netloc + urlparse(careers_url).path
        for ats, pat in (("greenhouse", r"greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)"),
                         ("lever", r"lever\.co/([\w-]+)"), ("ashby", r"ashbyhq\.com/([\w-]+)"),
                         ("smartrecruiters", r"smartrecruiters\.com/([\w-]+)"),
                         ("workable", r"apply\.workable\.com/([\w-]+)")):
            m = re.search(pat, careers_url) or re.search(pat, host)
            if m:
                return ats, m.group(1)

    async def ok(url: str, check) -> bool:
        try:
            r = await client.get(url)
            return r.status_code == 200 and check(r.json())
        except Exception:  # noqa: BLE001
            return False

    for slug in slug_candidates(name, hint):
        if await ok(f"https://boards-api.greenhouse.io/v1/boards/{slug}", lambda d: "name" in d):
            return "greenhouse", slug
        if await ok(f"https://api.lever.co/v0/postings/{slug}?limit=1&mode=json", lambda d: isinstance(d, list) and d):
            return "lever", slug
        if await ok(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", lambda d: "jobs" in d):
            return "ashby", slug
        if await ok(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1",
                    lambda d: d.get("totalFound", 0) > 0):
            return "smartrecruiters", slug
        # Workable answers for any name, so only accept accounts that actually list jobs.
        if await ok(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", lambda d: bool(d.get("jobs"))):
            return "workable", slug
    return "linkedin", name
