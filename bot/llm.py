"""Shared OpenAI client and request settings."""
from __future__ import annotations

from openai import AsyncOpenAI

from .config import settings

_client: AsyncOpenAI | None = None


def client() -> AsyncOpenAI:
    """Reads OPENAI_API_KEY from the environment (.env)."""
    global _client
    if _client is None:
        _client = AsyncOpenAI()
    return _client


def model_kwargs(model: str, max_tokens: int) -> dict:
    """Common Chat Completions arguments. `reasoning_effort` only applies to reasoning models
    (gpt-5 family, o-series); set OPENAI_REASONING_EFFORT= (empty) for models like gpt-4.1."""
    kw: dict = {"model": model, "max_completion_tokens": max_tokens}
    if settings.reasoning_effort:
        kw["reasoning_effort"] = settings.reasoning_effort
    return kw
