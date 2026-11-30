"""Cheap keyword filters applied before the AI model ranks anything."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .models import JobPosting, Prefs

SENIORITY = {
    "internship": r"\bintern(ship)?s?\b|\btrainee\b|\bco-?op\b|industrial attachment|\bplacement\b|student",
    "new_grad": r"new grad|graduate|entry[- ]level|\bjunior\b|associate|early career|fresh",
    "junior": r"\bjunior\b|\bjr\.?\b|associate|engineer i\b|\bl3\b|early career",
    "mid": r"\bmid\b|engineer ii\b|\bsenior\b|\bsr\.?\b|\bl4\b|\bl5\b",
}
# Titles that rule a job out for intern/new-grad seekers
TOO_SENIOR = r"\bsenior\b|\bsr\.?\b|\bstaff\b|\bprincipal\b|\blead\b|\bmanager\b|\bdirector\b|\bhead of\b|\bvp\b"

ROLE_TYPES = {
    "swe": r"software|engineer|developer|backend|back-end|frontend|front-end|full[- ]?stack|mobile|\bios\b|"
           r"android|devops|\bsre\b|infrastructure|platform|security|cloud|\bqa\b|test|embedded|systems",
    "data_ml_ai": r"\bdata\b|machine learning|\bml\b|\bai\b|artificial intelligence|analytics|analyst|"
                  r"scientist|research|\bnlp\b|computer vision|\bllm\b|deep learning",
    "product": r"product manag|\bpm\b|product analyst",
    "design": r"design|\bux\b|\bui\b",
}

# Clearly non-tech roles that slip through broad words like "research", "analyst" or "cloud"
NON_TECH = r"\badmin|\bhr\b|human resource|marketing|\bsales\b|accounting|finance|legal|logistics|transportation|" \
           r"trading|procurement|operations|recruit|talent|communications|business development|commissioning"
STRONG_TECH = r"software|developer|\bdata\b|machine learning|\bml\b|\bai\b|\bllm|backend|frontend|full[- ]?stack"

ROLE_QUERIES = {
    "swe": ["software engineer intern"],
    "data_ml_ai": ["data science intern", "machine learning intern"],
    "product": ["product manager intern"],
    "design": ["ux design intern"],
}
SENIORITY_WORD = {"internship": "intern", "new_grad": "graduate", "junior": "junior", "mid": ""}


def queries_for(prefs: Prefs) -> list[str]:
    """Keyword searches for job boards, built from preferences."""
    out: list[str] = []
    for rt in prefs.role_types:
        for q in ROLE_QUERIES.get(rt, []):
            for s in prefs.seniority:
                out.append(q.replace("intern", SENIORITY_WORD.get(s, "")).strip())
    seen = set()
    return [q for q in out if not (q in seen or seen.add(q))][:6]


def location_ok(job: JobPosting, prefs: Prefs) -> bool:
    loc = f"{job.location} {job.title}".lower()
    for want in prefs.locations:
        w = want.lower()
        if w == "remote" and (job.remote or "remote" in loc):
            return True
        if w == "singapore" and ("singapore" in loc or re.search(r"\bsg\b", loc)):
            return True
        if w not in ("remote", "singapore") and w in loc:
            return True
    return False


def seniority_ok(job: JobPosting, prefs: Prefs) -> bool:
    text = job.title.lower()
    if set(prefs.seniority) <= {"internship", "new_grad"} and re.search(TOO_SENIOR, text):
        return False
    pat = "|".join(SENIORITY[s] for s in prefs.seniority if s in SENIORITY)
    if not pat:
        return True
    # Boards that list only internships (Simplify) count as matching.
    return bool(re.search(pat, text)) or (job.source == "simplify" and "internship" in prefs.seniority) or (
        "internship" in prefs.seniority and "internship/attachment" in job.description.lower())


def role_ok(job: JobPosting, prefs: Prefs) -> bool:
    title = job.title.lower()
    pat = "|".join(ROLE_TYPES[r] for r in prefs.role_types if r in ROLE_TYPES)
    if pat and not re.search(pat, title):
        return False
    if re.search(NON_TECH, title) and not re.search(STRONG_TECH, title):
        return set(prefs.role_types) - {"swe", "data_ml_ai"} != set()  # only allowed if non-tech roles wanted
    return True


# Month each named term starts, for spotting terms that have already begun.
TERM_START = {"spring": 1, "jan": 1, "january": 1, "feb": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
              "may": 5, "summer": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
              "fall": 9, "autumn": 9, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
              "nov": 11, "november": 11, "dec": 12, "december": 12, "winter": 12}
_TERM_WORD = r"\b(" + "|".join(sorted(TERM_START, key=len, reverse=True)) + r")\b"


def term_passed(job: JobPosting, now: datetime | None = None) -> bool:
    """True when the title names an internship term that has already started, e.g. "Summer 2026" in Nov 2026.
    In a range like "(June - Dec 2027)" the start month is the first term word in the title."""
    now = now or datetime.now(timezone.utc)
    title = job.title.lower()
    years = [int(y) for y in re.findall(r"\b(20\d\d)\b", title)]
    if not years:
        return False
    year = min(years)
    words = re.findall(_TERM_WORD, title)
    if not words:
        return year < now.year  # "Internship Programme 2025"
    first, last = TERM_START[words[0]], TERM_START[words[-1]]
    if len(years) == 1 and first > last:
        year -= 1  # "Dec - Feb 2027" starts Dec 2026
    return (year, first) < (now.year, now.month)


def programme_candidate(job: JobPosting) -> bool:
    """Postings for the first-year programmes section: everything from the programmes source, plus
    job-board postings whose title names an early-years programme. Skips the tech-only role rules."""
    from .sources.programmes import PROGRAMME_RE, SG_OR_VIRTUAL_RE, is_early_candidate
    if term_passed(job):
        return False
    if job.programme_source or job.source in ("janestreet", "jibe"):
        return True
    return (bool(PROGRAMME_RE.search(job.title)) and is_early_candidate(job.title)
            and bool(SG_OR_VIRTUAL_RE.search(f"{job.location} {job.title}") or job.remote))


def passes(job: JobPosting, prefs: Prefs) -> bool:
    return (location_ok(job, prefs) and seniority_ok(job, prefs) and role_ok(job, prefs)
            and not term_passed(job))
