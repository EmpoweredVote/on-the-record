"""Which approved speaker reviews may teach the voice-profile database.

``may_enroll`` mirrors the TypeScript ``canLearnVoice`` in ev-accounts; keep the
two in step. ``enroll_approved`` is the temporary Mac bridge behind
``run_local.py --enroll-approved`` (Phase 2 replaces it).
"""
from __future__ import annotations

import math
from typing import Optional


def may_enroll(
    politician_id: Optional[str],
    local_role: Optional[str],
    local_slug: Optional[str],
    speaker_status: Optional[str],
    learn_voice: bool,
) -> bool:
    if not learn_voice or speaker_status is not None:
        return False
    if politician_id:
        return True
    return bool(local_slug) and local_role != "public_comment"


def _usable_vector(vec) -> bool:
    """True for a non-empty vector of finite numbers (cloud nulls are former NaNs)."""
    if vec is None:
        return False
    try:
        items = list(vec)
    except TypeError:
        return False
    if not items:
        return False
    for x in items:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            try:
                import numpy as np
                if not isinstance(x, np.number):
                    return False
            except ImportError:
                return False
        if not math.isfinite(float(x)):
            return False
    return True


def _load_roster_for_slug(meeting_slug: str):
    """Roster for a local meeting folder, or None (best-effort)."""
    from src import config
    from gui.review_api import _load_roster_for
    meeting_dir = config.MEETINGS_DIR / meeting_slug
    if not meeting_dir.is_dir():
        return None
    return _load_roster_for(meeting_dir)


def fetch_approved_for_enroll(since: Optional[str]) -> list[dict]:
    from src.review_cloud import fetch_approved_for_enroll as _fetch
    return _fetch(since)


def enroll_approved(since: Optional[str]) -> dict:
    """Enroll every eligible approved review; return the four counts."""
    import numpy as np
    from src.enroll import _enroll_mapping, load_profiles, resolve_mapping_enrollment, save_profiles
    from src.models import SpeakerMapping

    counts = {"enrolled": 0, "skipped_by_rule": 0, "skipped_bad_vector": 0,
              "skipped_no_embedding": 0, "already_enrolled": 0}
    db = load_profiles()
    rosters: dict[str, object] = {}
    for row in fetch_approved_for_enroll(since):
        if not may_enroll(row.get("politician_id"), row.get("local_role"),
                          row.get("local_slug"), row.get("speaker_status"),
                          bool(row.get("learn_voice"))):
            counts["skipped_by_rule"] += 1
            continue
        if row.get("embedding") is None:
            counts["skipped_no_embedding"] += 1
            continue
        if not _usable_vector(row.get("embedding")):
            counts["skipped_bad_vector"] += 1
            print(f"  [enroll] {row['meeting_slug']}/{row['label']}: non-finite or empty vector")
            continue
        slug = row["meeting_slug"]
        if slug not in rosters:
            rosters[slug] = _load_roster_for_slug(slug)
        roster = rosters[slug]
        mapping = SpeakerMapping(
            speaker_label=row["label"],
            speaker_name=row.get("display_name"),
            politician_id=row.get("politician_id"),
            politician_slug=row.get("politician_slug"),
            local_slug=row.get("local_slug"),
            local_role=row.get("local_role"),
        )
        key, _s, _i = resolve_mapping_enrollment(mapping, roster)
        prof = db.profiles.get(key)
        if prof is not None and slug in getattr(prof, "meetings_seen", []):
            counts["already_enrolled"] += 1
            continue
        existing = prof.embeddings[0].vector if prof is not None and prof.embeddings else None
        if existing is not None and len(row["embedding"]) != len(existing):
            counts["skipped_bad_vector"] += 1
            print(f"  [enroll] {slug}/{row['label']}: vector length {len(row['embedding'])} "
                  f"!= profile's {len(existing)}")
            continue
        _enroll_mapping(db, mapping, np.array(row["embedding"], dtype=float), slug,
                        int(row.get("seg_count") or 0), roster=roster)
        counts["enrolled"] += 1
    if counts["enrolled"]:
        save_profiles(db)
    return counts
