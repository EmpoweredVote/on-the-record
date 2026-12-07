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
    """rows: speaker_reviews rows; speaker_rows: human_review meetings.speakers rows
    (label, name, pol_id, pol_slug, local_slug); merge_rows: applied pending_merges."""

    def __init__(self, rows=None, select_error=None, speaker_rows=None, merge_rows=None,
                 merge_error=None):
        self.rows = rows or []
        self.select_error = select_error
        self.speaker_rows = speaker_rows or []
        self.merge_rows = merge_rows or []
        self.merge_error = merge_error
        self.calls = []
        self._last = ""

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))
        self._last = sql
        if "FROM meetings.speaker_reviews" in sql and self.select_error:
            raise self.select_error
        if "FROM meetings.pending_merges" in sql and self.merge_error:
            raise self.merge_error

    def fetchall(self):
        if "FROM meetings.speakers" in self._last:
            labels = self.calls[-1][1][1]
            return [r for r in self.speaker_rows if r[0] in labels]
        if "FROM meetings.pending_merges" in self._last:
            return self.merge_rows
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


# ---- final-review fixes: marked identity (F2), unapproved edits (F6), merge replay (F3/F13) ----

def test_approved_mark_clears_every_identity_link():
    from src.review_cloud import apply_approved_reviews

    for status in ("unidentified", "non_speaker"):
        m = _meeting_with()
        sp = m.speakers["SPEAKER_00"]
        sp.politician_id, sp.politician_slug, sp.local_slug, sp.local_role = "p", "s", "l", "staff"
        cur = _FakeCur([("SPEAKER_00", "approved", status, "Stale", "pid", "slug", "loc")])
        apply_approved_reviews(cur, m, "uuid-1")
        # The public name is review.py's placeholder, never NULL: NULL made the public page show
        # the raw label (SPEAKER_34 on 2026-12-03-house-floor).
        want = "Unidentified Speaker" if status == "unidentified" else "Non-speaker"
        assert (sp.speaker_name, sp.politician_id, sp.politician_slug, sp.local_slug,
                sp.local_role, sp.speaker_status) == (want, None, None, None, None, status)
        assert m.segments[0].speaker_name == want


def test_unapproved_review_keeps_last_approved_db_identity():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with(name="Local Rerun Name")
    cur = _FakeCur(
        [("SPEAKER_00", "proposed", None, "Pending Edit", None, None, None)],
        speaker_rows=[("SPEAKER_00", "Approved Name", "pid-9", "approved-slug", None)],
    )
    out = apply_approved_reviews(cur, m, "uuid-1")
    sp = m.speakers["SPEAKER_00"]
    assert (sp.speaker_name, sp.politician_id, sp.politician_slug, sp.local_slug) == (
        "Approved Name", "pid-9", "approved-slug", None)
    assert sp.id_method == "human_review" and sp.confidence == 1.0
    assert m.segments[0].speaker_name == "Approved Name"
    assert out["applied"] == []
    sql, params = next(c for c in cur.calls if "FROM meetings.speakers" in c[0])
    assert "id_method = 'human_review'" in sql and params == ("uuid-1", ["SPEAKER_00"])


def test_unapproved_review_without_a_human_review_row_keeps_local_identity():
    from src.review_cloud import apply_approved_reviews

    m = _meeting_with(name="Local Name")
    cur = _FakeCur([("SPEAKER_00", "proposed", None, "Pending", None, None, None)])
    apply_approved_reviews(cur, m, "uuid-1")
    assert m.speakers["SPEAKER_00"].speaker_name == "Local Name"
    assert m.speakers["SPEAKER_00"].id_method == "llm"


def _two_speaker_meeting(names=("Target", "Source")):
    from src.models import Meeting, Segment, SpeakerMapping

    m = Meeting(meeting_id="m1", city="X", date="2026-04-01")
    labels = ("SPEAKER_00", "SPEAKER_01", "SPEAKER_02")
    m.speakers = {
        lab: SpeakerMapping(speaker_label=lab, speaker_name=(names + (None,))[i])
        for i, lab in enumerate(labels)
    }
    m.segments = [Segment(segment_id=i, start_time=i, end_time=i + 1, speaker_label=lab,
                          text="x", speaker_name=m.speakers[lab].speaker_name)
                  for i, lab in enumerate(labels)]
    return m


