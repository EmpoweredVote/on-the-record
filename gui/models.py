"""GUI-facing view models. No HTTP, no I/O — pure data + display helpers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# Friendly labels for src.checkpoint.PipelineStage values (0..7). Kept here (not
# imported from checkpoint) so the label wording is a GUI concern the pipeline
# can't accidentally change.
_STAGE_LABELS = {
    0: "Not started",
    1: "Audio ingested",
    2: "Speakers separated",
    3: "Transcribed",
    4: "Identified — ready to review",
    5: "Summarized",
    6: "Voices enrolled",
    7: "Exported",  # local export files written — NOT the same as live on the site
}


def stage_label(completed_stage: int) -> str:
    """Human label for a PipelineStage integer value."""
    return _STAGE_LABELS.get(completed_stage, f"Unknown ({completed_stage})")


def gate_badge(review_status: Optional[str], trusted_coverage: Optional[float]) -> tuple[str, str]:
    """(level, text) for the confidence-gate badge. level is a CSS class token."""
    if review_status == "pass":
        if trusted_coverage is not None:
            return "pass", f"{round(trusted_coverage * 100)}% trusted"
        return "pass", "passed"
    if review_status == "review":
        return "review", "needs review"
    if review_status == "failed":
        return "failed", "failed"
    return "none", "—"


def duration_label(seconds: Optional[float]) -> str:
    """'2h 52m' / '47m' / '—' (— for None or non-positive)."""
    if not seconds or seconds <= 0:
        return "—"
    total_minutes = int(seconds // 60)
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


@dataclass
class MeetingSummary:
    """One row in the meeting library. Built from pipeline_state.json (+ title
    from transcript_named.json when present)."""

    meeting_id: str
    title: Optional[str]
    city: Optional[str]
    meeting_type: Optional[str]
    date: Optional[str]
    event_kind: Optional[str]
    completed_stage: int
    # Slice 1b: enrichment fields; all optional so older/partial meetings still build.
    speaker_count: Optional[int] = None
    duration_seconds: Optional[float] = None
    review_status: Optional[str] = None
    trusted_coverage: Optional[float] = None
    has_thumbnail: bool = False
    # Live-site status from the DB: True = live, False = queried but not live,
    # None = not checked (no DB configured) so no badge is shown.
    is_live: Optional[bool] = None
    # prod's meetings.meetings.speaker_count. None = not published, or no DB.
    # Shown only when it disagrees with the local count: an orphan speaker row
    # (a label the transcript no longer has) inflates prod's, and nothing else
    # in the GUI compares the two.
    live_speaker_count: Optional[int] = None
    # Slice 3: library context. All optional so older/partial meetings still build.
    event_orgs: list = field(default_factory=list)
    body_slug: Optional[str] = None
    race_id: Optional[str] = None
    race_label: Optional[str] = None
    guest: Optional[str] = None
    processed_at: Optional[float] = None   # pipeline_state.json mtime (epoch); library sort key

    @property
    def stage_label(self) -> str:
        return stage_label(self.completed_stage)

    @property
    def processed_label(self) -> str:
        """Relative 'when last processed', from processed_at: 'just now' / '5m ago'
        / '3h ago' / a date for older. '—' when unknown."""
        if not self.processed_at:
            return "—"
        import time
        delta = time.time() - self.processed_at
        if delta < 60:
            return "just now"
        if delta < 3600:
            return f"{int(delta // 60)}m ago"
        if delta < 86400:
            return f"{int(delta // 3600)}h ago"
        import datetime
        return datetime.date.fromtimestamp(self.processed_at).isoformat()

    @property
    def live_badge(self) -> Optional[tuple[str, str]]:
        """(css_token, text) for the live-site badge, or None when unknown."""
        if self.is_live is None:
            return None
        return ("live", "Live") if self.is_live else ("notlive", "Not live")

    @property
    def speakers_label(self) -> str:
        local = "—" if self.speaker_count is None else str(self.speaker_count)
        # Any disagreement means prod is out of date, so none is special-cased:
        # too high is usually an orphan speaker row, too low a publish that
        # predates later review, and an unknown local count is the
        # not-judgeable case where prod's number is the only one there is.
        if (self.live_speaker_count is not None
                and self.live_speaker_count != self.speaker_count):
            return f"{local} (live: {self.live_speaker_count})"
        return local

    @property
    def duration_label(self) -> str:
        return duration_label(self.duration_seconds)

    @property
    def gate_badge(self) -> tuple[str, str]:
        return gate_badge(self.review_status, self.trusted_coverage)

    @property
    def display_name(self) -> str:
        """Title if set, else 'City MeetingType', else the meeting_id."""
        title = (self.title or "").strip()
        if title:
            return title
        parts = [p for p in (self.city, self.meeting_type) if p and p.strip()]
        return " ".join(parts) if parts else self.meeting_id

    @property
    def context_line(self) -> str:
        """One-line context under the row name: city · body · org(s) · race ·
        guest, de-duplicated, only what's present."""
        parts: list[str] = []
        if self.city and self.city.strip():
            parts.append(self.city.strip())
        if self.body_slug and self.body_slug.strip():
            parts.append(self.body_slug.replace("-", " ").title())
        for org in (self.event_orgs or []):
            if org and str(org).strip():
                parts.append(str(org).strip())
        if self.race_label and self.race_label.strip():
            parts.append(self.race_label.strip())
        if self.guest and self.guest.strip():
            parts.append(f"guest {self.guest.strip()}")
        seen: list[str] = []
        for p in parts:
            if p not in seen:
                seen.append(p)
        return " · ".join(seen)

    @property
    def status_key(self) -> str:
        """Coarse lifecycle bucket for the library Status filter:
        'live' | 'failed' | 'ready' | 'needs-review' | 'processing'."""
        if self.is_live:
            return "live"
        if self.review_status == "failed":
            return "failed"
        if self.review_status == "pass":
            return "ready"
        if self.completed_stage >= 4:
            return "needs-review"
        return "processing"
