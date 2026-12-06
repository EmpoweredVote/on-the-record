import json
from unittest.mock import MagicMock

import pytest

from src import review_cloud
from src.review_cloud import ReviewUploadError, upload_review_audio, upload_review_files


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co/")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-key")


def _ok():
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status.return_value = None
    return resp


def test_uploads_only_existing_files(tmp_path, monkeypatch):
    (tmp_path / "diarization.json").write_text('{"a": 1}')
    (tmp_path / "quality.json").write_text('{"b": 2}')
    post = MagicMock(return_value=_ok())
    monkeypatch.setattr(review_cloud.requests, "post", post)

    names = upload_review_files(tmp_path, "uuid-1")

    assert names == ["diarization.json", "quality.json"]
    urls = [c.args[0] for c in post.call_args_list]
    assert urls == [
        "https://example.supabase.co/storage/v1/object/meeting-review/uuid-1/diarization.json",
        "https://example.supabase.co/storage/v1/object/meeting-review/uuid-1/quality.json",
    ]


def test_sends_both_auth_headers(tmp_path, monkeypatch):
    (tmp_path / "diarization.json").write_text("{}")
    post = MagicMock(return_value=_ok())
    monkeypatch.setattr(review_cloud.requests, "post", post)

    upload_review_files(tmp_path, "uuid-1")

    headers = post.call_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer test-key"
    assert headers["apikey"] == "test-key"
    assert headers["x-upsert"] == "true"
    assert headers["Content-Type"] == "application/json"


def test_raises_on_http_error(tmp_path, monkeypatch):
    (tmp_path / "diarization.json").write_text("{}")
    resp = MagicMock()
    resp.status_code = 400
    resp.text = "bad bucket"
    monkeypatch.setattr(review_cloud.requests, "post", MagicMock(return_value=resp))

    with pytest.raises(ReviewUploadError, match="diarization.json"):
        upload_review_files(tmp_path, "uuid-1")


def test_raises_on_missing_env(tmp_path, monkeypatch):
    (tmp_path / "diarization.json").write_text("{}")
    monkeypatch.delenv("SUPABASE_URL")
    post = MagicMock()
    monkeypatch.setattr(review_cloud.requests, "post", post)

    with pytest.raises(ReviewUploadError, match="SUPABASE_URL"):
        upload_review_files(tmp_path, "uuid-1")
    post.assert_not_called()


def test_embeddings_nan_becomes_null(tmp_path, monkeypatch):
    (tmp_path / "embeddings.json").write_text(
        '{"SPEAKER_00": [1.0, NaN, Infinity, -Infinity, 2.5]}'
    )
    post = MagicMock(return_value=_ok())
    monkeypatch.setattr(review_cloud.requests, "post", post)

    upload_review_files(tmp_path, "uuid-1")

    body = post.call_args.kwargs["data"]
    text = body.decode() if isinstance(body, bytes) else body
    assert "NaN" not in text and "Infinity" not in text

    def reject(tok):
        raise AssertionError(f"non-standard token {tok}")

    assert json.loads(text, parse_constant=reject) == {
        "SPEAKER_00": [1.0, None, None, None, 2.5]
    }


def test_upload_audio(tmp_path, monkeypatch):
    audio = tmp_path / "audio.opus"
    audio.write_bytes(b"OggS")
    post = MagicMock(return_value=_ok())
    monkeypatch.setattr(review_cloud.requests, "post", post)

    assert upload_review_audio(audio, "uuid-1") is True
    assert post.call_args.args[0].endswith("/meeting-review/uuid-1/audio.opus")
    assert post.call_args.kwargs["headers"]["Content-Type"] == "audio/ogg"


