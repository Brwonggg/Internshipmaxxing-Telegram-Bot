# First-year programmes track — Spec

## Context
The seeker is a first-year at NTU (from Aug 2026), so Summer 2027 is the end of Year 1. Most regular internships want penultimate or final-year students. Firms run first- and second-year "insight" programmes with a much lower bar, and these help with CV screening the following year. Examples: Jane Street FTTP/FOCUS, SIG Discovery, Citadel Securities Trading Invitational, IMC Launchpad, Discover DRW, Inside HRT and Optiver insight days.

The current bot can't surface these, for three reasons:
- The filters and the ranker drop trading/finance roles as "not tech".
- The 24h window misses programmes that are already open, and these are posted rarely.
- A score of at least 60 against a tech profile cuts banking and consulting programmes.

## Decisions (interview, 30 Nov 2026)
| Area | Decision |
|---|---|
| Role scope | Anything aimed at first/second-years: tech, quant trading/research, banking spring weeks, consulting insight days. The main digest stays as strict as it is now |
| Eligibility | Postings that explicitly target first/second-years (insight, spring week, discovery, launchpad, explore, freshman, sophomore, "first-year", "pre-penultimate", "no prior experience") **plus** postings the ranker judges realistically open to a Year 1 student with no year restriction |
| Term | Summer 2027 (or programmes running Dec 2026 – Aug 2027). The existing `term_passed` filter still applies |
| Location | Singapore-based or virtual/online and open to SG students. Not HK, Sydney or other in-person APAC |
| Delivery | A new **🎓 First-year programmes** section at the **top** of the existing daily digest message |
| What's listed | **Every still-open programme, every day.** New ones get the full entry (label, firm, posted, source, why-it-fits, deadline). Ones already shown collapse to one line (name · firm · deadline), sorted by nearest deadline |
| Scoring | **No score cutoff.** Score only sets the order: tech/quant first, banking/consulting after |
| Deadlines | Shown on every entry as a date, "rolling" or "deadline unknown". A programme is dropped the day after its deadline |
| Expiry without deadline | Dropped when the source stops listing it: after 2 failed checks in a row for curated pages, or 30 days after it was last seen for search results |
| Overflow | The programmes section always shows in full. Jobs sections are trimmed and go behind "+N more" |
| Sources | A curated list of firms' careers pages checked daily, **plus** keyword searches on LinkedIn and MyCareersFuture |
| Seed list | Quant firms from the screenshot; other quant/prop firms (Jump, Tower, Two Sigma, Virtu, Flow Traders, Akuna, QRT, …); big tech early-career (Google STEP, Microsoft Explore-style, Meta University, …); banks' spring weeks (Goldman Sachs, JPMorgan, Morgan Stanley, Citi, DBS, OCBC, UOB). Gov/GLC schemes are not seeded |

### Decided without asking (change if wrong)
- **No double listing.** A posting classed as a programme appears only in the programmes section, not in "Other matches".
- **Not marked "sent" the usual way.** Programmes are tracked in their own table, so "already sent" doesn't hide them while they're open.
- **Curated firms are separate from tracked companies.** They live in their own YAML group (`First-year programmes`) and don't change who counts as "tracked" in the jobs sections.
- **Failure handling.** If a curated page fails to load, its programmes stay listed and the failure goes to `source_runs` like other sources. A programme counts as "disappeared" only after 2 *successful* checks that don't list it.

### Changed during the build (30 Nov 2026)
- **Firm list lives in `data/programmes_seed.yaml`**, not in `companies_seed.yaml`. Curated companies there would have shown up in the company polls.
- **Banks are left out of the firm list.** Citi, Morgan Stanley and DBS are on Workday, which answers the bot's HTTP client with 429 (curl works, so it is client fingerprinting). Faking a browser to get past that is not worth it, so banks come through the keyword searches.
- **Firms with no public board** (Citadel, Two Sigma, QRT, XTX, Google, Goldman Sachs, JPMorgan) are also covered only by the keyword searches.
- **The Jane Street feed** (`/jobs/programs-endpoint.json`) gives exact deadlines per session. SIG is read through its Jibe `/api/jobs` endpoint. The other quant firms are read from their Greenhouse boards.

