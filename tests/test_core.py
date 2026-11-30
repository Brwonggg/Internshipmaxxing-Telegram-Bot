from datetime import datetime, timedelta, timezone

import pytest

from bot import filters
from bot.db import DB
from bot.digest import select, window_start
from bot.main import due_users
from bot.models import JobPosting, Prefs, dedupe
from bot.render import job_entry, render_digest, split_message
from bot.sources.ats import (parse_ashby, parse_greenhouse, parse_lever, parse_smartrecruiters, parse_workday,
                             workday_api_from_url)
from bot.sources.base import parse_relative
from bot.sources.boards import company_matches, parse_hn_comment, parse_linkedin, parse_mcf, parse_simplify

NOW = datetime(2026, 11, 29, 2, 0, tzinfo=timezone.utc)


def job(**kw) -> JobPosting:
    base = dict(source="test", external_id="1", company="Stripe", title="Software Engineer Intern",
                location="Singapore", url="https://example.com/j/1", posted_at=datetime.now(timezone.utc))
    base.update(kw)
    return JobPosting(**base)


# ---- dates & freshness ----------------------------------------------------

@pytest.mark.parametrize("text,hours", [
    ("3 hours ago", 3), ("1 day ago", 24), ("Posted Yesterday", 24), ("Posted Today", 0),
    ("an hour ago", 1), ("Posted 30+ Days Ago", 31 * 24), ("2 weeks ago", 336),
])
def test_parse_relative(text, hours):
    assert parse_relative(text, NOW) == NOW - timedelta(hours=hours)


def test_parse_relative_unknown():
    assert parse_relative("sometime", NOW) is None


def test_strict_window_drops_undated_and_old():
    assert job(posted_at=None).posted_within(24) is False
    assert job(posted_at=datetime.now(timezone.utc) - timedelta(hours=30)).posted_within(24) is False
    assert job(posted_at=datetime.now(timezone.utc) - timedelta(hours=5)).posted_within(24) is True


# ---- dedupe & matching ---------------------------------------------------

def test_dedupe_prefers_company_ats_link():
    a = job(source="linkedin", url="https://linkedin.com/jobs/view/1", company="Stripe, Inc.",
            title="Software Engineer Intern (2027)")
    b = job(source="greenhouse", url="https://boards.greenhouse.io/stripe/jobs/9", apply_url="https://boards.greenhouse.io/stripe/jobs/9")
    out = dedupe([a, b])
    assert len(out) == 1 and out[0].source == "greenhouse"


def test_company_matches():
    norms = {"bytedancetiktok", "tiktok", "dbsbank", "dbs", "grab"}
    assert company_matches("TikTok", norms)
    assert company_matches("DBS Bank Ltd.", norms)
    assert company_matches("Grab Holdings", norms)
    assert not company_matches("Grabber Corp", {"jpmorgan"})


# ---- filters -------------------------------------------------------------

@pytest.mark.parametrize("title,loc,ok", [
    ("Software Engineer Intern", "Singapore", True),
    ("Machine Learning Internship", "Remote", True),
    ("Data Science Intern", "London", False),          # wrong location
    ("Senior Software Engineer", "Singapore", False),  # not an internship
    ("Marketing Intern", "Singapore", False),          # wrong role type
    ("Staff ML Engineer Intern", "Singapore", False),  # senior word
    ("Intern (Admin/Research)", "Singapore", False),    # non-tech despite "research"
    ("Internship - Trading Analyst", "Singapore", False),
    ("Transportation Management Intern, AWS Cloud Logistics", "Singapore", False),
    ("Large Language Models Research Intern", "Singapore", True),
    ("Data Analyst Intern, Finance Team", "Singapore", True),  # strong tech word wins
])
def test_filters(title, loc, ok):
    assert filters.passes(job(title=title, location=loc, remote=loc == "Remote"), Prefs()) is ok


def test_queries_follow_prefs():
    assert filters.queries_for(Prefs()) == ["software engineer intern", "data science intern", "machine learning intern"]
    p = Prefs(seniority=["new_grad"], role_types=["swe"])
    assert filters.queries_for(p) == ["software engineer graduate"]


# ---- parsers -------------------------------------------------------------