def test_publish_meeting_records_false_on_upload_error(monkeypatch, tmp_path, capsys):
    import src.publish as publish
    from src import config
    from src.models import Meeting
    from tests.test_publish import _stub_publish_db

    _stub_publish_db(monkeypatch, publish)
    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    (tmp_path / "m1").mkdir()
    (tmp_path / "m1" / "diarization.json").write_text("{}")
    monkeypatch.setattr(
        review_cloud, "upload_review_files",
        MagicMock(side_effect=ReviewUploadError("boom")),
    )
    recorded = []
    monkeypatch.setattr(
        publish, "_record_review_files_uploaded",
        lambda db_url, uuid, ok: recorded.append((uuid, ok)),
    )

    result = publish.publish_meeting(Meeting(meeting_id="m1", city="X", date="2026-04-01"), None)

    assert result.meeting_id == "m1"
    assert recorded == [("muid", False)]
    assert "m1" in capsys.readouterr().out


# ---- apply_approved_reviews (Task 9) ----

_REVIEW_COLS = (
    "label", "status", "speaker_status", "display_name",
    "politician_id", "politician_slug", "local_slug",
)


class _FakeCur:
    def __init__(self, rows=None, select_error=None):
        self.rows = rows or []
        self.select_error = select_error
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))
        if "FROM meetings.speaker_reviews" in sql and self.select_error:
            raise self.select_error

    def fetchall(self):
        return self.rows


def _meeting_with(label="SPEAKER_00", name="Local Name"):
    from src.models import Meeting, Segment, SpeakerMapping

    m = Meeting(meeting_id="m1", city="X", date="2026-04-01")
    m.speakers = {label: SpeakerMapping(speaker_label=label, speaker_name=name,
                                        confidence=0.4, id_method="llm", needs_review=True)}
    m.segments = [Segment(segment_id=1, start_time=0, end_time=1, speaker_label=label,
                          text="hi", speaker_name=name)]
    return m


def test_approved_name_survives_a_different_local_name():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    cur = _FakeCur([("SPEAKER_00", "approved", None, "Web Name", "pid-1", "web-name", "web-local")])

    out = apply_approved_reviews(cur, m, "uuid-1")

    sp = m.speakers["SPEAKER_00"]
    assert (sp.speaker_name, sp.politician_id, sp.politician_slug, sp.local_slug) == (
        "Web Name", "pid-1", "web-name", "web-local")
    assert sp.id_method == "human_review" and sp.confidence == 1.0 and sp.needs_review is False
    assert sp.speaker_status is None
    assert m.segments[0].speaker_name == "Web Name"
    assert out == {"applied": ["SPEAKER_00"], "reset": [], "back_to_draft": False}


def test_approved_non_speaker_status_is_applied():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    cur = _FakeCur([("SPEAKER_00", "approved", "non_speaker", None, None, None, None)])
    apply_approved_reviews(cur, m, "uuid-1")
    assert m.speakers["SPEAKER_00"].speaker_status == "non_speaker"
    assert m.speakers["SPEAKER_00"].politician_id is None


def test_proposed_review_is_not_applied():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    cur = _FakeCur([("SPEAKER_00", "proposed", None, "Nope", None, None, None)])
    out = apply_approved_reviews(cur, m, "uuid-1")
    assert m.speakers["SPEAKER_00"].speaker_name == "Local Name"
    assert out == {"applied": [], "reset": [], "back_to_draft": False}


def test_vanished_label_resets_to_proposed_and_forces_draft():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with(label="SPEAKER_01")
    cur = _FakeCur([("SPEAKER_00", "approved", None, "Gone", None, None, None)])

    out = apply_approved_reviews(cur, m, "uuid-1")

    assert out == {"applied": [], "reset": ["SPEAKER_00"], "back_to_draft": True}
    updates = [c for c in cur.calls if c[0].startswith("UPDATE meetings.speaker_reviews")]
    assert len(updates) == 1
    assert "status = 'proposed'" in updates[0][0]
    assert "approved_by = NULL" in updates[0][0]
    assert "uuid-1" in updates[0][1] and "SPEAKER_00" in updates[0][1]
    assert m.speakers["SPEAKER_01"].speaker_name == "Local Name"


