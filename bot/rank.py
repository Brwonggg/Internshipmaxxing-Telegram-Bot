"""Score jobs against the user's profile, and summarize resumes (OpenAI, cheaper model)."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from .config import settings
from .llm import client, model_kwargs
from .models import JobPosting, Prefs

log = logging.getLogger(__name__)


RANK_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "tech_aligned": {"type": "boolean"},
                    "first_year_ok": {"type": "boolean"},
                    "score": {"type": "integer"},
                    "role_label": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["i", "tech_aligned", "first_year_ok", "score", "role_label", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

RANK_SYSTEM = """You rank job postings for one job seeker.
For each posting return:
- tech_aligned: true for technical roles: software engineering (backend, frontend, full-stack, mobile, infra, platform, security, embedded, QA/test automation), machine learning / AI engineering or research, data science, data engineering, and data/business analytics roles that involve real SQL/Python work or sit in a tech or product team. false for operations, program/project management, supply chain, sales, consulting, IT helpdesk, finance/trading, and other non-technical roles, and for 'analyst' roles that are mostly Excel reporting or admin.
- first_year_ok: true only if a first-year undergraduate could realistically get this role: it targets first/second-year students, or says it is open to all years of study, and it does not ask for penultimate/final-year students, graduation by 2027-2028, prior internships, or a graduate degree. When the posting says nothing about year of study, answer false.
- score: 0-100 fit. Weigh seniority fit most (a student applying for internships cannot apply to roles needing years of experience), then role type, then skills overlap with the resume.
- role_label: short label like "SWE Intern – Backend", "ML Intern", "Data Analyst Intern", "Full-stack New Grad".
- reason: as short as possible, max 10 words: the main pro, then "; ⚠️ " and the red flag only if there is one. Examples: "Backend + Python fit; ⚠️ may need clearance", "Direct LLM fit; ⚠️ PhD preferred", "Strong React fit".
The seeker is based in Singapore: remote roles limited to other countries (e.g. "US only", "must be in EU") get a low score and a red flag.
The seeker's own note overrides the resume where they conflict.
Timing: today's date is given. A posting whose internship period has already started or ended gets score 0. If the seeker's note asks for a term that has already passed (e.g. "summer 2026" when it is now late 2026), treat it as wanting the next upcoming term and do not flag a timing mismatch for that."""

BATCH = 40


def _profile(prefs: Prefs) -> str:
    parts = [
        f"Today's date: {datetime.now(settings.tz):%d %b %Y}",
        f"Wants seniority: {', '.join(prefs.seniority)}",
        f"Role types: {', '.join(prefs.role_types)}",
        f"Locations: {', '.join(prefs.locations)}",
    ]
    if prefs.note:
        parts.append(f"Seeker's note (highest priority): {prefs.note}")
    if prefs.resume_summary:
        parts.append(f"Resume summary: {prefs.resume_summary}")
    return "\n".join(parts)


async def rank_jobs(jobs: list[JobPosting], prefs: Prefs) -> list[JobPosting]:
    """Fill aligned/score/role_label/reason on each job (in place) and return them sorted best-first."""
    profile = _profile(prefs)
    for start in range(0, len(jobs), BATCH):
        chunk = jobs[start:start + BATCH]
        listing = "\n".join(
            f"[{i}] {j.title} | {j.company} | {j.location} | {j.description[:300]}" for i, j in enumerate(chunk)
        )
        try:
            resp = await client().chat.completions.create(
                **model_kwargs(settings.rank_model, 16000),
                response_format={"type": "json_schema",
                                 "json_schema": {"name": "job_ranking", "strict": True, "schema": RANK_SCHEMA}},
                messages=[
                    {"role": "system", "content": RANK_SYSTEM},
                    {"role": "user", "content": f"SEEKER PROFILE\n{profile}\n\nPOSTINGS\n{listing}"},
                ],
            )
            msg = resp.choices[0].message
            if msg.refusal or not msg.content:
                raise RuntimeError(f"ranking returned no result ({msg.refusal or resp.choices[0].finish_reason})")
            text = msg.content
            for r in json.loads(text)["results"]:
                if 0 <= r["i"] < len(chunk):
                    j = chunk[r["i"]]
                    j.aligned = bool(r["tech_aligned"])
                    j.first_year_ok = bool(r["first_year_ok"])
                    j.score, j.role_label, j.reason = max(0, min(100, r["score"])), r["role_label"], r["reason"]
        except Exception as e:  # noqa: BLE001 - digest still goes out unranked
            log.warning("ranking failed, falling back to recency: %s", e)
            for j in chunk:
                j.score = j.score or 50
                j.role_label = j.role_label or j.title
    return sorted(jobs, key=lambda j: (j.score, j.posted_at.timestamp() if j.posted_at else 0), reverse=True)


PROGRAMME_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "eligible": {"type": "boolean"},
                    "sg_or_virtual": {"type": "boolean"},
                    "deadline": {"type": "string"},
                    "rolling": {"type": "boolean"},
                    "score": {"type": "integer"},
                    "role_label": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["i", "eligible", "sg_or_virtual", "deadline", "rolling", "score", "role_label", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

PROGRAMME_SYSTEM = """You screen early-career opportunities for a first-year undergraduate in Singapore who wants something for Summer 2027 (or any time from now until Aug 2027).
In scope: insight days/weeks, discovery programmes, spring weeks, open days, first/second-year programmes, and internships a first-year could realistically get, in any field the student might use: software, data/AI, quant trading and research, banking, consulting, and similar.
For each posting return:
- eligible: true if a first- or second-year undergraduate can apply. It is true for programmes aimed at first/second-years or "students not yet eligible for internships", and for internships open to all years of study. It is false for anything that requires penultimate/final-year standing, graduation by 2027-2028, a graduate/PhD degree, prior internships or full-time experience, for graduate schemes, and for non-programme staff jobs (e.g. "Programmes Executive"). When an internship says nothing about year of study, use judgement: big quant firms' regular internships target penultimate-year students, so those are false unless the posting says otherwise.
- sg_or_virtual: true if it runs in Singapore or virtually/online and accepts students from Singapore universities. In-person programmes elsewhere (Hong Kong, London, New York, Sydney) are false.
- deadline: the application deadline as YYYY-MM-DD if the posting states one, otherwise "".
- rolling: true if applications are reviewed on a rolling basis.
- score: 0-100, how useful this is for this student: tech, AI and quant programmes highest, then banking, consulting and others.
- role_label: short name, e.g. "FTTP (first-year trading programme)", "Discovery Programme – Quant Trading", "SWE Intern (open to all years)".
- reason: as short as possible, max 10 words, e.g. "First-year quant insight; 3 days in office".
The student's own note is given; read past dates in it as the next upcoming term."""


