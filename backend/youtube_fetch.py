import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import requests
from dotenv import load_dotenv
from pathlib import Path


class YouTubeFetchError(Exception):
    pass


@dataclass
class YouTubeVideo:
    video_id: str
    url: str
    title: str
    channel_title: str
    published_at: str
    description: str


def _extract_video_id(url: str) -> str:
    """
    Supports:
      - https://www.youtube.com/watch?v=VIDEO_ID
      - https://youtu.be/VIDEO_ID
      - https://www.youtube.com/shorts/VIDEO_ID
    """
    if not url or not isinstance(url, str):
        raise YouTubeFetchError("YouTube URL is empty.")

    url = url.strip()

    m = re.search(r"(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{6,})", url)
    if not m:
        raise YouTubeFetchError("Invalid YouTube URL. Could not find video id.")
    return m.group(1)


def _get_youtube_api_key() -> str:
    # Reload .env so edits take effect without needing a server restart.
    project_root = Path(__file__).resolve().parents[1]
    load_dotenv(project_root / ".env", override=True)

    key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not key:
        raise YouTubeFetchError(
            "YOUTUBE_API_KEY is missing in `.env`.\n\n"
            "Fix: create a free YouTube Data API key (Google Cloud Console) and set:\n"
            "YOUTUBE_API_KEY=...\n"
        )
    return key


def fetch_video_metadata(youtube_url: str) -> YouTubeVideo:
    """
    Fetch video metadata using YouTube Data API v3.
    """
    video_id = _extract_video_id(youtube_url)
    api_key = _get_youtube_api_key()

    params = {
        "part": "snippet",
        "id": video_id,
        "key": api_key,
        "maxResults": 1,
    }

    try:
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params=params,
            timeout=30,
        )
    except requests.RequestException as e:
        raise YouTubeFetchError(f"YouTube request failed: {e}") from e

    if r.status_code == 403:
        raise YouTubeFetchError(
            "YouTube API error (403). Your key may not have YouTube Data API enabled, "
            "or you might be quota limited."
        )
    if r.status_code == 400:
        raise YouTubeFetchError("YouTube API error (400). Check the URL/video id.")
    if not r.ok:
        raise YouTubeFetchError(f"YouTube API error ({r.status_code}).")

    data: Dict[str, Any] = r.json()
    items = data.get("items") or []
    if not items:
        raise YouTubeFetchError("Video not found or not accessible.")

    snippet = (items[0] or {}).get("snippet") or {}

    return YouTubeVideo(
        video_id=video_id,
        url=youtube_url,
        title=(snippet.get("title") or "").strip(),
        channel_title=(snippet.get("channelTitle") or "").strip(),
        published_at=(snippet.get("publishedAt") or "").strip(),
        description=(snippet.get("description") or "").strip(),
    )


def try_fetch_transcript_text(video_id: str, max_chars: int = 60_000) -> Optional[str]:
    """
    Best-effort transcript fetch.

    Note: YouTube Data API does NOT directly provide transcripts.
    For many videos, transcripts can be fetched without a key via the transcript endpoint.
    We keep this optional; if it fails, we still summarize using metadata.
    """
    try:
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore
    except Exception:
        return None

    try:
        parts = YouTubeTranscriptApi.get_transcript(video_id)
    except Exception:
        return None

    text = " ".join((p.get("text") or "").strip() for p in parts if (p.get("text") or "").strip()).strip()
    if not text:
        return None
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Truncated due to size]"
    return text


def try_fetch_transcript(video_id: str, max_chars: int = 60_000) -> Tuple[Optional[str], Optional[str]]:
    """
    Returns (transcript_text, language_code) if available, else (None, None).
    """
    try:
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore
    except Exception:
        return None, None

    language_code = None
    try:
        t = YouTubeTranscriptApi.list_transcripts(video_id)
        # Pick the first transcript available
        first = next(iter(t), None)
        if first is not None:
            language_code = getattr(first, "language_code", None)
    except Exception:
        language_code = None

    text = try_fetch_transcript_text(video_id, max_chars=max_chars)
    return text, language_code