def test_no_reviews_leaves_meeting_unchanged():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    out = apply_approved_reviews(_FakeCur([]), m, "uuid-1")
    assert out == {"applied": [], "reset": [], "back_to_draft": False}
    assert m.speakers["SPEAKER_00"].speaker_name == "Local Name"


def test_missing_table_is_treated_as_no_reviews_and_rolls_back_savepoint():
    import psycopg2.errors
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    cur = _FakeCur(select_error=psycopg2.errors.UndefinedTable("no relation"))

    out = apply_approved_reviews(cur, m, "uuid-1")

    assert out == {"applied": [], "reset": [], "back_to_draft": False}
    sqls = [c[0] for c in cur.calls]
    assert sqls[0].startswith("SAVEPOINT")
    assert any(s.startswith("ROLLBACK TO SAVEPOINT") for s in sqls)
    assert m.speakers["SPEAKER_00"].speaker_name == "Local Name"


def _publish_with(monkeypatch, tmp_path, review_result):
    import src.publish as publish
    from src import config, review_cloud
    from src.models import Meeting
    from tests.test_publish import _stub_publish_db

    _stub_publish_db(monkeypatch, publish)
    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    monkeypatch.setattr(review_cloud, "apply_approved_reviews",
                        lambda cur, m, uid: review_result)
    executed = []

    # _stub_publish_db's cursor swallows execute; wrap connect to record
    orig_connect = publish.psycopg2.connect

    def connect(*a, **k):
        conn = orig_connect(*a, **k)
        cur_factory = conn.cursor

        class _Rec:
            def __init__(s, c): s.c = c
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def execute(s, sql, params=None): executed.append((" ".join(sql.split()), params))
            def fetchone(s): return s.c.fetchone()
            def fetchall(s): return s.c.fetchall()
        conn.cursor = lambda: _Rec(cur_factory())
        return conn
    monkeypatch.setattr(publish.psycopg2, "connect", connect)
    monkeypatch.setattr(publish, "_upload_review_files_for", lambda *a, **k: None)
    publish.publish_meeting(Meeting(meeting_id="m1", city="X", date="2026-04-01"), None)
    return executed


def test_publish_sets_draft_when_reviews_reset(monkeypatch, tmp_path):
    executed = _publish_with(monkeypatch, tmp_path,
                             {"applied": [], "reset": ["S0"], "back_to_draft": True})
    drafts = [e for e in executed if "SET status = 'draft'" in e[0]]
    assert len(drafts) == 1 and drafts[0][1] == ("muid",)


def test_publish_does_not_set_draft_otherwise(monkeypatch, tmp_path):
    executed = _publish_with(monkeypatch, tmp_path,
                             {"applied": [], "reset": [], "back_to_draft": False})
    assert not [e for e in executed if "SET status = 'draft'" in e[0]]


def test_empty_upload_records_false(monkeypatch, tmp_path):
    import src.publish as publish
    from src import config
    from src.models import Meeting

    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    (tmp_path / "m1").mkdir()
    monkeypatch.setattr(review_cloud, "upload_review_files", MagicMock(return_value=[]))
    recorded = []
    monkeypatch.setattr(publish, "_record_review_files_uploaded",
                        lambda db_url, uuid, ok: recorded.append((uuid, ok)))

    publish._upload_review_files_for("db", Meeting(meeting_id="m1", city="X", date="2026-04-01"), "muid", None)

    assert recorded == [("muid", False)]


def test_missing_meeting_dir_records_false(monkeypatch, tmp_path):
    import src.publish as publish
    from src import config
    from src.models import Meeting

    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    recorded = []
    monkeypatch.setattr(publish, "_record_review_files_uploaded",
                        lambda db_url, uuid, ok: recorded.append((uuid, ok)))

    publish._upload_review_files_for("db", Meeting(meeting_id="m1", city="X", date="2026-04-01"), "muid", None)

    assert recorded == [("muid", False)]


