"""Email the operator when the weekly House-floor run leaves sessions to review.

Runs as the last step of .github/workflows/house-floor-weekly.yml. The run
publishes each session as a not-live draft; nothing tells anyone they exist, so
drafts piled up unreviewed for months (Sep-Dec 2026). This sends ONE email per
run, and only when the run added something that needs a person:

  - a new draft that passed the confidence gate as "review" (or "pass"): ready
    to read and promote in the admin panel;
  - a new draft that FAILED the gate but looks like a real session (enough
    speakers): something probably went wrong and is worth a look.

A failed draft with only a handful of speakers is a pro forma day (the House
gavels in and out in minutes, no debate). Those are expected and never trigger
an email, so a quiet week stays quiet.

"New" means created at or after --since (the workflow passes its own start
time), so each draft is reported by the run that made it, and only once.

Env: DATABASE_URL, RESEND_API_KEY, FLOOR_REVIEW_EMAIL_TO, and optionally
ON_THE_RECORD_SITE_URL (default https://ontherecord.empowered.vote).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

DEFAULT_SITE_URL = "https://ontherecord.empowered.vote"
SENDER = "Empowered Vote <noreply@empowered.vote>"
RESEND_URL = "https://api.resend.com/emails"

# A failed draft with fewer speakers than this is treated as a pro forma day.
# Measured on the Sep-Dec 2026 drafts: every pro forma day had 3-4 speakers;
# the smallest real session had 37.
PRO_FORMA_MAX_SPEAKERS = 9

READY_VERDICTS = ("review", "pass")


@dataclass(frozen=True)
class Draft:
    id: str
    slug: str
    title: str
    date: str
    created_at: _dt.datetime
    speaker_count: int
    segment_count: int
    gate_verdict: Optional[str]
    gate_coverage: Optional[float]

    @property
    def ready(self) -> bool:
        return self.gate_verdict in READY_VERDICTS

    @property
    def pro_forma(self) -> bool:
        return not self.ready and (self.speaker_count or 0) <= PRO_FORMA_MAX_SPEAKERS


@dataclass(frozen=True)
class Digest:
    new_ready: list[Draft]
    new_failed: list[Draft]
    waiting_ready: int  # every ready draft still waiting, new or old

    @property
    def should_send(self) -> bool:
        return bool(self.new_ready or self.new_failed)


def fetch_floor_drafts(*, connect: Optional[Callable] = None) -> list[Draft]:
    """Every draft House-floor meeting, newest session first."""
    import psycopg2
    from src.publish import _require_db_url

    conn = (connect or psycopg2.connect)(_require_db_url())
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, slug, title, date, created_at, speaker_count,
                       segment_count, processing_metadata
                  FROM meetings.meetings
                 WHERE status = 'draft' AND slug LIKE '%%-house-floor%%'
                 ORDER BY date DESC
                """
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    out = []
    for mid, slug, title, date, created, spk, seg, pmeta in rows:
        pmeta = pmeta or {}
        out.append(Draft(
            id=str(mid), slug=slug, title=title or slug, date=str(date),
            created_at=created, speaker_count=spk or 0, segment_count=seg or 0,
            gate_verdict=pmeta.get("gate_verdict"),
            gate_coverage=pmeta.get("gate_coverage"),
        ))
    return out


def build_digest(drafts: list[Draft], since: _dt.datetime) -> Digest:
    new = [d for d in drafts if d.created_at >= since]
    return Digest(
        new_ready=[d for d in new if d.ready],
        new_failed=[d for d in new if not d.ready and not d.pro_forma],
        waiting_ready=sum(1 for d in drafts if d.ready),
    )


def _label(d: Draft) -> str:
    day = _dt.date.fromisoformat(d.date).strftime("%a %b %-d, %Y")
    cov = f"{d.gate_coverage:.0%}" if d.gate_coverage is not None else "unknown"
    return f"{day}: {d.speaker_count} speakers, {cov} matched to the Congressional Record"


def render_email(digest: Digest, site_url: str) -> tuple[str, str, str]:
    """(subject, html, text) for the digest."""
    site = site_url.rstrip("/")
    queue_url = f"{site}/admin/floor/"

    def link(d: Draft) -> str:
        return f"{site}/admin/meetings/{d.id}"

    n = len(digest.new_ready)
    parts = []
    if n:
        parts.append(f"{n} new session{'s' if n != 1 else ''} to review")
    if digest.new_failed:
        f = len(digest.new_failed)
        parts.append(f"{f} failed")
    subject = "House floor: " + ", ".join(parts)

    text = []
    body = []
    if digest.new_ready:
        text.append("Ready to review:")
        body.append("<p><strong>Ready to review</strong></p><ul>")
        for d in digest.new_ready:
            text.append(f"  - {_label(d)}\n    {link(d)}")
            body.append(f'<li><a href="{html.escape(link(d))}">{html.escape(_label(d))}</a></li>')
        body.append("</ul>")
    if digest.new_failed:
        text.append("\nFailed the automatic check (real sessions, worth a look):")
        body.append("<p><strong>Failed the automatic check</strong> "
                    "(real sessions, worth a look)</p><ul>")
        for d in digest.new_failed:
            text.append(f"  - {_label(d)}\n    {link(d)}")
            body.append(f'<li><a href="{html.escape(link(d))}">{html.escape(_label(d))}</a></li>')
        body.append("</ul>")
    w = digest.waiting_ready
    waiting = f"{w} session{'s' if w != 1 else ''} in total waiting for review."
    text.append(f"\n{waiting}\nReview queue: {queue_url}")
    body.append(f'<p>{waiting} <a href="{html.escape(queue_url)}">Open the review queue</a>.</p>')
    return subject, "\n".join(body), "\n".join(text)


def send_email(*, api_key: str, to: str, subject: str, html_body: str, text: str,
               opener: Callable = urllib.request.urlopen) -> None:
    payload = json.dumps({
        "from": SENDER, "to": [to], "subject": subject,
        "html": html_body, "text": text,
    }).encode()
    req = urllib.request.Request(RESEND_URL, data=payload, method="POST", headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        # Resend sits behind Cloudflare, which rejects Python's default agent.
        "User-Agent": "on-the-record-floor-notify/1.0",
    })
    try:
        with opener(req, timeout=30) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"Resend returned HTTP {resp.status}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Resend returned HTTP {e.code}: {e.read().decode(errors='replace')}") from e


def _parse_since(value: str) -> _dt.datetime:
    since = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if since.tzinfo is None:
        since = since.replace(tzinfo=_dt.timezone.utc)
    return since


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--since", required=True,
                   help="ISO time; drafts created at or after it count as new")
    p.add_argument("--dry-run", action="store_true",
                   help="print the email instead of sending it")
    args = p.parse_args(argv)

    digest = build_digest(fetch_floor_drafts(), _parse_since(args.since))
    if not digest.should_send:
        print("No new floor sessions need review; no email sent.")
        return 0

    site = os.environ.get("ON_THE_RECORD_SITE_URL") or DEFAULT_SITE_URL
    subject, html_body, text = render_email(digest, site)
    if args.dry_run:
        print(f"Subject: {subject}\n\n{text}")
        return 0

    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    to = os.environ.get("FLOOR_REVIEW_EMAIL_TO", "").strip()
    if not api_key or not to:
        print("RESEND_API_KEY or FLOOR_REVIEW_EMAIL_TO is not set; cannot send.",
              file=sys.stderr)
        return 1
    send_email(api_key=api_key, to=to, subject=subject, html_body=html_body, text=text)
    print(f"Sent: {subject}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
