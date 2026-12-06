"""fetch_approved_for_enroll: DB rows + bucket embeddings, all faked."""
from __future__ import annotations

import psycopg2.errors
import pytest

from src import review_cloud


class _Cur:
    def __init__(self, rows=None, raise_undefined=False):
        self.rows, self.raise_undefined, self.sql, self.params = rows or [], raise_undefined, None, None
    def execute(self, sql, params=None):
        self.sql, self.params = sql, params
        if self.raise_undefined:
            raise psycopg2.errors.UndefinedTable("nope")
    def fetchall(self):
        return self.rows
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


class _Conn:
    def __init__(self, cur): self._cur = cur; self.closed = False
    def cursor(self, *a, **k): return self._cur
    def rollback(self): pass
    def close(self): self.closed = True


class _Resp:
    def __init__(self, status, data): self.status_code, self._d, self.text = status, data, "x"
    def json(self): return self._d


def test_fetch_rows_and_embeddings(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://x.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "k")
    cur = _Cur(rows=[("mu", "slug-1", "SPEAKER_00", "Jane", "pid", None, None, None, None, True, 4)])
    calls = []
    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        return _Resp(200, {"SPEAKER_00": [0.1, None]})
    monkeypatch.setattr(review_cloud.requests, "get", fake_get)
    out = review_cloud.fetch_approved_for_enroll("2026-01-01", conn=_Conn(cur))
    assert out[0]["label"] == "SPEAKER_00" and out[0]["seg_count"] == 4
    assert out[0]["embedding"] == [0.1, None]
    assert out[0]["meeting_slug"] == "slug-1"
    assert calls[0][0] == "https://x.test/storage/v1/object/meeting-review/mu/embeddings.json"
    assert calls[0][1]["Authorization"] == "Bearer k" and calls[0][1]["apikey"] == "k"
    assert cur.params == ("2026-01-01",)


def test_missing_table_means_nothing(monkeypatch, capsys):
    out = review_cloud.fetch_approved_for_enroll(None, conn=_Conn(_Cur(raise_undefined=True)))
    assert out == []
    assert "speaker_reviews" in capsys.readouterr().out


def test_missing_embeddings_file_gives_none(monkeypatch, capsys):
    monkeypatch.setenv("SUPABASE_URL", "https://x.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "k")
    cur = _Cur(rows=[("mu", "s", "L", "J", "pid", None, None, None, None, True, 1)])
    monkeypatch.setattr(review_cloud.requests, "get", lambda *a, **k: _Resp(403, None))
    out = review_cloud.fetch_approved_for_enroll(None, conn=_Conn(cur))
    assert out[0]["embedding"] is None
    assert out[0]["embedding_error"] == "HTTP 403"
    assert "HTTP 403" in capsys.readouterr().out
