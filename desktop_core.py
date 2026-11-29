"""Dependency-free parsing and validation helpers for the GTK clip desk."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

MAX_CLIPS = 30


def bounded_clip_count(value: int | str) -> int:
    """Clamp the requested number of ranked clips to the supported range."""
    return max(1, min(MAX_CLIPS, int(value)))


def parse_streams_markdown(markdown: str) -> list[dict[str, str]]:
    """Read stream rows emitted by scripts/streams.py without trusting table text."""
    rows: list[dict[str, str]] = []
    for line in markdown.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 6 or not cells[0].isdigit():
            continue
        rows.append({
            "rank": cells[0], "channel": cells[1], "title": cells[2],
            "viewers": cells[3], "live_for": cells[4], "url": cells[5],
        })
    return rows


def load_candidates(path: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load a ranked-moments job and enforce valid timestamps/IDs for the UI."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("candidates"), list):
        raise ValueError("Moment analysis did not return a candidate list.")
    valid = []
    for item in data["candidates"][:MAX_CLIPS]:
        if not isinstance(item, dict):
            continue
        try:
            start, end, number = float(item["start"]), float(item["end"]), int(item["n"])
        except (KeyError, TypeError, ValueError):
            continue
        if start < 0 or end <= start or not 1 <= number <= MAX_CLIPS:
            continue
        valid.append({**item, "start": start, "end": end, "n": number})
    return data, valid


def narration_prompt(title: str, transcript: str) -> str:
    """Ask a local model for factual, short drafts grounded only in the clip."""
    text = " ".join((transcript or "").split())[:1800]
    if not text:
        text = "No reliable speech transcript is available. Do not invent events or quotes."
    return (
        "You write concise, original commentary drafts for a fan-made GTA 6 gaming clip. "
        "Do not claim to be Rockstar or imply the content is official. Do not invent facts, "
        "events, game features, or streamer quotes. Use only the source transcript below; "
        "if it does not support a claim, leave that claim out. Avoid spoilers and clickbait. "
        "Return exactly this plain-text format:\n"
        "HOOK 1: ...\nHOOK 2: ...\nHOOK 3: ...\n"
        "VOICEOVER: 1-3 short sentences of original commentary, not a fabricated quote.\n\n"
        f"Clip title: {title[:300]}\nTranscript:\n{text}"
    )

_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_video_id(url: str) -> str | None:
    """Return the 11-character video id from a YouTube watch/shorts/live/embed link."""
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return None
    host = (parsed.netloc or "").lower()
    for prefix in ("www.", "m.", "music."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    candidate = ""
    if host == "youtu.be":
        candidate = (parsed.path or "").lstrip("/").split("/")[0]
    elif host in ("youtube.com", "youtube-nocookie.com"):
        candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        if not candidate:
            parts = [part for part in (parsed.path or "").split("/") if part]
            if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
                candidate = parts[1]
    else:
        return None
    candidate = candidate.split("&")[0].split("?")[0]
    return candidate if _YOUTUBE_ID.match(candidate) else None


def normalize_youtube_url(url: str) -> str | None:
    """Canonicalize any supported YouTube link to a plain watch URL."""
    video_id = youtube_video_id(url)
    return f"https://www.youtube.com/watch?v={video_id}" if video_id else None


def parse_videos_markdown(markdown: str) -> list[dict[str, str]]:
    """Read video rows emitted by scripts/videos.py (kind, channel, title, viewers, length, live_for, url)."""
    rows: list[dict[str, str]] = []
    for line in markdown.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 8 or not cells[0].isdigit():
            continue
        kind = cells[1].upper()
        if kind not in ("LIVE", "VIDEO"):
            continue
        rows.append({
            "rank": cells[0], "kind": kind.lower(), "channel": cells[2], "title": cells[3],
            "viewers": cells[4], "length": cells[5], "live_for": cells[6], "url": cells[7],
        })
    return rows


def human_length(seconds: int | float | str) -> str:
    """Format a clip length in seconds the way the reel controls show it."""
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "—"
    minutes, sec = divmod(total, 60)
    return f"{minutes}:{sec:02d}"
