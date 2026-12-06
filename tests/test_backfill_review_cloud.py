from __future__ import annotations

import json
from pathlib import Path

import importlib.util

_SPEC = importlib.util.spec_from_file_location(
    "backfill_review_cloud",
    Path(__file__).resolve().parent.parent / "scripts" / "backfill_review_cloud.py",
)
bf = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bf)


def ident(name=None, pol_id=None, pol_slug=None, local_slug=None, status=None):
    return {
        "display_name": name,
        "politician_id": pol_id,
        "politician_slug": pol_slug,
        "local_slug": local_slug,
        "speaker_status": status,
    }


def test_draft_meeting_never_approved():
    local = {"S0": ident("Jane Doe"), "S1": ident()}
    db = {"S0": ident("Jane Doe"), "S1": ident("Someone")}
    out = bf.classify_meeting(local, db, "draft")
    assert out == {"S0": "proposed", "S1": "unreviewed"}


def test_matching_identity_approved():
    local = {"S0": ident("Jane  Doe", pol_id="p1", pol_slug="jane-a")}
    db = {"S0": ident("jane doe", pol_id="p1", pol_slug="jane-b")}  # slug alone differs
    assert bf.classify_meeting(local, db, "published") == {"S0": "approved"}


def test_published_meeting_approves_live_identity_over_local_difference():
    # The live database is what the public sees; a stale Mac copy must not become a proposal.
    local = {"S0": ident(None, status="non_speaker"),
             "S1": ident("Jane Doe", pol_id="old-dup"),
             "S2": ident()}
    db = {"S0": ident("Some Name"), "S1": ident("Jane Doe", pol_id="live"), "S2": ident("Named Later")}
    assert bf.classify_meeting(local, db, "published") == {
        "S0": "approved", "S1": "approved", "S2": "approved"}


def test_published_meeting_without_live_identity_is_unreviewed():
    local = {"S0": ident("Jane Doe")}
    db = {"S0": ident()}
    assert bf.classify_meeting(local, db, "published") == {"S0": "unreviewed"}


def test_placeholder_names_map_to_status():
    assert bf.normalize_identity("Unidentified Speaker", None, None, None, None)[
        "speaker_status"] == "unidentified"
    n = bf.normalize_identity("Non-speaker", None, None, None, None)
    assert n["speaker_status"] == "non_speaker" and n["display_name"] is None
    local = {"S0": ident("Non-speaker")}
    db = {"S0": ident("Non-speaker")}
    assert bf.classify_meeting(local, db, "published") == {"S0": "approved"}


def test_marked_status_clears_every_link():
    for name, status in (("Unidentified Speaker", "unidentified"), ("Non-speaker", "non_speaker")):
        n = bf.normalize_identity(name, "p1", "slug-1", "loc-1", None)
        assert n == ident(None, status=status)
    # an explicit status (no placeholder name) also carries no identity
    assert bf.normalize_identity("Jane", "p1", "s", "l", "non_speaker") == ident(None, status="non_speaker")


def test_placeholder_names_match_case_insensitively():
    assert bf.normalize_identity("  unidentified speaker ", None, None, None, None) == ident(
        None, status="unidentified")
    assert bf.normalize_identity("NON-SPEAKER", None, None, None, None) == ident(
        None, status="non_speaker")


class FakeCur:
    def __init__(self, db_status="published", audio_source="/x/a.wav"):
        self.meeting = ("uuid-1", db_status, audio_source)
        self.speakers = [("SPEAKER_00", "Jane Doe", None, None, None)]
        self.inserts = []
        self.insert_sqls = []
        self.writes = 0
        self.rowcount = 1
        self.raise_on_insert = None
        self._res = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, status, audio_source"):
            self._res = [self.meeting]
        elif s.startswith("SELECT label, display_name"):
            self._res = list(self.speakers)
        elif s.startswith("INSERT INTO meetings.speaker_reviews"):
            assert "ON CONFLICT" in s and "DO NOTHING" in s
            if self.raise_on_insert:
                raise self.raise_on_insert
            self.writes += 1
            self.inserts.append(params)
            self.insert_sqls.append(s)
        else:
            raise AssertionError(s)

    def fetchone(self):
        return self._res[0] if self._res else None

    def fetchall(self):
        return self._res


def _mk_meeting(root: Path, slug="m1", audio=True, name="Jane Doe"):
    d = root / slug
    d.mkdir(parents=True)
    (d / "transcript_named.json").write_text(json.dumps({
        "speakers": {"SPEAKER_00": {"speaker_label": "SPEAKER_00", "speaker_name": name}}
    }))
    if audio:
        (d / "audio.opus").write_bytes(b"x")
    return d


class FakeConn:
    def __init__(self, cur):
        self._cur = cur
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return self._cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class Uploader:
    def __init__(self, files=("diarization.json",), fail=False):
        self.files, self.fail = files, fail
        self.file_calls, self.audio_calls = [], []

    def upload_files(self, d, uuid):
        self.file_calls.append(uuid)
        if self.fail:
            raise bf.ReviewUploadError("boom")
        return list(self.files)

    def upload_audio(self, p, uuid):
        self.audio_calls.append(uuid)
        return True


def test_audio_uploaded_only_for_local_path_audio_source(tmp_path):
    _mk_meeting(tmp_path)
    for src, expected in (("/x/a.wav", 1), ("https://example.org/e", 0)):
        cur, up = FakeCur(audio_source=src), Uploader()
        bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                    upload_audio=up.upload_audio)
        assert len(up.audio_calls) == expected


