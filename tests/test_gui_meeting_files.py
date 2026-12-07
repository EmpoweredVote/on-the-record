"""Meeting-file routes and read helpers the Mac GUI keeps after its speaker-review
screens were retired (2026-12-07): media, cleanup, delete and the shared loaders."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from gui.app import create_app
from gui.review_api import _load_meeting_ctx, find_meeting_media


def _write_meeting(mdir, *, clip_start=None):
    """Write a transcript_named.json with 2 speakers (one confident, one not)."""
    from src.models import Meeting, Segment, SpeakerMapping

    segs = [
        Segment(segment_id=0, start_time=10.0, end_time=70.0, speaker_label="SPEAKER_00",
                text="Good evening and welcome to the council meeting.", speaker_name="Mayor Johnson"),
        Segment(segment_id=1, start_time=80.0, end_time=95.0, speaker_label="SPEAKER_01",
                text="Point of order.", speaker_name=None),
    ]
    speakers = {
        "SPEAKER_00": SpeakerMapping(speaker_label="SPEAKER_00", speaker_name="Mayor Johnson",
                                     confidence=0.95, id_method="voice_profile"),
        "SPEAKER_01": SpeakerMapping(speaker_label="SPEAKER_01", speaker_name=None, confidence=0.0),
    }
    meeting = Meeting(meeting_id=mdir.name, city="Bloomington", date="2026-02-04",
                      meeting_type="Regular Session", event_kind="council",
                      segments=segs, speakers=speakers, clip_start_seconds=clip_start)
    (mdir / "transcript_named.json").write_text(json.dumps(meeting.to_dict()))



def test_find_meeting_media_prefers_video_then_audio(tmp_path):
    assert find_meeting_media(tmp_path) is None
    (tmp_path / "audio.wav").write_bytes(b"RIFF")
    assert find_meeting_media(tmp_path) == ("audio", "audio.wav")
    (tmp_path / "source.mp4").write_bytes(b"\x00\x00")
    assert find_meeting_media(tmp_path) == ("video", "source.mp4")



def test_media_route_serves_audio_with_range(tagged_meeting_dir, tmp_meetings_dir):
    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "audio.wav").write_bytes(b"0123456789")
    client = TestClient(create_app())

    full = client.get("/meetings/2026-02-04-council/media")
    assert full.status_code == 200
    assert full.content == b"0123456789"

    part = client.get("/meetings/2026-02-04-council/media", headers={"Range": "bytes=0-3"})
    assert part.status_code == 206
    assert part.content == b"0123"



def test_media_route_404_when_no_media(tagged_meeting_dir, tmp_meetings_dir):
    tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    client = TestClient(create_app())
    assert client.get("/meetings/2026-02-04-council/media").status_code == 404



def test_media_route_404_unsafe_id(tmp_meetings_dir):
    client = TestClient(create_app())
    assert client.get("/meetings/..%2Fx/media").status_code in (404, 400)



def test_load_meeting_ctx_returns_none_for_unsafe_or_missing(tmp_meetings_dir):
    assert _load_meeting_ctx("../x") is None
    assert _load_meeting_ctx("ghost") is None



def test_find_meeting_media_falls_back_to_opus(tmp_path):
    from gui.review_api import find_meeting_media

    (tmp_path / "audio.opus").write_bytes(b"OPUS")
    assert find_meeting_media(tmp_path) == ("audio", "audio.opus")
    # video still wins when present
    (tmp_path / "source.mp4").write_bytes(b"\x00")
    assert find_meeting_media(tmp_path) == ("video", "source.mp4")



def test_media_route_serves_opus_as_ogg(tagged_meeting_dir, tmp_meetings_dir):
    from fastapi.testclient import TestClient
    from gui.app import create_app

    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "audio.opus").write_bytes(b"OPUSBYTES")
    client = TestClient(create_app())

    resp = client.get("/meetings/2026-02-04-council/media")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/ogg")
    assert resp.content == b"OPUSBYTES"



def test_cleanup_route_removes_media(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    from src import cleanup

    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "transcript_named.json").write_text("{}")
    (mdir / "audio.wav").write_bytes(b"0" * 1000)
    (mdir / "source.mp4").write_bytes(b"0" * 4000)
    monkeypatch.setattr(cleanup, "compress_audio_to_opus",
                        lambda w, o, bitrate="32k": (Path(o).write_bytes(b"OPUS"), Path(o))[1])

    client = TestClient(create_app())
    resp = client.post("/meetings/2026-02-04-council/cleanup", follow_redirects=False)
    assert resp.status_code == 303
    assert not (mdir / "source.mp4").exists()
    assert (mdir / "audio.opus").exists()



def test_cleanup_route_404_for_unsafe_id(tmp_meetings_dir):
    from fastapi.testclient import TestClient
    from gui.app import create_app

    client = TestClient(create_app())
    assert client.post("/meetings/..%2Fescape/cleanup", follow_redirects=False).status_code == 404



def test_cleanup_all_route_redirects(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    from src import cleanup

    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "transcript_named.json").write_text("{}")
    (mdir / "audio.wav").write_bytes(b"0" * 1000)
    (mdir / "source.mp4").write_bytes(b"0" * 4000)
    monkeypatch.setattr(cleanup, "compress_audio_to_opus",
                        lambda w, o, bitrate="32k": (Path(o).write_bytes(b"OPUS"), Path(o))[1])

    client = TestClient(create_app())
    resp = client.post("/cleanup-all", follow_redirects=False)
    assert resp.status_code == 303
    assert not (mdir / "source.mp4").exists()



def test_delete_route_purges_on_matching_slug(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    from src import purge

    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    (mdir / "transcript_named.json").write_text("{}")
    monkeypatch.setattr(purge, "_db_url", lambda: None)
    monkeypatch.setattr(purge, "_profile_contaminated", lambda slug: False)

    client = TestClient(create_app())
    resp = client.post("/meetings/2026-02-04-council/delete",
                       data={"confirm_slug": "2026-02-04-council"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    assert not mdir.exists()



def test_delete_route_noop_on_mismatched_slug(tagged_meeting_dir, tmp_meetings_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from gui.app import create_app
    from src import purge

    mdir = tagged_meeting_dir("x", meeting_id="2026-02-04-council", completed_stage=4)
    monkeypatch.setattr(purge, "_db_url", lambda: None)

    client = TestClient(create_app())
    resp = client.post("/meetings/2026-02-04-council/delete",
                       data={"confirm_slug": "WRONG"}, follow_redirects=False)
    assert resp.status_code == 303
    assert mdir.exists()  # nothing deleted



def test_delete_route_404_for_unsafe_id(tmp_meetings_dir):
    from fastapi.testclient import TestClient
    from gui.app import create_app

    client = TestClient(create_app())
    assert client.post("/meetings/..%2Fx/delete",
                       data={"confirm_slug": "x"}, follow_redirects=False).status_code == 404


