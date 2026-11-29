"""Cheap keyword filters applied before the AI model ranks anything."""
from __future__ import annotations

import re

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


def passes(job: JobPosting, prefs: Prefs) -> bool:
    return location_ok(job, prefs) and seniority_ok(job, prefs) and role_ok(job, prefs)
