"""Job boards searched by keyword (any company)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import JobPosting, norm_company
from .base import (SearchContext, from_ms, from_s, is_sg_or_remote, parse_iso, parse_relative,
                   polite_sleep, strip_html)

log = logging.getLogger(__name__)


# ---- LinkedIn (logged-out guest endpoint; never uses your account) --------

LINKEDIN_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"


def parse_linkedin(html: str, now: datetime | None = None) -> list[JobPosting]:
    now = now or datetime.now(timezone.utc)
    tree = HTMLParser(html)
    out = []
    for card in tree.css("li"):
        base = card.css_first("div.base-card, div.base-search-card")
        title_n = card.css_first(".base-search-card__title")
        if not base or not title_n:
            continue
        urn = base.attributes.get("data-entity-urn", "")
        job_id = urn.rsplit(":", 1)[-1] if urn else ""
        link_n = card.css_first("a.base-card__full-link") or card.css_first("a")
        url = (link_n.attributes.get("href") or "").split("?")[0] if link_n else ""
        company_n = card.css_first(".base-search-card__subtitle")
        loc_n = card.css_first(".job-search-card__location")
        time_n = card.css_first("time")
        posted = None
        if time_n:
            posted = parse_relative(time_n.text(strip=True), now)
            if posted is None and time_n.attributes.get("datetime"):
                d = parse_iso(time_n.attributes["datetime"])
                posted = min(now, d + timedelta(hours=23, minutes=59)) if d else None
        loc = loc_n.text(strip=True) if loc_n else ""
        out.append(JobPosting(
            source="linkedin", external_id=job_id or url, company=company_n.text(strip=True) if company_n else "",
            title=title_n.text(strip=True), location=loc, url=url, posted_at=posted,
            remote="remote" in loc.lower(),
        ))
    return out


LINKEDIN_BUDGET = 780        # seconds; whatever is gathered by then is kept
LINKEDIN_BACKOFF = (30, 60, 90)  # waits after LinkedIn says "too many requests"


async def _linkedin_page(client: httpx.AsyncClient, params: dict, deadline: float) -> list[JobPosting] | None:
    """One results page. Waits and retries when rate-limited; None if it never got through."""
    for wait in (0, *LINKEDIN_BACKOFF):
        if wait:
            if time.monotonic() + wait > deadline:
                return None
            log.info("LinkedIn rate-limited; waiting %ss", wait)
            await asyncio.sleep(wait)
        r = await client.get(LINKEDIN_URL, params=params)
        if r.status_code in (429, 999):
            continue
        if r.status_code != 200 or not r.text.strip():
            return []
        return parse_linkedin(r.text)
    return None


async def fetch_linkedin(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    deadline = time.monotonic() + LINKEDIN_BUDGET
    hours = max(24, int((datetime.now(timezone.utc) - ctx.since).total_seconds() // 3600) + 1)
    base = {"location": ctx.location, "f_TPR": f"r{hours * 3600}", "sortBy": "DD"}
    term = ctx.seniority_terms[0] if ctx.seniority_terms else "intern"
    # 1) Tracked companies without a public job board come first, so LinkedIn's rate limit
    #    can't crowd them out. One page each.
    queries: list[tuple[str, dict, int]] = [
        (f'"{c.slug or c.name}" {term}'.strip(), {}, 1) for c in ctx.companies if c.ats in (None, "linkedin")]
    # 2) General searches (any company), then remote roles.
    queries += [(q, {}, 2) for q in ctx.queries]
    queries += [(f"{q} remote", {"f_WT": "2", "location": "Worldwide"}, 1) for q in ctx.queries[:1]]

    out: list[JobPosting] = []
    skipped = 0
    for q, extra, pages in queries:
        start = 0
        for _ in range(pages):
            page = await _linkedin_page(client, {**base, **extra, "keywords": q, "start": start}, deadline)
            if page is None:
                skipped += 1
                break
            out.extend(page)
            await polite_sleep(4, 7)
            if len(page) < 10:
                break
            start += len(page)
        if time.monotonic() > deadline:
            skipped += len(queries) - queries.index((q, extra, pages)) - 1
            break
    if skipped and not out:
        raise RuntimeError("LinkedIn rate-limited the guest search (HTTP 429)")
    if skipped:
        log.warning("LinkedIn: %d searches skipped (rate limit/time budget); kept %d results", skipped, len(out))
    return out


# ---- MyCareersFuture (Singapore government portal, public JSON) -----------

def parse_mcf(data: dict) -> list[JobPosting]:
    out = []
    for j in data.get("results", []):
        meta = j.get("metadata") or {}
        company = (j.get("postedCompany") or {}).get("name", "")
        posted = parse_iso(meta.get("createdAt"))
        if posted is None and meta.get("newPostingDate"):
            d = parse_iso(meta["newPostingDate"])
            posted = min(datetime.now(timezone.utc), d + timedelta(hours=23, minutes=59)) if d else None
        url = meta.get("jobDetailsUrl") or f"https://www.mycareersfuture.gov.sg/job/{j.get('uuid', '')}"
        emp = ", ".join(e.get("employmentType", "") for e in j.get("employmentTypes") or [])
        out.append(JobPosting(
            source="mycareersfuture", external_id=j.get("uuid", ""), company=company.title() if company.isupper() else company,
            title=j.get("title", ""), location="Singapore", url=url, posted_at=posted,
            description=f"{emp}. " + strip_html(j.get("description"))[:1200],
        ))
    return out


async def fetch_mcf(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    out: list[JobPosting] = []
    # MCF's search is phrase-like and narrow, so also search the bare seniority word ("intern").
    broad = {q.split()[-1] for q in ctx.queries if q.split()}
    for q in list(ctx.queries) + sorted(broad - set(ctx.queries)):
        r = await client.get("https://api.mycareersfuture.gov.sg/v2/jobs",
                             params={"search": q, "limit": 100, "page": 0, "sortBy": "new_posting_date"})
        r.raise_for_status()
        out.extend(parse_mcf(r.json()))
        await polite_sleep(0.3, 0.8)
    return out


# ---- JobStreet SG ----------------------------------------------------------

def parse_jobstreet(data: dict) -> list[JobPosting]:
    out = []
    for j in data.get("data", []):
        jid = str(j.get("id", ""))
        locs = ", ".join(l.get("label", "") for l in j.get("locations") or []) or j.get("location", "")
        url = f"https://sg.jobstreet.com/job/{jid}"
        out.append(JobPosting(
            source="jobstreet", external_id=jid, title=j.get("title", ""),
            company=(j.get("advertiser") or {}).get("description", "") or j.get("companyName", ""),
            location=locs or "Singapore", url=url, posted_at=parse_iso(j.get("listingDate")),
            description=j.get("teaser", "") or "",
        ))
    return out


async def fetch_jobstreet(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    out: list[JobPosting] = []
    for q in ctx.queries:
        r = await client.get("https://sg.jobstreet.com/api/jobsearch/v5/search", params={
            "siteKey": "SG-Main", "keywords": q, "daterange": 3, "pageSize": 50, "page": 1, "sortmode": "ListedDate"})
        r.raise_for_status()
        out.extend(parse_jobstreet(r.json()))
        await polite_sleep()
    return out


# ---- Indeed SG (often blocked by bot protection; best effort) -------------

_MOSAIC = re.compile(r'window\.mosaic\.providerData\["mosaic-provider-jobcards"\]\s*=\s*(\{.*?\});', re.S)


def parse_indeed(html: str) -> list[JobPosting]:
    m = _MOSAIC.search(html)
    if not m:
        return []
    data = json.loads(m.group(1))
    results = (((data.get("metaData") or {}).get("mosaicProviderJobCardsModel") or {}).get("results")) or []
    out = []
    for j in results:
        key = j.get("jobkey", "")
        url = f"https://sg.indeed.com/viewjob?jk={key}"
        out.append(JobPosting(
            source="indeed", external_id=key, company=j.get("company", ""), title=j.get("title") or j.get("displayTitle", ""),
            location=j.get("formattedLocation", ""), url=url, posted_at=from_ms(j.get("pubDate")),
            remote=bool(j.get("remoteLocation")), description=strip_html(j.get("snippet"))[:600],
        ))
    return out


async def fetch_indeed(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    out: list[JobPosting] = []
    for q in ctx.queries:
        r = await client.get("https://sg.indeed.com/jobs", params={"q": q, "l": "Singapore", "fromage": 1, "sort": "date"})
        if r.status_code == 403:
            raise RuntimeError("Indeed blocked the request (bot protection)")
        r.raise_for_status()
        out.extend(parse_indeed(r.text))
        await polite_sleep(2, 4)
    return out


# ---- Next.js boards (NodeFlair, Glints): walk the page's embedded JSON ----

_DATE_KEYS = ("createdAt", "created_at", "publishedAt", "published_at", "postedAt", "posted_at",
              "datePosted", "updatedAt", "activated_at", "date")
_TITLE_KEYS = ("title", "jobTitle", "position", "name")


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def parse_next_data(html: str, source: str, url_fn) -> list[JobPosting]:
    """Find job-like objects (title + date + company) inside __NEXT_DATA__ / JSON-LD."""
    tree = HTMLParser(html)
    blobs = []
    for n in tree.css('script#__NEXT_DATA__, script[type="application/ld+json"]'):
        try:
            blobs.append(json.loads(n.text()))
        except json.JSONDecodeError:
            continue
    out, seen = [], set()
    for blob in blobs:
        for d in _walk(blob):
            title = next((d[k] for k in _TITLE_KEYS if isinstance(d.get(k), str)), None)
            date = next((d[k] for k in _DATE_KEYS if isinstance(d.get(k), (str, int, float))), None)
            comp = d.get("company") or d.get("hiringOrganization") or d.get("companyName")
            if isinstance(comp, dict):
                comp = comp.get("name")
            if not (title and date and isinstance(comp, str)):
                continue
            posted = from_ms(date) if isinstance(date, (int, float)) and date > 1e11 else (
                from_s(date) if isinstance(date, (int, float)) else parse_iso(date))
            jid = str(d.get("id") or d.get("slug") or d.get("identifier") or title)
            if jid in seen:
                continue
            seen.add(jid)
            loc = d.get("location") or d.get("city") or "Singapore"
            if isinstance(loc, dict):
                loc = loc.get("name") or loc.get("formattedName") or "Singapore"
            out.append(JobPosting(source=source, external_id=jid, company=comp, title=title,
                                  location=str(loc), url=url_fn(d), posted_at=posted,
                                  remote="remote" in str(d).lower()[:2000]))
    return out


async def fetch_nodeflair(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    out: list[JobPosting] = []
    for q in ctx.queries:
        r = await client.get("https://nodeflair.com/jobs", params={"query": q, "sort_by": "time", "countries[]": "Singapore"})
        r.raise_for_status()
        out.extend(parse_next_data(r.text, "nodeflair", lambda d: f"https://nodeflair.com/jobs/{d.get('slug') or d.get('id')}"))
        await polite_sleep()
    return out


async def fetch_glints(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    out: list[JobPosting] = []
    for q in ctx.queries:
        r = await client.get("https://glints.com/sg/opportunities/jobs/explore",
                             params={"keyword": q, "country": "SG", "sortBy": "LATEST"})
        r.raise_for_status()
        out.extend(parse_next_data(r.text, "glints", lambda d: f"https://glints.com/sg/opportunities/jobs/{d.get('id')}"))
        await polite_sleep()
    return out


# ---- SimplifyJobs internship list (GitHub) --------------------------------

def parse_simplify(data: list) -> list[JobPosting]:
    out = []
    for j in data:
        if not j.get("active", True) or not j.get("is_visible", True):
            continue
        locs = j.get("locations") or []
        loc = " / ".join(locs)
        if not is_sg_or_remote(loc):
            continue
        out.append(JobPosting(
            source="simplify", external_id=str(j.get("id", j.get("url"))), company=j.get("company_name", ""),
            title=j.get("title", ""), location=loc, url=j.get("url", ""), apply_url=j.get("url"),
            posted_at=from_s(j.get("date_posted")), remote="remote" in loc.lower(),
        ))
    return out


async def fetch_simplify(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    year = datetime.now(timezone.utc).year
    last_err = None
    for season in (f"Summer{year + 1}-Internships", f"Summer{year}-Internships"):
        url = f"https://raw.githubusercontent.com/SimplifyJobs/{season}/dev/.github/scripts/listings.json"
        r = await client.get(url)
        if r.status_code == 200:
            return parse_simplify(r.json())
        last_err = r.status_code
    raise RuntimeError(f"Simplify listings not found (HTTP {last_err})")


# ---- Hacker News "Who is hiring?" -----------------------------------------

def parse_hn_comment(hit: dict) -> JobPosting | None:
    text = strip_html(hit.get("comment_text"))
    head = text.split(" | ")
    if len(head) < 2:
        return None
    low = text.lower()
    if not re.search(r"\bintern(ship)?s?\b", low) or not is_sg_or_remote(text[:400]):
        return None
    company = head[0].strip()[:80]
    title = next((h for h in head[1:4] if re.search(r"intern|engineer|developer|scientist", h, re.I)), head[1])
    url = f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
    return JobPosting(source="hn", external_id=str(hit.get("objectID")), company=company, title=title.strip()[:120],
                      location="Remote" if "remote" in text[:400].lower() else "Singapore", url=url,
                      posted_at=from_s(hit.get("created_at_i")), remote="remote" in text[:400].lower(),
                      description=text[:1200])


async def fetch_hn(client: httpx.AsyncClient, ctx: SearchContext) -> list[JobPosting]:
    r = await client.get("https://hn.algolia.com/api/v1/search_by_date",
                         params={"tags": "story,author_whoishiring", "query": "who is hiring", "hitsPerPage": 1})
    r.raise_for_status()
    hits = r.json().get("hits", [])
    if not hits:
        return []
    story = hits[0]["objectID"]
    since = int(ctx.since.timestamp())
    r = await client.get("https://hn.algolia.com/api/v1/search_by_date", params={
        "tags": f"comment,story_{story}", "numericFilters": f"created_at_i>{since}", "hitsPerPage": 500})
    r.raise_for_status()
    return [j for j in (parse_hn_comment(h) for h in r.json().get("hits", [])) if j]


def company_matches(job_company: str, tracked_norms: set[str]) -> bool:
    n = norm_company(job_company)
    if not n:
        return False
    return n in tracked_norms or any(len(t) >= 4 and (n.startswith(t) or t.startswith(n) and len(n) >= 4)
                                     for t in tracked_norms)