def _approved_cur(label, name, local_slug=None, pol_id=None, pol_slug=None):
    return _FakeCur([(label, "approved", None, name, pol_id, pol_slug, local_slug)])


def test_overlay_drops_local_role_when_local_slug_changes():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    m.speakers["SPEAKER_00"].local_slug = "other-person"
    m.speakers["SPEAKER_00"].local_role = "public_comment"
    apply_approved_reviews(_approved_cur("SPEAKER_00", "Jane Staff", "jane-staff"), m, "u")
    assert m.speakers["SPEAKER_00"].local_role is None


def test_overlay_keeps_local_role_when_same_local_slug():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with()
    m.speakers["SPEAKER_00"].local_slug = "jane-staff"
    m.speakers["SPEAKER_00"].local_role = "staff"
    apply_approved_reviews(_approved_cur("SPEAKER_00", "Jane Staff", "jane-staff"), m, "u")
    assert m.speakers["SPEAKER_00"].local_role == "staff"


def test_overlay_drops_local_role_for_politician_or_no_local_slug():
    from src.review_cloud import apply_approved_reviews

    for cur in (_approved_cur("SPEAKER_00", "X", "jane-staff", pol_id="p"),
                _approved_cur("SPEAKER_00", "X", None)):
        m = _meeting_with()
        m.speakers["SPEAKER_00"].local_slug = "jane-staff"
        m.speakers["SPEAKER_00"].local_role = "staff"
        apply_approved_reviews(cur, m, "u")
        assert m.speakers["SPEAKER_00"].local_role is None


def test_local_people_upsert_never_overwrites_role_with_null():
    import src.publish as publish
    from src.models import SpeakerMapping

    m = _meeting_with()
    m.speakers["SPEAKER_00"].local_slug = "jane-staff"
    m.speakers["SPEAKER_00"].local_role = None
    cur = _FakeCur()
    publish._upsert_local_people(cur, m)
    sql = cur.calls[0][0]
    assert "role = COALESCE(EXCLUDED.role, meetings.local_people.role)" in sql
    assert cur.calls[0][1][2] is None


def _publish_dup_case(monkeypatch, tmp_path, rows, speakers):
    import src.publish as publish
    from src import config
    from src.models import Meeting, SpeakerMapping
    from tests.test_publish import _stub_publish_db

    _stub_publish_db(monkeypatch, publish)
    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    monkeypatch.setattr(publish, "_upload_review_files_for", lambda *a, **k: None)
    real_apply = review_cloud.apply_approved_reviews
    monkeypatch.setattr(review_cloud, "apply_approved_reviews",
                        lambda cur, m, uid: real_apply(_FakeCur(rows), m, uid))
    m = Meeting(meeting_id="m1", city="X", date="2026-04-01")
    m.speakers = {l: SpeakerMapping(speaker_label=l, speaker_name=n) for l, n in speakers.items()}
    return publish, m


def test_overlay_creating_duplicate_name_is_refused(monkeypatch, tmp_path):
    import pytest

    rows = [("SPEAKER_00", "approved", None, "Jane Doe", None, None, None)]
    publish, m = _publish_dup_case(monkeypatch, tmp_path, rows,
                                   {"SPEAKER_00": "Someone Else", "SPEAKER_04": "Jane Doe"})
    with pytest.raises(ValueError, match="Cannot publish"):
        publish.publish_meeting(m, None)


def test_overlay_that_fixes_duplicate_name_is_published(monkeypatch, tmp_path):
    rows = [("SPEAKER_01", "approved", None, "John Smith", None, None, None)]
    publish, m = _publish_dup_case(monkeypatch, tmp_path, rows,
                                   {"SPEAKER_00": "Jane Doe", "SPEAKER_01": "Jane Doe"})
    assert publish.publish_meeting(m, None).meeting_id == "m1"
