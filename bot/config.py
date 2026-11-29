"""Settings loaded from the environment (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")



@dataclass(frozen=True)
class Settings:
    telegram_token: str = field(default_factory=lambda: os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    allowed_user_ids: frozenset[int] = field(
        default_factory=lambda: frozenset(
            int(x) for x in os.environ.get("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x
        )
    )
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.environ.get("TZ", "Asia/Singapore")))
    digest_hour: int = field(default_factory=lambda: int(os.environ.get("DIGEST_HOUR", "8")))
    db_path: Path = field(default_factory=lambda: ROOT / os.environ.get("DB_PATH", "data/bot.db"))
    # OpenAI models: a cheap one ranks jobs in bulk, a stronger one handles chat.
    rank_model: str = field(default_factory=lambda: os.environ.get("OPENAI_RANK_MODEL", "gpt-5-mini"))
    chat_model: str = field(default_factory=lambda: os.environ.get("OPENAI_CHAT_MODEL", "gpt-5"))
    reasoning_effort: str = field(default_factory=lambda: os.environ.get("OPENAI_REASONING_EFFORT", "low"))
    # Send a catch-up digest at startup if the last one is older than this.
    catchup_hours: int = 20


settings = Settings()
