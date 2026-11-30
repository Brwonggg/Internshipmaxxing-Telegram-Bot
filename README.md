# Job Digest Bot

A personal Telegram bot that sends you new tech internship postings every morning. It covers Singapore plus remote roles, ranks them against your resume, and links straight to the application page. You pick the companies to track with Telegram polls and change anything by chatting with it.

Design notes: `.plans/single-message-digest-spec.md`

## Setup (about 10 minutes)

1. **Create the bot.** In Telegram, message **@BotFather**, send `/newbot`, and copy the token it gives you.
2. **Find your Telegram user id.** Message **@userinfobot** and copy the number.
3. **Get an OpenAI API key** at platform.openai.com → API keys. Usage should be a few dollars a month.
4. Install and configure:

```bash
cd job-digest-bot
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env    # then fill in TELEGRAM_BOT_TOKEN, ANTHROPIC_API_KEY, ALLOWED_USER_IDS
```

5. Run it:

```bash
.venv/bin/python -m bot.main
```

The first start takes about a minute while it looks up each curated company's job board.

6. Open your bot in Telegram and send `/start`. Send your resume PDF, write a sentence about what you want, then tick companies in the polls.

### Run it automatically on your Mac

```bash
./scripts/install_launchd.sh
```

This starts the bot when you log in and restarts it if it crashes. The digest is due at 08:00 Singapore time. The bot checks every 10 minutes, so if your Mac was asleep or off at 8:00, the digest arrives within about 10 minutes of the Mac waking. After a few days off, it reaches back up to 72 hours so nothing is missed. Chat replies only work while the Mac is awake.

To move it to a server later, use the included `Dockerfile`, mount a volume at `/app/data`, and set the same environment variables.

## Using it

| Command | What it does |
|---|---|
| `/start` | Setup: resume → what you want → company polls |
| `/digest` | Build and send a digest right now |
| `/poll` | Re-send the company polls (re-vote to change picks) |
| `/add Revolut [careers URL]` | Track another company. A careers URL (Greenhouse/Lever/Ashby/Workday/SmartRecruiters) lets it watch the board directly |
| `/remove Shopee` | Stop tracking a company |
| `/edit` | Tap-to-change menu: seniority, role types, locations, time, counts, note |
| `/prefs` | Show current settings |
| `/resume` | Upload or replace your resume |
| `/status` | Last digest time and each source's health |

Or just type, for example: *"also include new grad roles"*, *"only remote jobs"*, *"track Jane Street"*, *"send at 9am"*, *"show the rest"*.

The digest is one message: your tracked companies first, then up to 5 other matches. It includes tech roles only: software, ML/AI, data science/engineering, research, and technical data-analytics roles. Operations, program-management, supply-chain and similar roles are left out. Singapore jobs show no location and remote ones are tagged "Remote". If there are more than fit, the message ends with "+N more"; ask "show the rest" to see them.

### Adding your own commands

Create `bot/commands/<name>.py`:

```python
from . import command

@command("hello", "Say hi")
async def hello(update, context):
    await update.effective_message.reply_text("hi")
```

Then add `"<name>"` to `MODULES` in `bot/commands/__init__.py`. It appears in Telegram's `/` menu on the next start.

## Job sources

| Source | How | Status (tested 29 Nov 2026) |
|---|---|---|
| Company boards: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Workday, Amazon | Public JSON APIs with exact posting times | ✅ working |
| MyCareersFuture | Public JSON API | ✅ working |
| LinkedIn | Logged-out guest search; never uses your account. Tracked companies without their own board are searched first; when LinkedIn rate-limits, the bot waits and retries (up to ~13 min) | ✅ working |
| SimplifyJobs internship list | GitHub JSON | ✅ working |
| Hacker News "Who is hiring" | Algolia API | ✅ working (few SG/remote internships) |
| First-year programmes | Firm list in `data/programmes_seed.yaml` (Greenhouse boards, Jane Street's programmes feed, SIG's Jibe API) plus 30-day keyword searches on MyCareersFuture and LinkedIn | ✅ working (tested 30 Nov 2026) |

### First-year programmes section
The digest opens with **🎓 First-year programmes**: insight days, discovery programmes, spring weeks, and internships open to first-years, held in Singapore or virtually. The AI checks each new posting once (eligible for a Year 1? Singapore or virtual? deadline?) and remembers the answer. Open programmes stay listed every day: new ones in full, ones you've already seen as one line, nearest deadline first. A programme leaves the list the day after its deadline, or when its source stops listing it (2 successful checks of the firm's page, or 30 days for search results). Ask the bot "what programmes are open?" for the full list. Banks on Workday (Citi, Morgan Stanley, DBS) can't be read by script, so banks are found through the keyword searches.

Companies can have aliases in `data/companies_seed.yaml` (e.g. Meta = Facebook), so jobs listed under another name still count as tracked. Companies whose careers sites have no public API (Google, Meta, Microsoft, Apple, banks, etc.) are found through LinkedIn, MyCareersFuture and the other boards. Some curated companies may be missed if their board isn't found; `/status` and `python -m bot.seed --refresh` help here.

Check any source by hand:

```bash
.venv/bin/python -m bot.sources.cli --source mycareersfuture --hours 48
```

## Notes

- **Freshness is strict.** A job is included only if its posted time falls in the window. Undated postings are dropped, and a job is never sent twice.
- **Models (OpenAI).** `gpt-5-mini` ranks jobs with structured JSON output; `gpt-5` handles chat with tools. Both use low reasoning effort for speed and cost. Change them with `OPENAI_RANK_MODEL`, `OPENAI_CHAT_MODEL` and `OPENAI_REASONING_EFFORT` in `.env` (leave the effort empty for non-reasoning models such as `gpt-4.1`). If ranking fails, the digest still goes out, sorted by recency.
- **Privacy.** Only user ids in `ALLOWED_USER_IDS` can use the bot. Your resume is summarized by the AI model and the summary is stored in `data/bot.db`; the PDF itself isn't kept. To add friends later, append their ids. Each user has separate preferences, polls and tracking.
- **Tests:** `.venv/bin/python -m pytest`
