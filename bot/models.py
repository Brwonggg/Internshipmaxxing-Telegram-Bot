"""Core data types shared across sources, ranking and rendering."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone


@dataclass
class JobPosting:
    source: str
    external_id: str
    company: str
    title: str
    location: str
    url: str
    posted_at: datetime | None
    remote: bool = False
    apply_url: str | None = None
    description: str = ""
    # Filled in after ranking
    score: int = 0
    role_label: str = ""
    reason: str = ""
    tracked: bool = False
    startup: bool = False  # tracked company from the startup poll group
    aligned: bool = True  # strict tech-interest check from the ranker
    first_year_ok: bool = False  # ranker thinks a Year 1 student could realistically get it
    programme_source: bool = False  # came from the first-year programmes firm list
    deadline: str = ""  # application deadline as ISO date, when the source gives one
    id: int | None = None  # DB row id once stored

    @property
    def best_link(self) -> str:
        return self.apply_url or self.url

    @property
    def dedup_key(self) -> str:
        raw = f"{norm_company(self.company)}|{norm_title(self.title)}|{norm_location(self.location)}"
        return hashlib.sha1(raw.encode()).hexdigest()

    def posted_within(self, hours: int, now: datetime | None = None) -> bool:
        if self.posted_at is None:
            return False  # strict: undated jobs are dropped
        now = now or datetime.now(timezone.utc)
        posted = self.posted_at if self.posted_at.tzinfo else self.posted_at.replace(tzinfo=timezone.utc)
        return now - timedelta(hours=hours) <= posted <= now + timedelta(hours=1)


_SUFFIXES = re.compile(
    r"\b(inc|llc|ltd|pte|limited|corp|corporation|co|group|holdings|technologies|technology|singapore|sg)\b\.?"
)


def norm_company(name: str) -> str:
    s = name.lower().replace("&", "and")
    s = _SUFFIXES.sub("", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def norm_title(title: str) -> str:
    s = title.lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)  # drop "(2026)", "[Remote]" etc.
    s = re.sub(r"\b(20\d\d|summer|winter|spring|fall|autumn)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def norm_location(loc: str) -> str:
    s = loc.lower()
    if "singapore" in s or re.search(r"\bsg\b", s):
        return "singapore"
    if "remote" in s:
        return "remote"
    return re.sub(r"[^a-z]+", "", s)[:20]


def link_quality(job: JobPosting) -> int:
    """Higher = more direct apply link (company ATS > aggregator)."""
    url = job.best_link.lower()
    ats = ("greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "smartrecruiters.com",
           "careers.google.com", "metacareers.com", "amazon.jobs", "jobs.careers.microsoft.com",
           "jobs.apple.com", "jobs.bytedance.com", "lifeattiktok.com", "apply.workable.com")
    if any(a in url for a in ats):
        return 3
    if job.apply_url:
        return 2
    if "mycareersfuture" in url:
        return 1
    return 0


def dedupe(jobs: list[JobPosting]) -> list[JobPosting]:
    best: dict[str, JobPosting] = {}
    for j in jobs:
        k = j.dedup_key
        cur = best.get(k)
        if cur is None or link_quality(j) > link_quality(cur):
            if cur is not None and j.posted_at is None:
                j.posted_at = cur.posted_at
            best[k] = j
    return list(best.values())


@dataclass
class Prefs:
    seniority: list[str] = field(default_factory=lambda: ["internship"])
    role_types: list[str] = field(default_factory=lambda: ["swe", "data_ml_ai"])
    locations: list[str] = field(default_factory=lambda: ["singapore", "remote"])
    discovery_count: int = 5
    max_tracked: int = 15  # tracked-company jobs shown in the digest (rest available on request)
    digest_hour: int = 8
    note: str = ""  # free-text "what I want"; overrides resume when conflicting
    resume_summary: str = ""
    onboarded: bool = False