def test_parse_greenhouse():
    data = {"jobs": [{"id": 1, "title": "SWE Intern", "location": {"name": "Singapore"},
                      "absolute_url": "https://x/1", "first_published": "2026-11-28T10:00:00-05:00",
                      "updated_at": "2026-11-28T12:00:00-05:00", "content": "&lt;p&gt;Hi&lt;/p&gt;"}]}
    j = parse_greenhouse(data, "Stripe", "stripe")[0]
    assert j.posted_at == datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc) and j.apply_url == "https://x/1"


def test_parse_lever_and_ashby():
    lj = parse_lever([{"id": "a", "text": "Intern", "createdAt": 1764300000000, "hostedUrl": "h", "applyUrl": "ap",
                       "categories": {"location": "Singapore"}, "workplaceType": "onsite"}], "Ninja Van")[0]
    assert lj.apply_url == "ap" and lj.posted_at.year == 2025
    aj = parse_ashby({"jobs": [{"id": "b", "title": "Intern", "location": "Paris", "isRemote": True,
                                "workplaceType": "Hybrid", "publishedAt": "2026-11-28T00:00:00Z",
                                "jobUrl": "j", "applyUrl": "a"}]}, "OpenAI")[0]
    assert aj.remote is False  # Ashby's isRemote is true for hybrid roles; workplaceType decides


def test_parse_smartrecruiters_and_workday():
    sj = parse_smartrecruiters({"content": [{"id": "7", "name": "Intern", "releasedDate": "2026-11-28T01:00:00.000Z",
                                             "location": {"city": "Singapore", "country": "sg", "remote": False}}]},
                               "Grab", "grab")[0]
    assert sj.url == "https://jobs.smartrecruiters.com/grab/7"
    base = workday_api_from_url("https://acme.wd3.myworkdayjobs.com/en-US/External")
    assert base == "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External"
    wj = parse_workday({"jobPostings": [{"title": "Intern", "externalPath": "/job/SG/Intern_R1",
                                         "locationsText": "Singapore", "postedOn": "Posted Today"}]}, "Acme", base)[0]
    assert wj.url == "https://acme.wd3.myworkdayjobs.com/External/job/SG/Intern_R1" and wj.posted_at is not None


LINKEDIN_HTML = """
<li><div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:4242">
  <a class="base-card__full-link" href="https://sg.linkedin.com/jobs/view/software-intern-4242?refId=x"></a>
  <h3 class="base-search-card__title"> Software Engineer Intern </h3>
  <h4 class="base-search-card__subtitle"><a>Shopee</a></h4>
  <span class="job-search-card__location">Singapore, Singapore</span>
  <time class="job-search-card__listdate--new" datetime="2026-11-28">5 hours ago</time>
</div></li>"""


def test_parse_linkedin():
    j = parse_linkedin(LINKEDIN_HTML, NOW)[0]
    assert (j.external_id, j.company, j.title) == ("4242", "Shopee", "Software Engineer Intern")
    assert j.url == "https://sg.linkedin.com/jobs/view/software-intern-4242"
    assert j.posted_at == NOW - timedelta(hours=5)


def test_parse_mcf_simplify_hn():
    m = parse_mcf({"results": [{"uuid": "u1", "title": "SWE Intern", "postedCompany": {"name": "GRAB"},
                                "metadata": {"createdAt": "2026-11-28T09:36:51.000Z", "jobDetailsUrl": "https://mcf/u1"},
                                "employmentTypes": [{"employmentType": "Internship/Attachment"}]}]})[0]
    assert m.company == "Grab" and m.url == "https://mcf/u1"
    s = parse_simplify([{"id": "x", "company_name": "Stripe", "title": "SWE Intern", "locations": ["Singapore"],
                         "url": "u", "date_posted": 1764300000, "active": True, "is_visible": True},
                        {"id": "y", "company_name": "Meta", "title": "SWE Intern", "locations": ["Menlo Park, CA"],
                         "url": "u", "date_posted": 1764300000, "active": True}])
    assert [x.company for x in s] == ["Stripe"]
    h = parse_hn_comment({"objectID": 9, "created_at_i": 1764300000,
                          "comment_text": "Acme AI | ML Engineer Intern | Singapore or REMOTE | acme.ai"})
    assert h and h.company == "Acme AI" and h.remote


# ---- rendering -----------------------------------------------------------

def test_split_message_respects_limit():
    text = "\n".join(f"line {i} " + "x" * 90 for i in range(200))
    parts = split_message(text, 1000)
    assert all(len(p) <= 1000 for p in parts) and "\n".join(parts) == text


