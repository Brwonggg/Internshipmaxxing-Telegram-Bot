"""SQLite storage. Everything is keyed by user_id so more users can be added later."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .models import JobPosting, Prefs, norm_company

# Poll group whose companies get their own "Startups" section in the digest.
STARTUP_GROUP = "Singapore Startups"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    prefs TEXT NOT NULL DEFAULT '{}',
    last_digest_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    norm TEXT NOT NULL UNIQUE,
    group_name TEXT,            -- poll group for curated companies, NULL for user-added
    ats TEXT,                   -- greenhouse | lever | ashby | workday | smartrecruiters | bigtech | linkedin
    slug TEXT,                  -- board token / workday site URL / bigtech key / linkedin keyword
    curated INTEGER NOT NULL DEFAULT 0,
    aliases TEXT NOT NULL DEFAULT ''  -- other names job boards use, comma-separated (e.g. Meta: Facebook)
);
CREATE TABLE IF NOT EXISTS tracked (
    user_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, company_id)
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    dedup_key TEXT NOT NULL UNIQUE,
    source TEXT, external_id TEXT, company TEXT, title TEXT, location TEXT,
    url TEXT, apply_url TEXT, posted_at TEXT, remote INTEGER, description TEXT,
    role_label TEXT, first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sent_jobs (
    user_id INTEGER NOT NULL,
    job_id INTEGER NOT NULL,
    score INTEGER, reason TEXT, sent_at TEXT NOT NULL,
    PRIMARY KEY (user_id, job_id)
);
CREATE TABLE IF NOT EXISTS polls (
    poll_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    group_name TEXT NOT NULL,
    company_ids TEXT NOT NULL,  -- JSON list aligned with poll options; last option = "none"
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_runs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS programmes (
    user_id INTEGER NOT NULL,
    dedup_key TEXT NOT NULL,
    title TEXT, company TEXT, url TEXT, source TEXT,
    role_label TEXT, reason TEXT, score INTEGER NOT NULL DEFAULT 0,
    deadline TEXT,              -- ISO date, NULL when unknown
    rolling INTEGER NOT NULL DEFAULT 0,
    from_list INTEGER NOT NULL DEFAULT 0,  -- 1 = from the curated firm list, 0 = from a keyword search
    status TEXT NOT NULL,       -- open | rejected | closed
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    missed_checks INTEGER NOT NULL DEFAULT 0,
    shown_full INTEGER NOT NULL DEFAULT 0,
    closed_at TEXT,
    PRIMARY KEY (user_id, dedup_key)
);
CREATE TABLE IF NOT EXISTS chat_history (
    user_id INTEGER PRIMARY KEY,
    messages TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DB:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(companies)")}
        if "aliases" not in cols:  # databases created before aliases existed
            self.conn.execute("ALTER TABLE companies ADD COLUMN aliases TEXT NOT NULL DEFAULT ''")
        self.conn.commit()

    # ---- users & prefs ---------------------------------------------------
    def ensure_user(self, user_id: int, chat_id: int) -> None:
        self.conn.execute(
            "INSERT INTO users(user_id, chat_id, prefs, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id",
            (user_id, chat_id, json.dumps(asdict(Prefs())), now_iso()),
        )
        self.conn.commit()

    def users(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM users"))

    def chat_id(self, user_id: int) -> int | None:
        r = self.conn.execute("SELECT chat_id FROM users WHERE user_id=?", (user_id,)).fetchone()
        return r["chat_id"] if r else None

    def get_prefs(self, user_id: int) -> Prefs:
        r = self.conn.execute("SELECT prefs FROM users WHERE user_id=?", (user_id,)).fetchone()
        data = json.loads(r["prefs"]) if r else {}
        known = Prefs.__dataclass_fields__.keys()
        return Prefs(**{k: v for k, v in data.items() if k in known})

    def save_prefs(self, user_id: int, prefs: Prefs) -> None:
        self.conn.execute("UPDATE users SET prefs=? WHERE user_id=?", (json.dumps(asdict(prefs)), user_id))
        self.conn.commit()

    def last_digest_at(self, user_id: int) -> datetime | None:
        r = self.conn.execute("SELECT last_digest_at FROM users WHERE user_id=?", (user_id,)).fetchone()
        return datetime.fromisoformat(r["last_digest_at"]) if r and r["last_digest_at"] else None

    def set_last_digest(self, user_id: int) -> None:
        self.conn.execute("UPDATE users SET last_digest_at=? WHERE user_id=?", (now_iso(), user_id))
        self.conn.commit()

    # ---- companies -------------------------------------------------------
    def upsert_company(self, name: str, ats: str | None = None, slug: str | None = None,
                       group_name: str | None = None, curated: bool = False,
                       aliases: list[str] | None = None) -> int:
        norm = norm_company(name)
        self.conn.execute(
            "INSERT INTO companies(name, norm, ats, slug, group_name, curated, aliases) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(norm) DO UPDATE SET "
            "ats=COALESCE(excluded.ats, companies.ats), slug=COALESCE(excluded.slug, companies.slug), "
            "group_name=COALESCE(excluded.group_name, companies.group_name), "
            "curated=MAX(excluded.curated, companies.curated), "
            "aliases=CASE WHEN excluded.aliases != '' THEN excluded.aliases ELSE companies.aliases END",
            (name, norm, ats, slug, group_name, int(curated), ",".join(aliases or [])),
        )
        self.conn.commit()
        return self.conn.execute("SELECT id FROM companies WHERE norm=?", (norm,)).fetchone()["id"]

    def find_company(self, name: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM companies WHERE norm=?", (norm_company(name),)).fetchone()

    def company_groups(self) -> dict[str, list[sqlite3.Row]]:
        groups: dict[str, list[sqlite3.Row]] = {}
        for r in self.conn.execute("SELECT * FROM companies WHERE curated=1 ORDER BY id"):
            groups.setdefault(r["group_name"], []).append(r)
        return groups

    def track(self, user_id: int, company_id: int) -> None:
        self.conn.execute("INSERT OR IGNORE INTO tracked VALUES (?,?)", (user_id, company_id))
        self.conn.commit()

    def untrack(self, user_id: int, company_id: int) -> None:
        self.conn.execute("DELETE FROM tracked WHERE user_id=? AND company_id=?", (user_id, company_id))
        self.conn.commit()

    def tracked_companies(self, user_id: int | None = None) -> list[sqlite3.Row]:
        if user_id is None:  # union across users (scrape once for everyone)
            q, args = "SELECT DISTINCT c.* FROM companies c JOIN tracked t ON t.company_id=c.id", ()
        else:
            q, args = "SELECT c.* FROM companies c JOIN tracked t ON t.company_id=c.id WHERE t.user_id=?", (user_id,)
        return list(self.conn.execute(q + " ORDER BY c.name", args))

    def tracked_norms(self, user_id: int, startups: bool | None = None) -> set[str]:
        """Normalized names (name, search name, aliases) used to tell if a job is from a tracked company.
        startups=True/False limits it to companies in / outside the startup poll group."""
        out: set[str] = set()
        for r in self.tracked_companies(user_id):
            if startups is not None and (r["group_name"] == STARTUP_GROUP) != startups:
                continue
            names = [r["name"], *(a for a in (r["aliases"] or "").split(",") if a)]
            if r["slug"] and r["ats"] == "linkedin":
                names.append(r["slug"])
            out |= {norm_company(n) for n in names if norm_company(n)}
        return out

    # ---- polls -----------------------------------------------------------
    def save_poll(self, poll_id: str, user_id: int, group_name: str, company_ids: list[int]) -> None:
        self.conn.execute("INSERT OR REPLACE INTO polls VALUES (?,?,?,?,?)",
                          (poll_id, user_id, group_name, json.dumps(company_ids), now_iso()))
        self.conn.commit()

    def get_poll(self, poll_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM polls WHERE poll_id=?", (poll_id,)).fetchone()

    # ---- jobs ------------------------------------------------------------
    def store_job(self, j: JobPosting) -> int:
        self.conn.execute(
            "INSERT INTO jobs(dedup_key, source, external_id, company, title, location, url, apply_url, "
            "posted_at, remote, description, role_label, first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(dedup_key) DO UPDATE SET role_label=COALESCE(NULLIF(excluded.role_label,''), jobs.role_label)",
            (j.dedup_key, j.source, j.external_id, j.company, j.title, j.location, j.url, j.apply_url,
             j.posted_at.isoformat() if j.posted_at else None, int(j.remote), j.description[:2000],
             j.role_label, now_iso()),
        )
        self.conn.commit()
        j.id = self.conn.execute("SELECT id FROM jobs WHERE dedup_key=?", (j.dedup_key,)).fetchone()["id"]
        return j.id

    def already_sent(self, user_id: int, dedup_key: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sent_jobs s JOIN jobs j ON j.id=s.job_id WHERE s.user_id=? AND j.dedup_key=?",
            (user_id, dedup_key),
        ).fetchone() is not None

    def mark_sent(self, user_id: int, j: JobPosting) -> None:
        self.conn.execute("INSERT OR IGNORE INTO sent_jobs VALUES (?,?,?,?,?)",
                          (user_id, j.id, j.score, j.reason, now_iso()))
        self.conn.commit()

    def job(self, job_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    def recent_sent(self, user_id: int, days: int = 7, limit: int = 200) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT j.*, s.score, s.reason, s.sent_at FROM sent_jobs s JOIN jobs j ON j.id=s.job_id "
            "WHERE s.user_id=? AND s.sent_at >= datetime('now', ?) ORDER BY s.sent_at DESC LIMIT ?",
            (user_id, f"-{days} days", limit)))

    # ---- first-year programmes ----------------------------------------
    def programme(self, user_id: int, dedup_key: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM programmes WHERE user_id=? AND dedup_key=?",
                                 (user_id, dedup_key)).fetchone()

    def add_programme(self, user_id: int, j: JobPosting, status: str, rolling: bool = False) -> None:
        """Record a newly classified posting. Rejected ones are kept so they aren't classified again."""
        now = now_iso()
        self.conn.execute(
            "INSERT OR REPLACE INTO programmes(user_id, dedup_key, title, company, url, source, role_label, reason, "
            "score, deadline, rolling, from_list, status, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (user_id, j.dedup_key, j.title, j.company, j.best_link, j.source, j.role_label, j.reason, j.score,
             j.deadline or None, int(rolling), int(j.programme_source), status, now, now))
        self.conn.commit()

    def programme_seen(self, user_id: int, dedup_key: str) -> None:
        self.conn.execute("UPDATE programmes SET last_seen=?, missed_checks=0 WHERE user_id=? AND dedup_key=?",
                          (now_iso(), user_id, dedup_key))
        self.conn.commit()

    def open_programmes(self, user_id: int) -> list[sqlite3.Row]:
        """Open programmes, nearest deadline first (unknown deadlines last), then best score."""
        return list(self.conn.execute(
            "SELECT * FROM programmes WHERE user_id=? AND status='open' "
            "ORDER BY deadline IS NULL, deadline, score DESC, first_seen", (user_id,)))

    def expire_programmes(self, user_id: int, today: str, ok_companies: set[str], seen: set[str],
                          search_days: int = 30) -> int:
        """Close programmes that are over. Returns how many were closed.
        - deadline before today
        - from the firm list: missed in 2 successful checks of that firm in a row
        - from a keyword search: not seen for `search_days`"""
        now = now_iso()
        closed = self.conn.execute(
            "UPDATE programmes SET status='closed', closed_at=? WHERE user_id=? AND status='open' AND deadline < ?",
            (now, user_id, today)).rowcount
        for r in self.conn.execute("SELECT dedup_key, company FROM programmes WHERE user_id=? AND status='open' "
                                   "AND from_list=1", (user_id,)).fetchall():
            if r["dedup_key"] in seen or r["company"] not in ok_companies:
                continue  # still listed, or the firm's page failed this time
            self.conn.execute("UPDATE programmes SET missed_checks=missed_checks+1 WHERE user_id=? AND dedup_key=?",
                              (user_id, r["dedup_key"]))
        closed += self.conn.execute(
            "UPDATE programmes SET status='closed', closed_at=? WHERE user_id=? AND status='open' AND missed_checks>=2",
            (now, user_id)).rowcount
        closed += self.conn.execute(
            "UPDATE programmes SET status='closed', closed_at=? WHERE user_id=? AND status='open' AND from_list=0 "
            "AND last_seen < datetime('now', ?)", (now, user_id, f"-{search_days} days")).rowcount
        self.conn.commit()
        return closed

    def mark_programmes_shown(self, user_id: int) -> None:
        self.conn.execute("UPDATE programmes SET shown_full=1 WHERE user_id=? AND status='open'", (user_id,))
        self.conn.commit()

    # ---- source health ---------------------------------------------------
    def log_source(self, source: str, ok: bool, count: int = 0, error: str | None = None) -> None:
        self.conn.execute("INSERT INTO source_runs(source, ran_at, ok, count, error) VALUES (?,?,?,?,?)",
                          (source, now_iso(), int(ok), count, (error or "")[:500]))
        self.conn.commit()

    def source_status(self) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT source, ran_at, ok, count, error FROM source_runs r WHERE id = "
            "(SELECT MAX(id) FROM source_runs WHERE source=r.source) ORDER BY source"))

    # ---- chat history ----------------------------------------------------
    def get_history(self, user_id: int) -> list[dict]:
        r = self.conn.execute("SELECT messages FROM chat_history WHERE user_id=?", (user_id,)).fetchone()
        return json.loads(r["messages"]) if r else []

    def save_history(self, user_id: int, messages: list[dict]) -> None:
        self.conn.execute("INSERT OR REPLACE INTO chat_history VALUES (?,?)", (user_id, json.dumps(messages)))
        self.conn.commit()
