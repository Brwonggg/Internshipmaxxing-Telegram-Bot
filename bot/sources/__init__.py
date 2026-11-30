"""Registry of every job source. Add a new source by appending to SOURCES."""
from __future__ import annotations

from .ats import fetch_company_boards
from .base import Company, SearchContext, Source, make_client
from .boards import fetch_hn, fetch_linkedin, fetch_mcf, fetch_simplify
from .programmes import fetch_programmes

# JobStreet, Indeed, NodeFlair and Glints adapters exist in boards.py but are switched off:
# those sites block scripted requests (HTTP 403).

SOURCES: list[Source] = [
    Source("company_boards", fetch_company_boards),
    Source("mycareersfuture", fetch_mcf),
    Source("linkedin", fetch_linkedin, timeout=900),  # slow on purpose: waits out rate limits
    Source("simplify", fetch_simplify),
    Source("hn", fetch_hn),
    Source("programmes", fetch_programmes, timeout=300),  # first/second-year programmes (own digest section)
]

__all__ = ["SOURCES", "Source", "SearchContext", "Company", "make_client"]