def test_job_entry_format():
    sg = job(company="A&B <Labs>", role_label="SWE Intern", reason="Good fit", source="linkedin",
             location="Singapore, Singapore")
    e = job_entry(sg)
    assert "A&amp;B &lt;Labs&gt;" in e and '<a href="https://example.com/j/1">SWE Intern</a>' in e
    assert e.split("\n")[1] == "just now · linkedin"
    assert "Singapore" not in e and "Remote" not in e and e.endswith("\nGood fit") and "<i>" not in e and "linkedin" in e
    remote = job_entry(job(location="Remote - APAC", remote=True, role_label="ML Intern"))
    assert "Remote" in remote


def test_render_digest_single_message_and_overflow():
    many = [job(external_id=str(i), role_label=f"SWE Intern {i}", reason="r" * 150) for i in range(60)]
    text = render_digest([("🏢 T", many[:40]), ("🚀 S", []), ("🔭 O", many[40:45])], "Sun 29 Nov", more=3)
    assert len(text) <= 4096
    assert "🏢 T" in text and "🚀 S" not in text and text.rstrip().endswith("ask me “show the rest”")
    shown = text.count("SWE Intern ")
    assert f"+{45 - shown + 3} more" in text
    assert render_digest([("🏢 T", []), ("🔭 O", [])], "Sun 29 Nov") == "☀️ <b>Job digest · Sun 29 Nov</b>\nNo new matches today."


# ---- DB, selection & schedule -------------------------------------------

@pytest.fixture
def db():
    d = DB(":memory:")
    d.ensure_user(1, 100)
    p = d.get_prefs(1)
    p.onboarded = True
    d.save_prefs(1, p)
    return d


def test_select_skips_sent_and_flags_tracked(db):
    db.track(1, db.upsert_company("Stripe", "greenhouse", "stripe"))
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    fresh = job()
    other = job(company="Shopee", external_id="2", title="Machine Learning Intern")
    old = job(company="Grab", external_id="3", posted_at=datetime.now(timezone.utc) - timedelta(hours=40))
    picked = select(db, 1, [fresh, other, old], since)
    assert {j.company: j.tracked for j in picked} == {"Stripe": True, "Shopee": False}
    db.store_job(fresh)
    db.mark_sent(1, fresh)
    assert [j.company for j in select(db, 1, [job(), other], since)] == ["Shopee"]


def test_due_users_handles_sleeping_mac(db):
    from bot.config import settings
    tz = settings.tz
    seven = datetime(2026, 11, 29, 7, 0, tzinfo=tz)
    assert due_users(db, seven) == []  # before the 8:00 digest hour
    assert due_users(db, seven + timedelta(hours=1)) == [1]  # never sent -> due after 8:00
    db.conn.execute("UPDATE users SET last_digest_at=?", ((seven - timedelta(days=1)).isoformat(),))
    assert due_users(db, seven) == []                                     # before 8:00
    assert due_users(db, datetime(2026, 11, 29, 15, 30, tzinfo=tz)) == [1]  # woke up at 15:30 -> catch up
    db.conn.execute("UPDATE users SET last_digest_at=?", (datetime(2026, 11, 29, 8, 5, tzinfo=tz).isoformat(),))
    assert due_users(db, datetime(2026, 11, 29, 15, 30, tzinfo=tz)) == []   # already sent today


def test_window_reaches_back_after_days_off(db):
    now = datetime.now(timezone.utc)
    assert window_start(db, 1, now) == now - timedelta(hours=24)
    db.conn.execute("UPDATE users SET last_digest_at=?", ((now - timedelta(hours=50)).isoformat(),))
    assert abs((window_start(db, 1, now) - (now - timedelta(hours=50))).total_seconds()) < 1
    db.conn.execute("UPDATE users SET last_digest_at=?", ((now - timedelta(days=10)).isoformat(),))
    assert window_start(db, 1, now) == now - timedelta(hours=72)


