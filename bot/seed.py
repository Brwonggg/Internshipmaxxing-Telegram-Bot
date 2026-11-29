"""Load the curated company list and find each company's public job board.

    python -m bot.seed            # load new companies only
    python -m bot.seed --refresh  # re-probe every company
"""
from __future__ import annotations

import argparse
import asyncio
import logging

import yaml

from .config import ROOT, settings
from .db import DB
from .sources.ats import resolve_board
from .sources.base import make_client

log = logging.getLogger(__name__)
SEED_FILE = ROOT / "data" / "companies_seed.yaml"


async def seed_companies(db: DB, refresh: bool = False) -> None:
    groups = yaml.safe_load(SEED_FILE.read_text())
    async with make_client() as client:
        for group, items in groups.items():
            for item in items:
                name = item["name"]
                existing = db.find_company(name)
                aliases = item.get("aliases") or []
                if existing and existing["ats"] and not refresh:
                    db.upsert_company(name, group_name=group, curated=True, aliases=aliases)
                    continue
                ats, slug = item.get("ats"), item.get("slug")
                if not ats:  # no fixed source given: probe the ATS providers
                    ats, slug = await resolve_board(client, name, hint=slug)
                db.upsert_company(name, ats=ats, slug=slug or name, group_name=group, curated=True, aliases=aliases)
                log.info("seeded %-22s -> %s:%s", name, ats, slug)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    asyncio.run(seed_companies(DB(settings.db_path), refresh=ap.parse_args().refresh))