async def classify_programmes(jobs: list[JobPosting], prefs: Prefs) -> list[tuple[JobPosting, bool, bool]]:
    """Classify early-years candidates. Returns (job, eligible_and_sg_or_virtual, rolling) for each job
    that got a result; fills score/role_label/reason/deadline on the job. Jobs without a result
    (the call failed) are left out so they are tried again next run."""
    profile = _profile(prefs)
    out: list[tuple[JobPosting, bool, bool]] = []
    for start in range(0, len(jobs), BATCH):
        chunk = jobs[start:start + BATCH]
        listing = "\n".join(
            f"[{i}] {j.title} | {j.company} | {j.location} | deadline: {j.deadline or '?'} | {j.description[:1500]}"
            for i, j in enumerate(chunk))
        try:
            resp = await client().chat.completions.create(
                **model_kwargs(settings.rank_model, 16000),
                response_format={"type": "json_schema",
                                 "json_schema": {"name": "programmes", "strict": True, "schema": PROGRAMME_SCHEMA}},
                messages=[
                    {"role": "system", "content": PROGRAMME_SYSTEM},
                    {"role": "user", "content": f"STUDENT\n{profile}\n\nPOSTINGS\n{listing}"},
                ],
            )
            msg = resp.choices[0].message
            if msg.refusal or not msg.content:
                raise RuntimeError(f"programme check returned no result ({msg.refusal or resp.choices[0].finish_reason})")
            for r in json.loads(msg.content)["results"]:
                if not 0 <= r["i"] < len(chunk):
                    continue
                j = chunk[r["i"]]
                j.score, j.role_label, j.reason = max(0, min(100, r["score"])), r["role_label"], r["reason"]
                if not j.deadline and re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["deadline"] or ""):
                    j.deadline = r["deadline"]
                out.append((j, bool(r["eligible"] and r["sg_or_virtual"]), bool(r["rolling"])))
        except Exception as e:  # noqa: BLE001 - try these again tomorrow
            log.warning("programme check failed: %s", e)
    return out


async def summarize_resume(text: str) -> str:
    resp = await client().chat.completions.create(
        **model_kwargs(settings.rank_model, 4000),
        messages=[{"role": "user", "content": (
            "Summarize this resume in under 120 words for a job-matching system: education (school, degree, "
            "graduation date), skills/languages/frameworks, notable projects/experience, and level. "
            "Plain text, no preamble.\n\n" + text[:30000])}],
    )
    return (resp.choices[0].message.content or "").strip()