def test_replay_relabels_source_into_target_and_drops_source():
    from src.review_cloud import replay_applied_merges

    m = _two_speaker_meeting()
    cur = _FakeCur(merge_rows=[("SPEAKER_01", "SPEAKER_00")])
    out = replay_applied_merges(cur, m, "uuid-1")
    assert out == {"merges": 1, "replayed": [("SPEAKER_01", "SPEAKER_00")], "skipped": []}
    assert "SPEAKER_01" not in m.speakers
    assert [s.speaker_label for s in m.segments] == ["SPEAKER_00", "SPEAKER_00", "SPEAKER_02"]
    assert m.speakers["SPEAKER_00"].speaker_name == "Target"  # named target keeps its name
    sql = next(c[0] for c in cur.calls if "FROM meetings.pending_merges" in c[0])
    assert "applied_at IS NOT NULL" in sql and "ORDER BY applied_at, proposed_at" in sql


def test_replay_follows_chains_and_skips_gone_labels():
    from src.review_cloud import replay_applied_merges

    m = _two_speaker_meeting()
    cur = _FakeCur(merge_rows=[("SPEAKER_01", "SPEAKER_02"), ("SPEAKER_02", "SPEAKER_00"),
                               ("SPEAKER_01", "SPEAKER_00"), ("GONE", "SPEAKER_00")])
    out = replay_applied_merges(cur, m, "uuid-1")
    assert out["replayed"] == [("SPEAKER_01", "SPEAKER_02"), ("SPEAKER_02", "SPEAKER_00")]
    assert out["skipped"] == ["SPEAKER_01", "GONE"]
    assert list(m.speakers) == ["SPEAKER_00"]
    assert {s.speaker_label for s in m.segments} == {"SPEAKER_00"}


def test_replay_unnamed_target_adopts_source_name_and_links():
    from src.review_cloud import replay_applied_merges

    m = _two_speaker_meeting(names=(None, "Jane Doe"))
    src = m.speakers["SPEAKER_01"]
    src.politician_id, src.politician_slug, src.local_slug = "pid-1", "jane-doe", None
    replay_applied_merges(_FakeCur(merge_rows=[("SPEAKER_01", "SPEAKER_00")]), m, "uuid-1")
    tgt = m.speakers["SPEAKER_00"]
    assert (tgt.speaker_name, tgt.politician_id, tgt.politician_slug) == ("Jane Doe", "pid-1", "jane-doe")
    assert all(s.speaker_name == "Jane Doe" for s in m.segments if s.speaker_label == "SPEAKER_00")


def test_replay_named_target_keeps_its_links():
    from src.review_cloud import replay_applied_merges

    m = _two_speaker_meeting()
    m.speakers["SPEAKER_00"].politician_slug = "target-slug"
    m.speakers["SPEAKER_01"].politician_slug = "source-slug"
    replay_applied_merges(_FakeCur(merge_rows=[("SPEAKER_01", "SPEAKER_00")]), m, "uuid-1")
    assert m.speakers["SPEAKER_00"].politician_slug == "target-slug"


def test_replay_missing_table_means_no_merges():
    import psycopg2.errors
    from src.review_cloud import replay_applied_merges

    m = _two_speaker_meeting()
    cur = _FakeCur(merge_error=psycopg2.errors.UndefinedTable("no relation"))
    assert replay_applied_merges(cur, m, "uuid-1") == {"merges": 0, "replayed": [], "skipped": []}
    assert any(c[0].startswith("ROLLBACK TO SAVEPOINT") for c in cur.calls)
    assert len(m.speakers) == 3


def test_upload_review_files_honours_skip(tmp_path, monkeypatch):
    for n in ("diarization.json", "embeddings.json", "quality.json"):
        (tmp_path / n).write_text("{}")
    post = MagicMock(return_value=_ok())
    monkeypatch.setattr(review_cloud.requests, "post", post)
    names = upload_review_files(tmp_path, "uuid-1", skip=("diarization.json", "embeddings.json"))
    assert names == ["quality.json"]


