"""Voice-learning rule + the temporary --enroll-approved bridge."""
from __future__ import annotations

import numpy as np
import pytest

from src import voice_policy
from src.voice_policy import may_enroll


def test_politician_enrolls():
    assert may_enroll("pol-1", None, None, None, True)


def test_local_person_enrolls():
    assert may_enroll(None, "council_member", "jane-doe", None, True)


def test_public_comment_local_person_never_enrolls():
    assert not may_enroll(None, "public_comment", "jane-doe", None, True)


def test_free_text_name_never_enrolls():
    assert not may_enroll(None, None, None, None, True)


def test_learn_voice_false_never_enrolls():
    assert not may_enroll("pol-1", None, None, None, False)


@pytest.mark.parametrize("status", ["non_speaker", "unidentified"])
def test_special_status_never_enrolls(status):
    assert not may_enroll("pol-1", None, None, status, True)


def _row(label, **kw):
    base = dict(
        meeting_uuid="m-uuid", meeting_slug="2026-01-01-council", label=label,
        display_name="Jane Doe", politician_id="pol-1", politician_slug=None,
        local_slug=None, local_role=None, speaker_status=None, learn_voice=True,
        seg_count=3, embedding=[0.1, 0.2, 0.3],
    )
    base.update(kw)
    return base


@pytest.fixture
def temp_profiles(tmp_path, monkeypatch):
    from src import config
    monkeypatch.setattr(config, "PROFILES_DIR", tmp_path / "profiles")
    return tmp_path / "profiles"


def test_enroll_approved_counts_and_idempotent(temp_profiles, monkeypatch):
    rows = [
        _row("SPEAKER_00"),
        _row("SPEAKER_01", politician_id=None, local_slug="pc", local_role="public_comment"),
        _row("SPEAKER_02", embedding=[0.1, None, 0.3]),
        _row("SPEAKER_03", embedding=None),
    ]
    monkeypatch.setattr(voice_policy, "fetch_approved_for_enroll", lambda since: rows)
    monkeypatch.setattr(voice_policy, "_load_roster_for_slug", lambda slug: None)
    first = voice_policy.enroll_approved(None)
    assert first == {"enrolled": 1, "skipped_by_rule": 1, "skipped_bad_vector": 1,
                     "skipped_no_embedding": 1, "already_enrolled": 0}
    second = voice_policy.enroll_approved(None)
    assert second["enrolled"] == 0 and second["already_enrolled"] == 1
    from src.enroll import load_profiles
    prof = load_profiles().profiles["essentials:pol-1"]
    assert prof.meetings_seen == ["2026-01-01-council"]


def test_non_finite_vector_rejected():
    assert not voice_policy._usable_vector([0.1, float("nan")])
    assert not voice_policy._usable_vector([])
    assert voice_policy._usable_vector(np.array([0.1, 0.2]))


def test_infinity_in_vector_rejected():
    assert not voice_policy._usable_vector([0.1, float("inf")])
    assert not voice_policy._usable_vector([0.1, float("-inf")])


def test_local_person_without_local_people_row_enrolls():
    assert may_enroll(None, None, "jane-doe", None, True)


def test_dimension_mismatch_not_enrolled(temp_profiles, monkeypatch, capsys):
    from src.enroll import EmbeddingRecord, ProfileDB, StoredProfile, load_profiles, save_profiles
    db = ProfileDB()
    db.profiles["essentials:pol-1"] = StoredProfile(
        speaker_id="essentials:pol-1", display_name="Jane Doe",
        embeddings=[EmbeddingRecord(np.zeros(4), "old-meeting", 1)],
        meetings_seen=["old-meeting"])
    save_profiles(db)
    monkeypatch.setattr(voice_policy, "fetch_approved_for_enroll", lambda since: [_row("S0")])
    monkeypatch.setattr(voice_policy, "_load_roster_for_slug", lambda slug: None)
    c = voice_policy.enroll_approved(None)
    assert c["enrolled"] == 0 and c["skipped_bad_vector"] == 1
    assert "length 3" in capsys.readouterr().out
    assert len(load_profiles().profiles["essentials:pol-1"].embeddings) == 1
