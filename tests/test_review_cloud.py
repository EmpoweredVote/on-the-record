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
