from __future__ import annotations

from gui.workspace import default_tab_for_stage


def test_default_tab_progress_until_identified():
    assert default_tab_for_stage(0) == "progress"
    assert default_tab_for_stage(3) == "progress"


def test_default_tab_review_once_identified():
    # Stage 4 == "Identified — ready to review" (gui.models._STAGE_LABELS).
    assert default_tab_for_stage(4) == "review"
    assert default_tab_for_stage(7) == "review"


from gui.workspace import panel_context


def test_panel_context_none_for_unknown_panel_or_meeting(tmp_meetings_dir):
    assert panel_context("bogus", "x") is None
    assert panel_context("review", "../escape") is None      # unsafe id
    assert panel_context("review", "ghost") is None          # no such meeting


def test_panel_context_progress_needs_only_the_dir(tagged_meeting_dir, tmp_meetings_dir):
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=1)
    ctx = panel_context("progress", "2026-02-04-council")
    assert ctx["active_tab"] == "progress"
    assert ctx["meeting_id"] == "2026-02-04-council"
    assert ("diarize" in ctx["redo_stages"]) and ctx["stages"]  # stepper + redo data present


def test_panel_context_review_not_ready_before_identify(tagged_meeting_dir, tmp_meetings_dir):
    # completed_stage 2, no transcript_named.json -> placeholder, not None.
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=2)
    ctx = panel_context("review", "2026-02-04-council")
    assert ctx is not None
    # Message is non-empty and mentions the current stage label (not hard-coded wording).
    from gui.models import stage_label
    assert ctx.get("not_ready") and stage_label(2) in ctx["not_ready"]


def test_panel_context_review_points_to_web_review(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    # Speakers are reviewed in the web admin panel (Mac review retired 2026-12-07).
    import gui.publish_api as pub
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    monkeypatch.delenv("ON_THE_RECORD_SITE_URL", raising=False)
    monkeypatch.setattr(pub, "meeting_published_id", lambda mid: "uuid-123")
    ctx = panel_context("review", "2026-02-04-council")
    assert ctx["web_review_url"] == "https://ontherecord.empowered.vote/admin/meetings/uuid-123"
    monkeypatch.setattr(pub, "meeting_published_id", lambda mid: None)
    assert panel_context("review", "2026-02-04-council")["web_review_url"] is None


def test_web_review_url_honours_the_site_override(monkeypatch):
    from gui.workspace import web_review_url
    monkeypatch.setenv("ON_THE_RECORD_SITE_URL", "http://localhost:3000/")
    assert web_review_url("abc") == "http://localhost:3000/admin/meetings/abc"


def test_panel_context_details_and_publish(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    import gui.publish_api as pub
    monkeypatch.setattr(pub, "meeting_published_id", lambda mid: None)
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=5)
    _write_meeting(mdir)

    d = panel_context("details", "2026-02-04-council")
    assert d["m"].city == "Bloomington" and "council" in d["event_kinds"]

    p = panel_context("publish", "2026-02-04-council")
    assert "review_status" in p and p["already_published"] is False


from gui.workspace import header_context


def test_header_context_none_for_unknown(tmp_meetings_dir):
    assert header_context("ghost") is None


def test_header_context_prestage4(tagged_meeting_dir, tmp_meetings_dir):
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=2)
    h = header_context("2026-02-04-council")
    assert h["completed_stage"] == 2
    assert h["display_name"]                  # falls back to city/type/id
    assert h["is_live"] is None               # unknown unless caller passes it


def test_header_context_when_ready(tagged_meeting_dir, tmp_meetings_dir):
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    h = header_context("2026-02-04-council", is_live=True)
    assert "attention_count" not in h         # the needs-attention dot went with Mac review
    assert h["is_live"] is True
    assert h["gate_badge"][0] in ("pass", "review", "failed", "none")


# --- Regression tests: malformed on-disk state must degrade, never raise. ---


def test_panel_context_review_malformed_transcript_is_not_ready(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "transcript_named.json").write_text("[]", encoding="utf-8")
    ctx = panel_context("review", "2026-02-04-council")
    assert ctx is not None
    assert ctx.get("not_ready") is None       # the review tab only links to the web now
    assert "web_review_url" in ctx


