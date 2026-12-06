import datetime as dt
import json

import pytest

from src import floor_review_notify as n

SINCE = dt.datetime(2026, 12, 5, 13, 0, tzinfo=dt.timezone.utc)
BEFORE = SINCE - dt.timedelta(days=7)
AFTER = SINCE + dt.timedelta(hours=2)


def draft(date, *, created=AFTER, verdict="review", speakers=40, coverage=0.5):
    return n.Draft(
        id=f"id-{date}", slug=f"{date}-house-floor", title=f"Day {date}",
        date=date, created_at=created, speaker_count=speakers, segment_count=100,
        gate_verdict=verdict, gate_coverage=coverage,
    )


def test_new_ready_and_real_failures_are_reported():
    drafts = [
        draft("2026-12-03"),
        draft("2026-12-02", verdict="failed", speakers=74, coverage=0.0),
        draft("2026-12-04", verdict="failed", speakers=3, coverage=0.0),  # pro forma
        draft("2026-11-19", created=BEFORE),  # old, still waiting
    ]
    d = n.build_digest(drafts, SINCE)
    assert [x.date for x in d.new_ready] == ["2026-12-03"]
    assert [x.date for x in d.new_failed] == ["2026-12-02"]
    assert d.waiting_ready == 2
    assert d.should_send


def test_quiet_when_only_pro_forma_or_old_drafts():
    drafts = [
        draft("2026-12-04", verdict="failed", speakers=3),
        draft("2026-11-19", created=BEFORE),
    ]
    assert not n.build_digest(drafts, SINCE).should_send


def test_pass_verdict_counts_as_ready():
    assert draft("2026-12-03", verdict="pass").ready


def test_email_lists_links_and_total():
    d = n.build_digest([
        draft("2026-12-03"),
        draft("2026-12-02", verdict="failed", speakers=74, coverage=0.0),
        draft("2026-11-19", created=BEFORE),
    ], SINCE)
    subject, html_body, text = n.render_email(d, "https://example.org/")
    assert subject == "House floor: 1 new session to review, 1 failed"
    assert "https://example.org/admin/meetings/id-2026-12-03" in text
    assert "https://example.org/admin/meetings/id-2026-12-02" in html_body
    assert "Thu Dec 3, 2026: 40 speakers, 50% matched" in text
    assert "2 sessions in total waiting for review." in text
    assert "https://example.org/admin/floor/" in html_body


def test_send_email_posts_to_resend():
    seen = {}

    class Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def opener(req, timeout):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["body"] = json.loads(req.data)
        return Resp()

    n.send_email(api_key="k", to="a@b.c", subject="s", html_body="<p>h</p>",
                 text="t", opener=opener)
    assert seen["url"] == n.RESEND_URL
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["to"] == ["a@b.c"]
    assert seen["body"]["from"] == n.SENDER


def test_parse_since_accepts_github_style_z():
    assert n._parse_since("2026-12-05T13:00:00Z") == SINCE


def test_main_without_key_fails_loudly(monkeypatch):
    monkeypatch.setattr(n, "fetch_floor_drafts", lambda: [draft("2026-12-03")])
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("FLOOR_REVIEW_EMAIL_TO", "a@b.c")
    assert n.main(["--since", "2026-12-05T13:00:00Z"]) == 1
