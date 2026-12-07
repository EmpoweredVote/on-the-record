"""Name lookup on the Mac GUI. Suggestions are accepted in the web review now
(the Mac review screens were retired 2026-12-07); the Mac keeps only the
"Re-run name lookup" action, on the Progress tab, because it needs this Mac's login."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient


def _rec(label, prefill=None, **lk):
    base = {"name": prefill or "Rachel Sample", "source": "web", "verified": bool(prefill),
            "politician_id": None, "local_slug": None, "url": "https://x.org/a" if prefill else None,
            "affiliation": None, "reason": None if prefill else "different name returned"}
    base.update(lk)
    return {"label": label, "tier": "strong", "role": "presenter", "titled": False, "partial": False,
            "conflict": None, "spoken_name": "Rachel Sample", "prefill_name": prefill,
            "evidence": [{"kind": "E1", "quote": "My name is Rachel Sample"}], "lookup": base}


@pytest.fixture
def meeting(tmp_path, monkeypatch):
    monkeypatch.setattr("src.config.MEETINGS_DIR", tmp_path)
    monkeypatch.setattr("src.config.CONFIG_DIR", tmp_path / "cfg")
    d = tmp_path / "m1"
    d.mkdir()
    segs = [{"segment_id": i, "start_time": i * 10, "end_time": i * 10 + 9, "speaker_label": lab, "text": "hello there"}
            for i, lab in enumerate(["W", "V", "N"])]
    (d / "transcript_named.json").write_text(json.dumps({
        "meeting_id": "m1", "city": "Indianapolis", "date": "2026-01-14", "meeting_type": "Hearing",
        "event_kind": "council", "segments": segs,
        "speakers": {"N": {"speaker_label": "N", "speaker_name": "Liz Brown", "id_method": "human_review",
                           "confidence": 1.0}}}))
    (d / "name_suggestions.json").write_text(json.dumps({"warnings": ["Claude CLI cannot run lookups — run `claude-ev`, then /login"],
        "suggestions": [_rec("W", "Rachael Sample"), _rec("V"), _rec("N", "Someone Else")]}))
    return d


def test_launch_suggest_names_spawns_lookup(meeting):
    from gui import runner

    seen = []

    class FakeProc:
        pid = 4242

        def poll(self):
            return None

    def fake_popen(cmd, **kw):
        seen.append(cmd)
        return FakeProc()

    try:
        assert runner.launch_suggest_names("m1", python_exe="py", script="run_local.py", popen=fake_popen) == "m1"
        assert seen == [["py", "run_local.py", "--suggest-names", "m1"]]
        # A run still in progress for this meeting is never clobbered.
        assert runner.launch_suggest_names("m1", python_exe="py", script="run_local.py", popen=fake_popen) is None
        assert len(seen) == 1
    finally:
        runner._RUNS.pop("m1", None)
    assert runner.launch_suggest_names("ghost", python_exe="py", script="s", popen=fake_popen) is None
    assert runner.launch_suggest_names("../x", python_exe="py", script="s", popen=fake_popen) is None


def test_rerun_refused_while_a_run_is_live(meeting, monkeypatch):
    from gui import runner
    from gui.app import create_app

    launched = []
    monkeypatch.setattr(runner, "run_is_live", lambda mid: True)
    monkeypatch.setattr(runner, "_spawn", lambda *a, **k: launched.append(a) or "m1")
    r = TestClient(create_app()).post("/meetings/m1/suggest-names", follow_redirects=False)
    assert r.status_code == 409 and launched == []
    assert runner.launch_suggest_names("m1", python_exe="py", script="s") is None


def test_review_notice_flows_through_redirect_and_is_escaped(meeting):
    from gui.app import create_app

    (meeting / "pipeline_state.json").write_text(json.dumps({"completed_stage": 4}))
    c = TestClient(create_app())
    r = c.get("/meetings/m1/review?notice=Accepted+1%3A+W+<b>x</b>", follow_redirects=False)
    assert "notice=" in r.headers["location"]
    html = c.get(r.headers["location"]).text
    assert "Accepted 1: W &lt;b&gt;x&lt;/b&gt;" in html


def test_rerun_route_starts_lookup_and_returns_to_progress(meeting, monkeypatch):
    from gui import runner
    from gui.app import create_app

    launched = []
    monkeypatch.setattr(runner, "launch_suggest_names", lambda mid, **kw: launched.append(mid) or mid)
    r = TestClient(create_app()).post("/meetings/m1/suggest-names", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/meetings/m1?tab=progress"
    assert launched == ["m1"]
    monkeypatch.setattr(runner, "launch_suggest_names", lambda mid, **kw: None)
    assert TestClient(create_app()).post("/meetings/ghost/suggest-names",
                                         follow_redirects=False).status_code == 404


def test_rerun_button_is_on_the_progress_tab(meeting):
    from gui.app import create_app

    (meeting / "pipeline_state.json").write_text(json.dumps({"completed_stage": 4}))
    (meeting / "audio.wav").write_bytes(b"0")
    html = TestClient(create_app()).get("/meetings/m1?tab=progress").text
    assert 'action="/meetings/m1/suggest-names"' in html
    assert "data-rerun-names" in html and 'class="rerun-msg"' in html


def test_workspace_js_reruns_in_background_and_reloads_progress():
    from pathlib import Path

    js = Path("gui/static/workspace.js").read_text()
    assert "data-rerun-names" in js and "rerunNames" in js
    assert "409" in js and "/status" in js and 'loadPanel("progress"' in js