def test_panel_context_publish_malformed_transcript_is_not_ready(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=5)
    (mdir / "transcript_named.json").write_text("not json", encoding="utf-8")
    ctx = panel_context("publish", "2026-02-04-council")
    assert ctx is not None
    assert ctx.get("not_ready")


def test_panel_context_publish_malformed_pipeline_state_is_not_ready(tagged_meeting_dir, tmp_meetings_dir):
    # Valid transcript (so _load_meeting_ctx succeeds and we reach `PipelineState(ctx[1])`),
    # but a corrupt pipeline_state.json -- this is what actually exercises the new guard.
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=5)
    _write_meeting(mdir)
    (mdir / "pipeline_state.json").write_text("{ not json", encoding="utf-8")
    ctx = panel_context("publish", "2026-02-04-council")
    assert ctx is not None
    assert ctx.get("not_ready")


def test_header_context_malformed_pipeline_state_returns_none(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=2)
    (mdir / "pipeline_state.json").write_text("{ not json", encoding="utf-8")
    assert header_context("2026-02-04-council") is None


def test_header_context_non_dict_transcript_does_not_crash(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "transcript_named.json").write_text("[]", encoding="utf-8")
    h = header_context("2026-02-04-council")
    assert h is not None
    assert h["display_name"]  # falls back to city/type/id, not the (absent) title


from fastapi.testclient import TestClient
from gui.app import create_app


def test_workspace_shell_renders_active_panel(tagged_meeting_dir, tmp_meetings_dir):
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    client = TestClient(create_app())
    r = client.get("/meetings/2026-02-04-council")   # no ?tab -> default (review @ stage 4)
    assert r.status_code == 200
    assert 'class="tabstrip"' in r.text
    assert "Speakers are reviewed on the web" in r.text   # review panel rendered inline
    assert "Send it from the" in r.text and "?tab=publish" in r.text  # not on the site yet
    assert "workspace.js" in r.text


def test_workspace_shell_respects_tab_param(tagged_meeting_dir, tmp_meetings_dir):
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    body = TestClient(create_app()).get("/meetings/2026-02-04-council?tab=publish").text
    assert 'action="/meetings/2026-02-04-council/publish"' in body   # publish panel


def test_workspace_shell_404_unknown(tmp_meetings_dir):
    assert TestClient(create_app()).get("/meetings/ghost").status_code == 404


def test_panel_fragment_route(tagged_meeting_dir, tmp_meetings_dir):
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    client = TestClient(create_app())
    r = client.get("/meetings/2026-02-04-council/panel/review")
    assert r.status_code == 200
    assert "Speakers are reviewed on the web" in r.text
    assert "<html" not in r.text.lower()             # fragment only, no shell
    assert client.get("/meetings/2026-02-04-council/panel/bogus").status_code == 404
    assert client.get("/meetings/ghost/panel/review").status_code == 404