async def test_poll_answer_tracks_ticked_companies(db):
    from types import SimpleNamespace
    from bot.polls import on_poll_answer
    ids = [db.upsert_company(n, "linkedin", n, "SEA Tech", True) for n in ("Grab", "Shopee", "Lazada")]
    db.save_poll("p1", 1, "SEA Tech", ids)
    ctx = SimpleNamespace(bot_data={"db": db})

    def answer(options):
        return SimpleNamespace(poll_answer=SimpleNamespace(poll_id="p1", user=SimpleNamespace(id=1), option_ids=options))

    await on_poll_answer(answer([0, 2]), ctx)
    assert [r["name"] for r in db.tracked_companies(1)] == ["Grab", "Lazada"]
    await on_poll_answer(answer([3]), ctx)  # "None from this group"
    assert db.tracked_companies(1) == []


async def test_agent_tool_loop_updates_prefs(db):
    """Fake OpenAI: first asks for update_prefs, then replies. Checks the loop and history."""
    from types import SimpleNamespace as NS
    from bot import agent, llm
    from bot.config import settings

    calls = []

    def choice(**msg):
        return NS(choices=[NS(message=NS(refusal=None, **msg), finish_reason="stop")])

    class FakeCompletions:
        async def create(self, **kw):
            calls.append({**kw, "messages": list(kw["messages"])})
            if len(calls) == 1:
                tc = NS(id="c1", function=NS(name="update_prefs", arguments='{"seniority": ["internship", "new_grad"]}'))
                return choice(content=None, tool_calls=[tc])
            return choice(content="Added new grad roles.", tool_calls=None)

    llm._client = NS(chat=NS(completions=FakeCompletions()))
    try:
        ctx = agent.ToolContext(db=db, user_id=1, send_polls=None, start_digest=lambda: None)
        reply = await agent.chat(ctx, "also include new grad roles")
    finally:
        llm._client = None
    assert reply == "Added new grad roles."
    assert db.get_prefs(1).seniority == ["internship", "new_grad"]
    tool_msg = calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "c1"
    assert calls[1]["messages"][-2]["tool_calls"][0]["id"] == "c1"
    assert [m["role"] for m in db.get_history(1)] == ["user", "assistant"]
    assert calls[0]["model"] == settings.chat_model and calls[0]["tools"][0]["type"] == "function"


async def test_rank_parses_structured_output(db):
    from types import SimpleNamespace as NS
    from bot import llm
    from bot.rank import rank_jobs

    class FakeCompletions:
        async def create(self, **kw):
            assert kw["response_format"]["json_schema"]["strict"] is True
            content = '{"results": [{"i": 0, "tech_aligned": false, "first_year_ok": false, "score": 30, "role_label": "Ops Intern", "reason": "meh"},' \
                      ' {"i": 1, "tech_aligned": true, "first_year_ok": true, "score": 90, "role_label": "ML Intern", "reason": "great fit"}]}'
            return NS(choices=[NS(message=NS(refusal=None, content=content), finish_reason="stop")])

    llm._client = NS(chat=NS(completions=FakeCompletions()))
    try:
        out = await rank_jobs([job(title="Ops Intern"), job(title="ML Intern", external_id="2")], Prefs())
    finally:
        llm._client = None
    assert [(j.role_label, j.score, j.aligned) for j in out] == [("ML Intern", 90, True), ("Ops Intern", 30, False)]


async def test_send_digest_sends_one_message_with_only_aligned_jobs(db, monkeypatch):
    from bot import digest

    async def fake_rank(jobs, prefs):
        for j in jobs:
            j.aligned = "Analyst" not in j.title
            j.score, j.role_label, j.reason = 80, j.title, "fit"
        return jobs

    monkeypatch.setattr(digest, "rank_jobs", fake_rank)
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            sent.append(text)

    jobs = [job(title="Backend Intern"), job(title="Program Analyst Intern", external_id="2", company="Amazon")]
    await digest.send_digest(Bot(), db, 1, jobs, checked=2, failed=[])
    assert len(sent) == 1 and "Backend Intern" in sent[0] and "Analyst" not in sent[0]
    scores = {r["title"]: r["score"] for r in db.recent_sent(1)}
    assert scores == {"Backend Intern": 80, "Program Analyst Intern": 0}


def test_aliases_count_as_tracked(db):
    db.track(1, db.upsert_company("Meta", "linkedin", "Meta", aliases=["Facebook", "Instagram"]))
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    picked = select(db, 1, [job(company="Facebook Singapore Pte. Ltd.", title="Software Engineer Intern")], since)
    assert picked[0].tracked is True
    # an existing company keeps its aliases when re-upserted without any
    db.upsert_company("Meta", group_name="Global Big Tech", curated=True)
    assert "facebook" in db.tracked_norms(1)


