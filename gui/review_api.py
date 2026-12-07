"""Read helpers for an already-processed local meeting: its media file, its
roster and its transcript.

The speaker-review screens that used to live here (rename, link, merge, marks,
enroll, name suggestions) were retired on 2026-12-07: meetings are reviewed in
the web admin panel now (docs/superpowers/specs/2026-12-05-web-meeting-review-design.md).
What stays is read-only and shared by the workspace, publish and a few scripts."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from src import config
# The crash-safe writer lives in src/ so run_local.py and src/* can use it too;
# re-exported under the old private name for this module's existing callers.
from src.atomic_io import atomic_write_text as _atomic_write_text  # noqa: F401
from src.models import Meeting

from gui.paths import is_safe_meeting_id

# Video container preference order (same set run_local.find_video_file checks).
_VIDEO_EXTS = (".m4v", ".mp4", ".mkv", ".webm", ".avi", ".mov")


def find_meeting_media(meeting_dir: Path) -> Optional[tuple[str, str]]:
    """(kind, filename) for the best playable media: video if present, else the
    compressed audio.opus (left after cleanup), else audio.wav, else None.
    kind is 'video' or 'audio'."""
    for ext in _VIDEO_EXTS:
        candidate = meeting_dir / f"source{ext}"
        if candidate.exists():
            return "video", candidate.name
    if (meeting_dir / "audio.opus").exists():
        return "audio", "audio.opus"
    if (meeting_dir / "audio.wav").exists():
        return "audio", "audio.wav"
    return None


def _load_roster_for(meeting_dir: Path):
    """Load the meeting's roster (by persisted body_slug) for name normalization,
    or None. Best-effort — never raises."""
    state_file = meeting_dir / "pipeline_state.json"
    body_slug = None
    if state_file.exists():
        try:
            body_slug = json.loads(state_file.read_text(encoding="utf-8")).get("body_slug")
        except (ValueError, OSError, AttributeError):
            body_slug = None
    if not body_slug:
        return None
    try:
        from src.roster import load_roster
        return load_roster(body_slug=body_slug)
    except Exception:
        return None


def _load_meeting_ctx(meeting_id: str):
    """(meeting, meeting_dir, roster) for a write-back, or None if unsafe/missing/malformed."""
    if not is_safe_meeting_id(meeting_id):
        return None
    meeting_dir = config.MEETINGS_DIR / meeting_id
    named = meeting_dir / "transcript_named.json"
    if not named.exists():
        return None
    try:
        meeting = Meeting.from_dict(json.loads(named.read_text(encoding="utf-8")))
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        return None
    return meeting, meeting_dir, _load_roster_for(meeting_dir)