def test_status_endpoint_augments_run_status(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    import gui.publish_api as pub
    monkeypatch.setattr(pub, "meeting_published_id", lambda mid: None)
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    st = TestClient(create_app()).get("/meetings/2026-02-04-council/status").json()
    assert st["completed_stage"] == 4
    assert "attention_count" not in st
    assert "review_status" in st and "is_live" in st


def test_workspace_shell_bad_tab_falls_back(tagged_meeting_dir, tmp_meetings_dir):
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    r = TestClient(create_app()).get("/meetings/2026-02-04-council?tab=bogus")
    assert r.status_code == 200
    assert 'data-active-tab="review"' in r.text   # fell back to the stage-4 default


import pytest


@pytest.mark.parametrize("old,tab", [
    ("run", "progress"), ("review", "review"), ("edit", "details"), ("publish", "publish"),
])
def test_old_page_urls_redirect_to_workspace(tagged_meeting_dir, tmp_meetings_dir, old, tab):
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    client = TestClient(create_app())
    r = client.get(f"/meetings/2026-02-04-council/{old}", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == f"/meetings/2026-02-04-council?tab={tab}"


def test_workspace_js_wires_core_endpoints(tmp_meetings_dir):
    from pathlib import Path
    js = Path("gui/static/workspace.js").read_text()
    # tab swap + panel fetch
    assert "/panel/" in js
    # live status poll
    assert "/status" in js
    # the retired review screens' code is gone (moved to the web 2026-12-07)
    assert "/api/politicians/search" not in js
    assert "data-hls" not in js and "attn-dot" not in js
    # form interception opt-out
    assert "data-navigate" in js
    # inline publish-success line wired into the panel's result slot
    assert "publish-result" in js and "publish-form" in js


def test_retired_review_routes_are_gone(tagged_meeting_dir, tmp_meetings_dir):
    from tests.test_gui_meeting_files import _write_meeting
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    _write_meeting(mdir)
    c = TestClient(create_app())
    base = "/meetings/2026-02-04-council"
    for path in ("/speakers/SPEAKER_01/name", "/speakers/SPEAKER_01/link",
                 "/speakers/SPEAKER_01/merge", "/speakers/SPEAKER_01/enroll",
                 "/speakers/SPEAKER_01/accept-suggestion", "/accept-suggestions"):
        assert c.post(base + path, follow_redirects=False).status_code in (404, 405), path
    assert c.get(base + "/panel/review/card/SPEAKER_01").status_code == 404
    assert c.get("/api/politicians/search?q=ab").status_code == 404
    assert c.get("/floor").status_code == 404
    assert c.post("/floor/import", data={"slug": "x"}).status_code in (404, 405)
    assert 'id="attn-dot"' not in c.get(base).text


# ── Re-run ingestion (progress panel) ───────────────────────────────────────

def _record_launch(mdir, argv):
    import json
    (mdir / "gui_run.json").write_text(json.dumps(
        {"pid": 1, "cmd": ["py", "s", "--resume", mdir.name], "status": "running",
         "launch_cmd": argv}), encoding="utf-8")


def test_progress_panel_offers_reingest_when_audio_missing(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=0)
    _record_launch(mdir, ["py", "s", "--input", "https://youtu.be/Z", "--meeting-id", mdir.name])
    ctx = panel_context("progress", "2026-02-04-council")
    assert ctx["ingest_complete"] is False
    assert ctx["can_reingest"] is True


def test_progress_panel_hides_reingest_once_ingested(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=3)
    _record_launch(mdir, ["py", "s", "--input", "https://youtu.be/Z", "--meeting-id", mdir.name])
    ctx = panel_context("progress", "2026-02-04-council")
    assert ctx["ingest_complete"] is True
    assert ctx["can_reingest"] is False


def test_progress_panel_keeps_stage_actions_for_media_cleaned_meeting(tagged_meeting_dir, tmp_meetings_dir):
    """A finished meeting whose WAV was removed by cleanup must not be mistaken
    for a failed ingest and offered a re-download."""
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=7)
    _record_launch(mdir, ["py", "s", "--input", "https://youtu.be/Z", "--meeting-id", mdir.name])
    assert not (mdir / "audio.wav").exists()
    ctx = panel_context("progress", "2026-02-04-council")
    assert ctx["ingest_complete"] is True
    assert ctx["can_reingest"] is False


def test_progress_panel_cannot_reingest_legacy_meeting(tagged_meeting_dir, tmp_meetings_dir):
    """No recorded launch argv -> offer the explanation, not a broken button."""
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=0)
    ctx = panel_context("progress", "2026-02-04-council")
    assert ctx["ingest_complete"] is False
    assert ctx["can_reingest"] is False


def test_progress_page_renders_reingest_button(tagged_meeting_dir, tmp_meetings_dir):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=0)
    _record_launch(mdir, ["py", "s", "--input", "https://youtu.be/Z", "--meeting-id", mdir.name])
    body = TestClient(create_app()).get("/meetings/2026-02-04-council?tab=progress").text
    assert "/meetings/2026-02-04-council/reingest" in body
    assert "Re-run ingestion" in body
    # the stage actions can't work without audio.wav, so they must not be offered
    assert "/meetings/2026-02-04-council/redo" not in body
    assert "/meetings/2026-02-04-council/continue" not in body


def test_progress_page_keeps_stage_actions_once_ingested(tagged_meeting_dir, tmp_meetings_dir):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=3)
    body = TestClient(create_app()).get("/meetings/2026-02-04-council?tab=progress").text
    assert "/meetings/2026-02-04-council/redo" in body
    assert "/meetings/2026-02-04-council/continue" in body
    assert "Re-run ingestion" not in body


def test_reingest_route_404s_when_not_replayable(tagged_meeting_dir, tmp_meetings_dir):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=0)
    r = TestClient(create_app()).post("/meetings/2026-02-04-council/reingest",
                                      follow_redirects=False)
    assert r.status_code == 404