## Implementation
- **Data** (`bot/db.py`): new `programmes` table with these columns: `dedup_key`, `title`, `company`, `url`, `source`, `deadline` (date or null), `rolling` (bool), `first_seen`, `last_seen`, `missed_checks`, `shown_full` (bool), `score`, `reason`, `role_label`, `closed_at`. Migrate in place, the same way the `aliases` column was added.
- **Seed** (`data/companies_seed.yaml`): a `First-year programmes` group. Each entry has `ats`/`slug` where it's a Greenhouse/Lever/Ashby/Workday board (e.g. HRT, DRW, IMC). Firms with custom sites get `ats: custom` and a `url`.
- **Sources** (`bot/sources/programmes.py`):
  - `fetch_curated_programmes`: reuses the ATS fetchers for firms with a known board. For custom sites (Jane Street, Optiver, Citadel, SIG, Google, banks), a small adapter fetches each careers JSON/HTML endpoint and keeps only titles matching the programme keywords. Ignores the 24h window.
  - Keyword searches on LinkedIn and MyCareersFuture for "insight", "spring week", "discovery programme", "first year intern", "sophomore", "freshman", "launchpad", limited to Singapore. Results go through the normal fetch path but aren't limited to 24h. They use the last 30 days, then dedupe against the `programmes` table.
  - Register in `SOURCES` as a separate `programmes` source with a longer timeout.
- **Classification** (`bot/rank.py`): add a `programme` result to the rank schema (`is_first_year`, `deadline`: ISO date / "rolling" / null, `virtual_or_sg`: bool). Only for the programmes path:
  - The prompt treats quant trading/research, banking and consulting programmes as in scope.
  - It reads the deadline from the description. The first 300 characters aren't enough for this path, so pass up to about 1500.
  - The cost stays small because only candidate programmes go through it.
- **Filters** (`bot/filters.py`): `programme_candidate(job)` does a keyword check on the title (and the description for "first/second-year"). Candidates skip `role_ok`'s NON_TECH rule and the seniority filter, but keep `location_ok` (Singapore or "virtual"/"online" added for this path) and `term_passed`.
- **Digest** (`bot/digest.py`, `bot/render.py`):
  - Before ranking jobs, split programme candidates from regular jobs.
  - Upsert candidates into `programmes`, update `missed_checks`/`last_seen`, and close any that are past their deadline or have disappeared.
  - `render_digest` takes the programmes section first and always renders it in full: full entries for `shown_full = 0`, compact lines for the rest. Jobs fill whatever space is left under 4096 characters, with "+N more".
  - After sending, set `shown_full = 1`.
- **Chat**: "show the rest" is unchanged for jobs. Optional extra: an agent tool `list_programmes` so "what programmes are open?" returns the full table.

## Verification
- Unit tests:
  - `programme_candidate` accepts "Jane Street FOCUS 2027", "SIG Discovery Day", "Goldman Sachs Spring Week" and "IMC Launchpad", and rejects "Senior Quant Researcher"
  - a banking spring week is kept with a low score (no cutoff); an HK-only in-person programme is dropped; a virtual one is kept
  - expiry: dropped the day after the deadline; dropped after 2 successful checks that don't list it; kept when the source *failed*
  - rendering: new programme in full, seen programme compact, ordered by nearest deadline; when the message would exceed 4096 characters the jobs get trimmed and the programmes don't
  - a programme doesn't also appear in "Other matches"
- Live check: run one manual digest. Confirm the 🎓 section appears with current open programmes (e.g. any Summer 2027 insight days still open in Dec 2026), then confirm the next day's run shows them as compact lines.

## Risks
- Custom careers sites (Jane Street, Optiver, Citadel, banks) change structure and some block scripts. Each adapter must fail on its own without breaking the digest, and failures show in `/status`.
- By 30 Nov 2026 many Summer 2027 first-year programmes may already be closed. The first run may be thin, and that's correct behaviour.
- The deadline comes from the AI reading the description, so it can be wrong. Show it as given, with no date maths beyond the drop-after rule.