def test_old_database_gets_aliases_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE companies (id INTEGER PRIMARY KEY, name TEXT NOT NULL, norm TEXT NOT NULL UNIQUE, "
                "group_name TEXT, ats TEXT, slug TEXT, curated INTEGER NOT NULL DEFAULT 0)")
    con.commit(); con.close()
    d = DB(path)
    d.upsert_company("Grab", "smartrecruiters", "grab", aliases=["GXS Bank"])
    assert d.find_company("Grab")["aliases"] == "GXS Bank"


def test_parse_workable():
    from bot.sources.ats import parse_workable
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    j = parse_workable({"jobs": [{"title": "Software Engineer Intern", "shortcode": "AB1", "url": "https://apply.workable.com/j/AB1",
                                  "application_url": "https://apply.workable.com/j/AB1/apply", "published_on": today,
                                  "telecommuting": False, "locations": [{"city": "Singapore", "country": "Singapore"}]}]},
                       "YouTrip")[0]
    assert j.apply_url.endswith("/apply") and j.location == "Singapore, Singapore" and j.posted_within(24)


async def test_linkedin_searches_tracked_companies_first_and_waits_out_rate_limits(monkeypatch):
    from types import SimpleNamespace as NS
    from bot.sources import boards
    from bot.sources.base import Company, SearchContext

    async def no_sleep(*_):
        return None
    monkeypatch.setattr(boards, "polite_sleep", no_sleep)
    monkeypatch.setattr(boards.asyncio, "sleep", no_sleep)
    seen, answers = [], iter([429, 200, 200, 200, 200, 200, 200])

    class Client:
        async def get(self, url, params):
            seen.append(params["keywords"])
            return NS(status_code=next(answers, 200), text=LINKEDIN_HTML)

    ctx = SearchContext(since=datetime.now(timezone.utc) - timedelta(hours=24), queries=["software engineer intern"],
                        companies=[Company("Shopee", "linkedin", "Shopee"), Company("Stripe", "greenhouse", "stripe")])
    jobs = await boards.fetch_linkedin(Client(), ctx)
    assert seen[0] == seen[1] == '"Shopee" intern'      # first try rate-limited, retried
    assert "stripe" not in " ".join(seen).lower()        # has its own board, no LinkedIn search
    assert seen[2] == "software engineer intern" and jobs


async def test_digest_orders_established_then_startups_then_others(db, monkeypatch):
    from bot import digest
    db.track(1, db.upsert_company("Shopee", "linkedin", "Shopee", group_name="SEA Tech", curated=True))
    db.track(1, db.upsert_company("Nium", "lever", "nium", group_name="Singapore Startups", curated=True))

    async def fake_rank(jobs, prefs):
        for j in jobs:
            j.score, j.role_label, j.reason = 80, j.title, "fit"
        return jobs

    monkeypatch.setattr(digest, "rank_jobs", fake_rank)
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            sent.append(text)

    since = datetime.now(timezone.utc) - timedelta(hours=24)
    jobs = digest.select(db, 1, [job(company="Nium", title="Backend Intern", external_id="1"),
                                  job(company="Thales", title="Software Intern", external_id="2"),
                                  job(company="Shopee", title="ML Intern", external_id="3")], since)
    await digest.send_digest(Bot(), db, 1, jobs, checked=3, failed=[])
    text = sent[0]
    assert len(sent) == 1
    assert text.index("Tracked companies") < text.index("ML Intern") < text.index("Startups") \
        < text.index("Backend Intern") < text.index("Other matches") < text.index("Software Intern")


@pytest.mark.parametrize("title,passed", [
    ("Software Engineer Intern (Summer 2026)", True),
    ("[Keppel Internship Programme 2027] Intern, AI Platform (June - Dec 2027)", False),
    ("Intern, Data (Jan - Jun 2027)", False),
    ("Data Intern - Winter 2026", False),
    ("Intern (Dec 2026 - Feb 2027)", False),
    ("Intern (Dec - Feb 2026)", True),
    ("Internship Programme 2025", True),
    ("Internship Programme 2026", False),
    ("Research Intern - AI", False),
    ("Fall 2026 Software Intern", True),
])
def test_term_passed(title, passed):
    assert filters.term_passed(job(title=title), NOW) is passed