# ---- publish wiring: merge replay (F3) and local audio upload (F8) ----

def _upload_case(monkeypatch, tmp_path, *, audio_source="", audio_file=True,
                 audio_error=None, cloud_merged=False):
    import src.publish as publish
    from src import config
    from src.models import Meeting

    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    d = tmp_path / "m1"
    d.mkdir()
    if audio_file:
        (d / "audio.opus").write_bytes(b"OggS")
    files = MagicMock(return_value=["quality.json"])
    audio = MagicMock(side_effect=audio_error, return_value=True)
    monkeypatch.setattr(review_cloud, "upload_review_files", files)
    monkeypatch.setattr(review_cloud, "upload_review_audio", audio)
    recorded = []
    monkeypatch.setattr(publish, "_record_review_files_uploaded",
                        lambda db_url, uuid, ok: recorded.append(ok))
    m = Meeting(meeting_id="m1", city="X", date="2026-04-01", audio_source=audio_source)
    publish._upload_review_files_for("db", m, "muid", None, cloud_merged=cloud_merged)
    return files, audio, recorded


def test_local_audio_is_uploaded_with_the_review_files(monkeypatch, tmp_path):
    files, audio, recorded = _upload_case(monkeypatch, tmp_path, audio_source="/data/a.wav")
    assert audio.call_args.args == (tmp_path / "m1" / "audio.opus", "muid")
    assert recorded == [True]


def test_remote_audio_source_uploads_no_audio(monkeypatch, tmp_path):
    _, audio, recorded = _upload_case(monkeypatch, tmp_path, audio_source="https://x.org/v")
    audio.assert_not_called()
    assert recorded == [True]


def test_missing_audio_file_uploads_no_audio(monkeypatch, tmp_path):
    _, audio, _ = _upload_case(monkeypatch, tmp_path, audio_source="/data/a.wav", audio_file=False)
    audio.assert_not_called()


def test_audio_upload_failure_records_false(monkeypatch, tmp_path, capsys):
    _, _, recorded = _upload_case(monkeypatch, tmp_path, audio_source="/data/a.wav",
                                  audio_error=ReviewUploadError("down"))
    assert recorded == [False]
    assert "down" in capsys.readouterr().out


def test_cloud_merged_meeting_skips_diarization_and_embeddings(monkeypatch, tmp_path, capsys):
    files, _, recorded = _upload_case(monkeypatch, tmp_path, cloud_merged=True)
    assert set(files.call_args.kwargs["skip"]) == {"diarization.json", "embeddings.json"}
    assert recorded == [True]
    assert "merge" in capsys.readouterr().out.lower()


def test_unmerged_meeting_uploads_every_file(monkeypatch, tmp_path):
    files, _, _ = _upload_case(monkeypatch, tmp_path)
    assert tuple(files.call_args.kwargs.get("skip", ())) == ()


def test_publish_replays_merges_before_reviews_and_reports_them_to_upload(monkeypatch, tmp_path):
    import src.publish as publish
    from src import config
    from src.models import Meeting
    from tests.test_publish import _stub_publish_db

    _stub_publish_db(monkeypatch, publish)
    monkeypatch.setattr(config, "MEETINGS_DIR", tmp_path)
    order = []
    monkeypatch.setattr(review_cloud, "replay_applied_merges",
                        lambda cur, m, uid: order.append("replay") or
                        {"merges": 2, "replayed": [], "skipped": []})
    monkeypatch.setattr(review_cloud, "apply_approved_reviews",
                        lambda cur, m, uid: order.append("reviews") or
                        {"applied": [], "reset": [], "back_to_draft": False})
    seen = {}
    monkeypatch.setattr(publish, "_upload_review_files_for",
                        lambda *a, **k: seen.update(k))
    publish.publish_meeting(Meeting(meeting_id="m1", city="X", date="2026-04-01"), None)
    assert order == ["replay", "reviews"]
    assert seen == {"cloud_merged": True}