def test_dry_run_makes_no_calls(tmp_path):
    _mk_meeting(tmp_path)
    cur, up = FakeCur(), Uploader()
    summary = bf.backfill(FakeConn(cur), tmp_path, apply=False, upload_files=up.upload_files,
                          upload_audio=up.upload_audio)
    assert up.file_calls == [] and up.audio_calls == [] and cur.writes == 0
    assert summary["counts"]["approved"] == 1 and summary["meetings"] == 1


def test_apply_seeds_complete_snapshot(tmp_path):
    _mk_meeting(tmp_path, name="Jane Roe")  # draft meeting -> proposed with local identity
    cur, up = FakeCur(db_status="draft"), Uploader()
    bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                upload_audio=up.upload_audio)
    (params,) = cur.inserts
    # (meeting, label, status, speaker_status, display_name, pol_id, pol_slug,
    #  local_slug, proposed_by, proposed_now, approved_by, approved_now)
    assert params == ("uuid-1", "SPEAKER_00", "proposed", None, "Jane Roe", None, None,
                      None, "backfill", True, None, False)


def test_approved_row_stores_db_identity_when_only_slug_differs(tmp_path):
    d = _mk_meeting(tmp_path)
    data = json.loads((d / "transcript_named.json").read_text())
    data["speakers"]["SPEAKER_00"].update(politician_id="p1", politician_slug="local-slug")
    (d / "transcript_named.json").write_text(json.dumps(data))
    cur, up = FakeCur(), Uploader()
    cur.speakers = [("SPEAKER_00", "Jane Doe", "p1", "db-slug", None)]
    bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                upload_audio=up.upload_audio)
    (params,) = cur.inserts
    assert params == ("uuid-1", "SPEAKER_00", "approved", None, "Jane Doe", "p1", "db-slug",
                      None, "backfill", True, "backfill", True)


def test_published_apply_stores_live_identity_not_local(tmp_path):
    _mk_meeting(tmp_path, name="Jane Roe")  # Mac copy differs from the live "Jane Doe"
    cur, up = FakeCur(), Uploader()
    bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                upload_audio=up.upload_audio)
    (params,) = cur.inserts
    assert params[2:5] == ("approved", None, "Jane Doe")


def test_unreviewed_row_stores_db_identity(tmp_path):
    d = _mk_meeting(tmp_path)
    (d / "transcript_named.json").write_text(json.dumps(
        {"speakers": {"SPEAKER_00": {"speaker_label": "SPEAKER_00"}}}))
    cur, up = FakeCur(db_status="draft"), Uploader()
    bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                upload_audio=up.upload_audio)
    (params,) = cur.inserts
    assert params == ("uuid-1", "SPEAKER_00", "unreviewed", None, "Jane Doe", None, None,
                      None, None, False, None, False)


def test_scheduled_meeting_never_approved():
    local = {"S0": ident("Jane Doe")}
    db = {"S0": ident("Jane Doe")}
    assert bf.classify_meeting(local, db, "scheduled") == {"S0": "proposed"}


def test_missing_audio_warns_but_does_not_skip(tmp_path):
    _mk_meeting(tmp_path, audio=False)
    cur, up = FakeCur(), Uploader()
    summary = bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                          upload_audio=up.upload_audio)
    assert summary["meetings"] == 1 and not summary["skipped"] and summary["warnings"]


def test_already_present_rows_not_counted_as_inserted(tmp_path):
    _mk_meeting(tmp_path)
    cur, up = FakeCur(), Uploader()
    cur.rowcount = 0
    summary = bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                          upload_audio=up.upload_audio)
    assert summary["counts"]["approved"] == 1 and summary["inserted"]["approved"] == 0


def test_db_error_rolls_back_that_meeting_and_continues(tmp_path):
    import psycopg2
    _mk_meeting(tmp_path, slug="m1")
    _mk_meeting(tmp_path, slug="m2")
    cur, up = FakeCur(), Uploader()
    cur.raise_on_insert = psycopg2.Error("bad")
    conn = FakeConn(cur)
    summary = bf.backfill(conn, tmp_path, apply=True, upload_files=up.upload_files,
                          upload_audio=up.upload_audio)
    assert conn.rollbacks == 2 and conn.commits == 0
    assert len(summary["skipped"]) == 2 and summary["meetings"] == 0


def test_commit_after_each_meeting(tmp_path):
    _mk_meeting(tmp_path, slug="m1")
    _mk_meeting(tmp_path, slug="m2")
    cur, up = FakeCur(), Uploader()
    conn = FakeConn(cur)
    bf.backfill(conn, tmp_path, apply=True, upload_files=up.upload_files,
                upload_audio=up.upload_audio)
    assert conn.commits == 2


def test_failed_upload_skips_meeting_and_continues(tmp_path):
    _mk_meeting(tmp_path, slug="m1")
    _mk_meeting(tmp_path, slug="m2")
    cur, up = FakeCur(), Uploader(fail=True)
    summary = bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                          upload_audio=up.upload_audio)
    assert cur.writes == 0 and len(summary["skipped"]) == 2
    assert "boom" in summary["skipped"][0][1]


def test_missing_diarization_skips_seeding(tmp_path):
    _mk_meeting(tmp_path)
    cur, up = FakeCur(), Uploader(files=("quality.json",))
    summary = bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                          upload_audio=up.upload_audio)
    assert cur.writes == 0 and summary["skipped"]


def test_seeded_rows_never_learn_voice(tmp_path):
    _mk_meeting(tmp_path)
    cur, up = FakeCur(), Uploader()
    bf.backfill(FakeConn(cur), tmp_path, apply=True, upload_files=up.upload_files,
                upload_audio=up.upload_audio)
    (sql,) = cur.insert_sqls
    cols = sql.split("(", 1)[1].split(")", 1)[0]
    assert "learn_voice" in [c.strip() for c in cols.split(",")]
    assert "FALSE" in sql.split("VALUES", 1)[1]