# ---- first-year programmes ---------------------------------------------------

from bot.sources.programmes import is_early_candidate, keep, parse_janestreet_programmes, parse_jibe  # noqa: E402


@pytest.mark.parametrize("title,ok", [
    ("FTTP (Hong Kong, March 21st - March 24th, 2027)", False),  # no early-years word in a bare name
    ("SIG Discovery Programme: Quant Trading", True),
    ("Goldman Sachs Spring Week 2027", True),
    ("IMC Launchpad", True),
    ("Campus Python Software Engineer (Intern)", True),
    ("Senior Quantitative Researcher", False),
    ("Software Developer - Internal Compute Frameworks (Python)", False),
    ("PhD Discovery Summit (On-site)", False),
    ("Software Engineer (C++ or Python) – 2027 Grads", False),
])
def test_is_early_candidate(title, ok):
    assert is_early_candidate(title) is ok


def test_janestreet_feed_keeps_open_university_sessions():
    data = [
        {"name": "FTTP", "category_filter": ["University"], "sessions": [
            {"id": "fttp-hkg", "office": "HKG", "dates": "March 21st - March 24th, 2027",
             "deadline": "2027-01-31T23:59:59+08:00", "apply_page": "/apply-fttp-hkg"},
            {"id": "fttp-old", "office": "HKG", "dates": "May 2026", "deadline": "2026-03-15T23:59:59+08:00",
             "apply_page": "/apply-old"}]},
        {"name": "Portal", "category_filter": ["University"], "sessions": [
            {"id": "portal-v", "office": "SGP", "designate_as_virtual": True, "deadline": "2027-02-01T00:00:00+08:00",
             "apply_page": "/apply-portal"}]},
        {"name": "Visiting Researcher", "category_filter": ["PhD"], "sessions": [
            {"id": "vr", "office": "NYC", "deadline": "2099-12-31T23:59:59+00:00", "apply_page": "/apply-vr"}]},
    ]
    out = parse_janestreet_programmes(data, NOW)
    assert [(j.title.split(" (")[0], j.location, j.deadline) for j in out] == [
        ("FTTP", "Hong Kong", "2027-01-31"), ("Portal", "Virtual", "2027-02-01")]
    assert out[0].url == "https://www.janestreet.com/join-jane-street/apply-fttp-hkg/"
    assert out[1].remote and keep(out[1]) and not keep(out[0])  # Hong Kong in-person is dropped


def test_parse_jibe():
    data = {"jobs": [{"data": {"req_id": "14555", "title": "Discovery Event: Women at Susquehanna (Virtual)",
                               "city": "Dublin", "country": "Ireland", "posted_date": "2026-11-24T14:13:00+0000",
                               "apply_url": "https://careers-sig.icims.com/jobs/14555/login", "description": "<p>Hi</p>"}}]}
    [j] = parse_jibe(data, "SIG")
    assert j.remote and j.posted_at == datetime(2026, 11, 24, 14, 13, tzinfo=timezone.utc) and keep(j)


def test_programme_candidate():
    assert filters.programme_candidate(job(title="Insight Day 2027", source="linkedin"))
    assert not filters.programme_candidate(job(title="Insight Day 2027", location="London", source="linkedin"))
    assert not filters.programme_candidate(job(title="Backend Intern", source="linkedin"))
    assert filters.programme_candidate(job(title="Backend Intern", programme_source=True))
    assert not filters.programme_candidate(job(title="Insight Week (Summer 2025)", source="linkedin"))


def _prog(db, title, status="open", deadline="", from_list=True, company="Jane Street", ext="1"):
    j = job(title=title, company=company, external_id=ext, programme_source=from_list, deadline=deadline)
    j.role_label, j.reason, j.score = title, "fit", 70
    db.add_programme(1, j, status)
    return j


