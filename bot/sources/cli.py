"""Try one source by hand:  python -m bot.sources.cli --source mycareersfuture [--hours 48]"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from ..db import DB
from ..config import settings
from ..filters import queries_for
from ..models import Prefs
from . import SOURCES, Company, SearchContext, make_client


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, choices=[s.name for s in SOURCES])
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--company", action="append", default=[],
                    help="for company_boards: name:ats:slug, e.g. Stripe:greenhouse:stripe")
    args = ap.parse_args()

    companies = []
    for spec in args.company:
        name, ats, slug = spec.split(":", 2)
        companies.append(Company(name, ats, slug))
    if not companies and args.source == "company_boards":
        db = DB(settings.db_path)
        companies = [Company(r["name"], r["ats"], r["slug"]) for r in db.tracked_companies()]

    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    ctx = SearchContext(since=since, queries=queries_for(Prefs()), companies=companies)
    src = next(s for s in SOURCES if s.name == args.source)
    async with make_client() as client:
        jobs = await src.fetch(client, ctx)
    fresh = [j for j in jobs if j.posted_within(args.hours)]
    print(f"{src.name}: {len(jobs)} fetched, {len(fresh)} posted in last {args.hours}h\n")
    for j in sorted(fresh, key=lambda j: j.posted_at, reverse=True)[:40]:
        print(f"- {j.posted_at:%Y-%m-%d %H:%M} | {j.company} | {j.title} | {j.location}\n  {j.best_link}")


if __name__ == "__main__":
    asyncio.run(main())
