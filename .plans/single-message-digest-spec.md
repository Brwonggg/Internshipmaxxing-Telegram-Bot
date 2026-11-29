# Single-message digest — Spec

## Context
The first live digest sent one Telegram message per job, each with Save / Applied / Hide buttons. It included roles that aren't real tech roles (an Amazon program-analyst role, a Carlsberg supply-chain analytics role), and it repeated "Singapore, Singapore" on every job even though everything is already filtered to Singapore. The goal is one compact message a day that contains only genuinely tech-aligned jobs.

## Decisions (interview, 29 Nov 2026)
| Area | Decision |
|---|---|
| Format | The whole digest is **one Telegram message**: a header, a "🎯 Tracked companies" section, then a "🔭 Other matches" section |
| Job entry | Role label (linked to the apply page) · company · posted time · source, then a one-line *why it fits* in italics |
| Location | Hidden for Singapore jobs. Remote jobs get a short "Remote" tag |
| Buttons and tracking | Removed completely: no Save / Applied / Hide buttons, no saved/applied/hidden lists in chat, no "hidden" signal in ranking |
| Strictness | **Moderate** (relaxed on 29 Nov after the strict version kept 1 job). Software, ML/AI, data science/engineering, research and QA automation, plus data/business analytics roles with real SQL/Python work or in a tech/product team. Operations, program management, supply chain, sales and Excel-reporting roles are still dropped. Minimum fit score is 60 (raised so supply-chain analytics roles, which score ~50, drop out) |
| Applies to | Both sections, including tracked companies |
| Overflow | Always exactly one message. Keep the best-ranked jobs that fit in 4096 characters and end with "+N more, ask me “show the rest”" |
| Other matches | Top 5 (still editable) |
| Empty day | "No new matches today." |

## Implementation
- **Ranking** (`bot/rank.py`): add `tech_aligned: boolean` to the strict JSON schema, and spell out the strict definition in the prompt. A job is kept only if it is `tech_aligned` and scores at least 60. If ranking fails, fall back to the keyword filter and newest-first order so the digest still goes out.
- **Rendering** (`bot/render.py`): `render_digest(tracked, others, today)` builds one HTML string and adds jobs best-first until the next one would exceed the limit, leaving room for the "+N more" footer. The keyboard code is removed.
- **Sending** (`bot/digest.py`): one `send_message` call with link previews off. Jobs dropped as not aligned are recorded as sent with score 0, so they aren't re-ranked the next day and "show the rest" skips them.
- **Removals**: the callback handler for marks in `main.py`, the `mark_job` / `list_jobs` agent tools and their prompt text, and the hidden-jobs input to ranking.
- **Chat** "show the rest": `search_recent_jobs` returns only aligned jobs (score ≥ 50).

## Verification
- Unit tests:
  - the rendered digest stays under 4096 characters and shows "+N more" when jobs are cut
  - Singapore jobs show no location and remote jobs show "Remote"
  - non-aligned jobs are excluded
  - the empty-day text is correct
- Restart the login agent, run `/digest` in Telegram, and check that a single message arrives.