def test_programme_expiry(db):
    late = _prog(db, "Old Insight", deadline="2026-11-28")
    today_dl = _prog(db, "Today Insight", deadline="2026-11-29")
    gone = _prog(db, "Gone Insight")
    failed_firm = _prog(db, "SIG Discovery", company="SIG")
    search = _prog(db, "Search Insight", from_list=False, company="ION")
    db.conn.execute("UPDATE programmes SET last_seen='2026-09-01T00:00:00+00:00' WHERE title='Search Insight'")
    ok = {"Jane Street"}  # SIG's page failed this run
    seen = {today_dl.dedup_key}
    db.expire_programmes(1, "2026-11-29", ok, seen)
    status = {r["title"] for r in db.open_programmes(1)}
    assert status == {"Today Insight", "Gone Insight", "SIG Discovery"}  # one miss is not enough
    db.expire_programmes(1, "2026-11-29", ok, seen)
    assert {r["title"] for r in db.open_programmes(1)} == {"Today Insight", "SIG Discovery"}
    assert late and gone and failed_firm and search


async def test_update_programmes_classifies_once_and_keeps_low_scores(db, monkeypatch):
    from bot import digest
    calls = []

    async def fake_classify(jobs, prefs):
        calls.append([j.title for j in jobs])
        out = []
        for j in jobs:
            j.role_label, j.reason = j.title, "fit"
            j.score = 20 if "Spring" in j.title else 80
            out.append((j, "HK" not in j.title, False))
        return out

    monkeypatch.setattr(digest, "classify_programmes", fake_classify)
    cands = [job(title="Goldman Spring Week", programme_source=True, company="GS"),
             job(title="HK Insight Programme", programme_source=True, company="X", external_id="2"),
             job(title="Backend Intern", source="linkedin", external_id="3")]
    await digest.update_programmes(db, 1, cands, {"GS", "X"}, today="2026-11-29")
    await digest.update_programmes(db, 1, cands, {"GS", "X"}, today="2026-11-29")
    assert calls == [["Goldman Spring Week", "HK Insight Programme"]]  # second run reuses stored results
    assert [(r["title"], r["score"]) for r in db.open_programmes(1)] == [("Goldman Spring Week", 20)]


def test_render_programmes_first_and_jobs_trimmed(db):
    for i in range(3):
        _prog(db, f"Insight {i}", deadline=f"2027-01-0{3 - i}", ext=str(i), company=f"Firm{i}")
    db.mark_programmes_shown(1)
    _prog(db, "Brand New Discovery", ext="9", company="SIG")
    progs = db.open_programmes(1)
    assert [p["title"] for p in progs][:3] == ["Insight 2", "Insight 1", "Insight 0"]  # nearest deadline first
    jobs = [job(title=f"Backend Intern {i} " + "x" * 300, external_id=str(i)) for i in range(30)]
    for j in jobs:
        j.reason = "fit"
    text = render_digest([("🔭 <b>Other matches</b>", jobs)], "Mon 30 Nov", programmes=progs)
    assert len(text) <= 4096
    assert text.index("First-year programmes") < text.index("Other matches")
    assert "🆕" in text and "Brand New Discovery" in text and "Deadline 1 Jan 2027" in text
    assert text.count("🆕") == 1 and "+" in text.rsplit("\n", 1)[-1]  # jobs were cut, not programmes


async def test_first_year_jobs_move_to_programmes(db, monkeypatch):
    from bot import digest

    async def fake_rank(jobs, prefs):
        for j in jobs:
            j.aligned, j.score, j.role_label, j.reason = True, 80, j.title, "fit"
            j.first_year_ok = "Open" in j.title
        return jobs

    monkeypatch.setattr(digest, "rank_jobs", fake_rank)
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            sent.append(text)

    jobs = [job(title="Backend Intern"), job(title="Open Year SWE Intern", external_id="2", company="Shopee")]
    await digest.send_digest(Bot(), db, 1, jobs, checked=2, failed=[])
    body = sent[0]
    assert body.count("Open Year SWE Intern") == 1 and body.index("Open Year") < body.index("Other matches")
    assert [r["title"] for r in db.open_programmes(1)] == ["Open Year SWE Intern"]
    assert all(r["shown_full"] for r in db.open_programmes(1))


async def test_list_programmes_tool(db):
    from bot.agent import ToolContext, run_tool
    _prog(db, "IMC Launchpad", deadline="2027-01-10", company="IMC")
    ctx = ToolContext(db=db, user_id=1, send_polls=None, start_digest=None)
    import json
    out = json.loads(await run_tool(ctx, "list_programmes", {"query": "imc"}))
    assert out == [{"name": "IMC Launchpad", "company": "IMC", "link": "https://example.com/j/1",
                    "deadline": "2027-01-10", "why": "fit"}]
