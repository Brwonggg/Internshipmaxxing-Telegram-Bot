"""Telegram message formatting (HTML parse mode). The digest is always a single message."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape

from .models import JobPosting

TG_LIMIT = 4096


def ago(dt: datetime | None) -> str:
    if not dt:
        return ""
    hrs = int((datetime.now(timezone.utc) - dt).total_seconds() // 3600)
    return "just now" if hrs < 1 else f"{hrs}h ago" if hrs < 48 else f"{hrs // 24}d ago"


def _is_remote_only(j: JobPosting) -> bool:
    """Singapore jobs show no location; remote ones get a tag."""
    return (j.remote or "remote" in j.location.lower()) and "singapore" not in j.location.lower()


def job_entry(j: JobPosting) -> str:
    label = escape(j.role_label or j.title)
    link = escape(j.best_link, quote=True)
    head = [f'<b><a href="{link}">{label}</a></b>', escape(j.company)]
    if _is_remote_only(j):
        head.append("Remote")
    when = " · ".join(x for x in (ago(j.posted_at), j.source) if x)
    lines = [" · ".join(head), when]
    if j.reason:
        lines.append(escape(j.reason))
    return "\n".join(lines)


PROGRAMMES_TITLE = "🎓 <b>First-year programmes</b>"


def deadline_text(deadline: str | None, rolling: bool = False) -> str:
    if deadline:
        try:
            return "Deadline " + datetime.fromisoformat(deadline).strftime("%-d %b %Y")
        except ValueError:
            pass
    return "Rolling" if rolling else "Deadline unknown"


def programme_entry(p, full: bool) -> str:
    """p is a programmes row (or any mapping with the same keys). New ones get the full entry,
    ones already shown get one line."""
    label = escape(p["role_label"] or p["title"])
    link = escape(p["url"] or "", quote=True)
    when = deadline_text(p["deadline"], bool(p["rolling"]))
    if not full:
        return f'<a href="{link}">{label}</a> · {escape(p["company"])} · {when}'
    lines = [f'🆕 <b><a href="{link}">{label}</a></b> · {escape(p["company"])}', f"{when} · {p['source']}"]
    if p["reason"]:
        lines.append(escape(p["reason"]))
    return "\n".join(lines)


def render_programmes(programmes: list, limit: int) -> str:
    """The programmes section: new ones first (full entry each), then the rest as one line each,
    in the given order (nearest deadline first). Trimmed only if it alone would not fit."""
    if not programmes:
        return ""
    full = [programme_entry(p, True) for p in programmes if not p["shown_full"]]
    short = [programme_entry(p, False) for p in programmes if p["shown_full"]]
    kept_full, kept_short, dropped = [], [], 0
    size = len(PROGRAMMES_TITLE) + 60  # room for the "+N more" line
    for entry, bucket, sep in [(e, kept_full, 2) for e in full] + [(e, kept_short, 1) for e in short]:
        if size + len(entry) + sep > limit:
            dropped += 1
            continue
        bucket.append(entry)
        size += len(entry) + sep
    blocks = [PROGRAMMES_TITLE, *kept_full] + (["\n".join(kept_short)] if kept_short else [])
    text = "\n\n".join(blocks)
    if dropped:
        text += f"\n+{dropped} more programmes, ask me “what programmes are open?”"
    return text


def render_digest(sections: list[tuple[str, list[JobPosting]]], today: str,
                  more: int = 0, limit: int = TG_LIMIT, programmes: list | None = None) -> str:
    """One message: a header, the first-year programmes section (always in full), then each
    (title, jobs) section in order, skipping empty ones. Jobs are added best-first until the next
    one would not fit; the rest are summarized as '+N more'."""
    header = f"☀️ <b>Job digest · {today}</b>"
    footer_room = 80  # space reserved for the "+N more" line
    prog = render_programmes(programmes or [], limit - len(header) - footer_room - 2)
    if not any(jobs for _, jobs in sections) and not prog:
        return f"{header}\nNo new matches today."

    parts = [header]
    size = len(header)
    if prog:
        parts.append(prog)
        size += len(prog) + 2
    left_out = more  # jobs already beyond the per-section caps
    for title, group in sections:
        if not group:
            continue
        section_added = False
        for j in group:
            entry = job_entry(j)
            extra = len(entry) + 2 + (0 if section_added else len(title) + 2)
            if size + extra + footer_room > limit:
                left_out += 1
                continue
            if not section_added:
                parts.append(title)
                section_added = True
                size += len(title) + 2
            parts.append(entry)
            size += len(entry) + 2
    text = "\n\n".join(parts)
    if left_out:
        text += f"\n\n+{left_out} more, ask me “show the rest”"
    return text


def split_message(text: str, limit: int = TG_LIMIT) -> list[str]:
    """Split on line boundaries so no chunk exceeds Telegram's limit (used for long chat replies)."""
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:  # pathological single line
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{cur}\n{line}" if cur else line
        if len(candidate) > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = candidate
    if cur:
        chunks.append(cur)
    return chunks
