"""Upload meeting-review files to the private ``meeting-review`` Storage bucket.

Unlike thumbnails, failures are loud: a meeting without its review files cannot
be reviewed on the web, so callers get a ``ReviewUploadError``.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import requests

REVIEW_BUCKET = "meeting-review"
REVIEW_FILES = ("diarization.json", "embeddings.json", "name_suggestions.json", "quality.json")
AUDIO_NAME = "audio.opus"


class ReviewUploadError(RuntimeError):
    """A review file could not be uploaded."""


def _config() -> tuple[str, str]:
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        raise ReviewUploadError(
            "SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY not set; cannot upload review files"
        )
    return base, key


def _null_non_finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, list):
        return [_null_non_finite(v) for v in value]
    if isinstance(value, dict):
        return {k: _null_non_finite(v) for k, v in value.items()}
    return value


def _clean_embeddings(path: Path) -> bytes:
    """Python's json.dump wrote bare NaN/Infinity; re-emit as standard JSON."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return json.dumps(_null_non_finite(data), allow_nan=False).encode("utf-8")


def _post(base: str, key: str, meeting_uuid: str, name: str, body, content_type: str) -> None:
    url = f"{base}/storage/v1/object/{REVIEW_BUCKET}/{meeting_uuid}/{name}"
    try:
        resp = requests.post(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "apikey": key,
                "Content-Type": content_type,
                "x-upsert": "true",
            },
            timeout=120,
        )
    except requests.RequestException as exc:
        raise ReviewUploadError(f"upload of {name} failed: {exc}") from exc
    if resp.status_code >= 400:
        raise ReviewUploadError(
            f"upload of {name} failed: HTTP {resp.status_code} {str(resp.text)[:200]}"
        )


def upload_review_files(meeting_dir: Path, meeting_uuid: str, skip=()) -> list[str]:
    """Upload the review JSON files that exist (minus ``skip``); return the names uploaded."""
    base, key = _config()
    uploaded: list[str] = []
    for name in REVIEW_FILES:
        if name in skip:
            continue
        path = Path(meeting_dir) / name
        if not path.is_file():
            continue
        try:
            body = _clean_embeddings(path) if name == "embeddings.json" else path.read_bytes()
        except (OSError, ValueError) as exc:
            raise ReviewUploadError(f"could not read {name}: {exc}") from exc
        _post(base, key, meeting_uuid, name, body, "application/json")
        uploaded.append(name)
    return uploaded


def upload_review_audio(audio_path: Path, meeting_uuid: str) -> bool:
    """Upload ``audio.opus``; True on success, raises ReviewUploadError otherwise."""
    base, key = _config()
    try:
        with open(audio_path, "rb") as fh:
            _post(base, key, meeting_uuid, AUDIO_NAME, fh, "audio/ogg")
    except OSError as exc:
        raise ReviewUploadError(f"could not read {audio_path.name}: {exc}") from exc
    return True


def _read_with_savepoint(cur, name: str, sql: str, params) -> list | None:
    """Run one SELECT inside a savepoint; None when the table does not exist yet.

    The savepoint keeps a missing-table error from aborting the caller's transaction.
    """
    import psycopg2.errors

    cur.execute(f"SAVEPOINT {name}")
    try:
        cur.execute(sql, params)
        rows = cur.fetchall()
    except psycopg2.errors.UndefinedTable:
        cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
        return None
    cur.execute(f"RELEASE SAVEPOINT {name}")
    return rows


# Public names of marked speakers; the same placeholders review.py's mark_unidentified /
# mark_non_speaker write (and ev-accounts approve.ts). NULL shows the raw label publicly.
_MARKED_NAME = {"unidentified": "Unidentified Speaker", "non_speaker": "Non-speaker"}


def _clear_identity(mapping, speaker_status: str) -> None:
    """A marked speaker (unidentified / non_speaker) carries no links; its name is the placeholder."""
    mapping.speaker_name = _MARKED_NAME.get(speaker_status, "Unidentified Speaker")
    mapping.politician_id = None
    mapping.politician_slug = None
    mapping.local_slug = None
    mapping.local_role = None


def replay_applied_merges(cur, meeting, meeting_uuid: str) -> dict:
    """Re-apply merges an admin already applied on the web to the in-memory meeting.

    A web merge rewrites the DB and the bucket files, but the local folder still
    has both labels; without this a re-publish from the Mac would split the
    speakers again. Merges replay oldest first (by applied_at), following chains
    (A->B then B->C folds A into C). The source's segments move to the target, the
    source mapping is dropped, and the target adopts the source's name and links
    only when it has no name. A merge whose labels are gone or already one is
    skipped. A missing pending_merges table means no merges.

    Returns {"merges": n applied rows read, "replayed": [(src, tgt)], "skipped": [src]}.
    """
    from .review import merge_speakers

    result = {"merges": 0, "replayed": [], "skipped": []}
    rows = _read_with_savepoint(
        cur, "pending_merges_read",
        """
        SELECT source_label, target_label
        FROM meetings.pending_merges
        WHERE meeting_id = %s AND applied_at IS NOT NULL
        ORDER BY applied_at, proposed_at
        """,
        (meeting_uuid,),
    )
    if not rows:
        return result
    result["merges"] = len(rows)

    folded: dict[str, str] = {}

    def resolve(label: str) -> str:
        seen = set()
        while label in folded and label not in seen:
            seen.add(label)
            label = folded[label]
        return label

    for source_label, target_label in rows:
        source, target = resolve(source_label), resolve(target_label)
        src_map = meeting.speakers.get(source)
        tgt_map = meeting.speakers.get(target)
        if source == target or src_map is None or tgt_map is None:
            result["skipped"].append(source_label)
            continue
        adopts = not tgt_map.speaker_name and bool(src_map.speaker_name)
        # Embeddings are not needed: with a web merge on record the bucket copies stay
        # authoritative and the local embeddings.json is not uploaded.
        merge_speakers(meeting.segments, {}, meeting.speakers, source, target)
        if adopts:
            tgt_map.politician_id = src_map.politician_id
            tgt_map.politician_slug = src_map.politician_slug
            tgt_map.local_slug = src_map.local_slug
            tgt_map.local_role = src_map.local_role
        folded[source] = target
        result["replayed"].append((source, target))
    return result


def apply_approved_reviews(cur, meeting, meeting_uuid: str) -> dict:
    """Overlay approved speaker_reviews onto meeting.speakers before upsert.

    A review row is a complete identity snapshot, so an approved row overwrites
    the mapping's identity fields (null means cleared). A marked row (speaker_status
    set) carries no identity at all: name and every link are cleared. An approved
    review whose label is not in the new run is reset to ``proposed`` (its picks
    stay as hints) and the meeting must be published as a draft.

    A label whose review row is NOT approved (a reviewer edited it after approval)
    keeps the identity last approved into meetings.speakers (id_method =
    'human_review') instead of the local one, so the pending edit cannot be
    bypassed by a re-publish.

    Returns {"applied": [labels], "reset": [labels], "back_to_draft": bool}.
    """
    result = {"applied": [], "reset": [], "back_to_draft": False}
    rows = _read_with_savepoint(
        cur, "speaker_reviews_read",
        """
        SELECT label, status, speaker_status, display_name,
               politician_id, politician_slug, local_slug
        FROM meetings.speaker_reviews
        WHERE meeting_id = %s
        """,
        (meeting_uuid,),
    )
    if rows is None:
        return result

    pending = [r[0] for r in rows if r[1] != "approved" and r[0] in meeting.speakers]
    if pending:
        _keep_last_approved(cur, meeting, meeting_uuid, pending)

    for label, status, speaker_status, display_name, pol_id, pol_slug, local_slug in rows:
        if status != "approved":
            continue
        mapping = meeting.speakers.get(label)
        if mapping is None:
            cur.execute(
                """
                UPDATE meetings.speaker_reviews
                SET status = 'proposed', approved_by = NULL, approved_at = NULL,
                    updated_at = NOW()
                WHERE meeting_id = %s AND label = %s
                """,
                (meeting_uuid, label),
            )
            result["reset"].append(label)
            result["back_to_draft"] = True
            continue
        if speaker_status:
            _clear_identity(mapping, speaker_status)
        else:
            # local_role belongs to whoever the new run matched; keep it only when the
            # approved person is that same local person.
            if pol_id or pol_slug or not local_slug or local_slug != mapping.local_slug:
                mapping.local_role = None
            mapping.speaker_name = display_name
            mapping.politician_id = pol_id
            mapping.politician_slug = pol_slug
            mapping.local_slug = local_slug
        mapping.speaker_status = speaker_status
        _mark_human_review(meeting, mapping, label)
        result["applied"].append(label)
    return result


def _mark_human_review(meeting, mapping, label: str) -> None:
    mapping.id_method = "human_review"
    mapping.confidence = 1.0
    mapping.needs_review = False
    for seg in meeting.segments:
        if seg.speaker_label == label:
            seg.speaker_name = mapping.speaker_name


def _keep_last_approved(cur, meeting, meeting_uuid: str, labels: list[str]) -> None:
    """For labels with an unapproved review, overlay the identity currently in
    meetings.speakers when it came from an approval (id_method = 'human_review')."""
    cur.execute(
        """
        SELECT label, display_name, politician_id, politician_slug, local_slug
        FROM meetings.speakers
        WHERE meeting_id = %s AND id_method = 'human_review' AND label = ANY(%s)
        """,
        (meeting_uuid, list(labels)),
    )
    for label, name, pol_id, pol_slug, local_slug in cur.fetchall():
        mapping = meeting.speakers.get(label)
        if mapping is None:
            continue
        pol_id = str(pol_id) if pol_id else None
        if pol_id or pol_slug or not local_slug or local_slug != mapping.local_slug:
            mapping.local_role = None
        mapping.speaker_name = name
        mapping.politician_id = pol_id
        mapping.politician_slug = pol_slug
        mapping.local_slug = local_slug
        if name or pol_id or pol_slug or local_slug:
            mapping.speaker_status = None
        _mark_human_review(meeting, mapping, label)


def _fetch_embeddings(base: str, key: str, meeting_uuid: str):
    """(embeddings dict or None, error text or None) for one meeting's bucket file."""
    url = f"{base}/storage/v1/object/{REVIEW_BUCKET}/{meeting_uuid}/embeddings.json"
    try:
        resp = requests.get(
            url, headers={"Authorization": f"Bearer {key}", "apikey": key}, timeout=120)
        if resp.status_code >= 400:
            return None, f"HTTP {resp.status_code}"
        data = resp.json()
    except requests.RequestException as exc:
        return None, f"network error: {exc}"
    except ValueError as exc:
        return None, f"bad JSON: {exc}"
    if not isinstance(data, dict):
        return None, "embeddings.json is not an object"
    return data, None


_ENROLL_SQL = """
SELECT r.meeting_id, m.slug, r.label, r.display_name,
       r.politician_id, r.politician_slug, r.local_slug,
       lp.role, r.speaker_status, r.learn_voice,
       (SELECT count(*) FROM meetings.segments s
          JOIN meetings.speakers sp ON sp.id = s.speaker_id
         WHERE sp.meeting_id = r.meeting_id AND sp.label = r.label)
FROM meetings.speaker_reviews r
JOIN meetings.meetings m ON m.id = r.meeting_id
LEFT JOIN meetings.local_people lp ON lp.slug = r.local_slug
WHERE r.status = 'approved' AND r.learn_voice
"""


def fetch_approved_for_enroll(since: str | None, conn=None) -> list[dict]:
    """Approved, learn_voice reviews with their meeting's bucket embedding.

    Each dict carries ``embedding`` (list, may hold nulls) or None when the
    meeting's embeddings.json or that label is missing. A missing
    speaker_reviews table means nothing to enroll.
    """
    import psycopg2.errors

    own = conn is None
    if own:
        import psycopg2
        from src.publish import _require_db_url
        conn = psycopg2.connect(_require_db_url())
    try:
        sql, params = _ENROLL_SQL, None
        if since:
            sql += " AND r.approved_at >= %s"
            params = (since,)
        cur = conn.cursor()
        try:
            cur.execute(sql, params)
            rows = cur.fetchall()
        except psycopg2.errors.UndefinedTable:
            conn.rollback()
            print("  meetings.speaker_reviews does not exist yet; nothing to enroll.")
            return []
    finally:
        if own:
            conn.close()

    base, key = _config()
    cache: dict[str, tuple] = {}
    out: list[dict] = []
    for (mid, slug, label, name, pid, pslug, lslug, role, status, learn, segs) in rows:
        mid = str(mid)
        if mid not in cache:
            cache[mid] = _fetch_embeddings(base, key, mid)
            if cache[mid][1]:
                print(f"  [enroll] meeting {slug}: embeddings unavailable ({cache[mid][1]})")
        data, err = cache[mid]
        emb = (data or {}).get(label)
        out.append({
            "meeting_uuid": mid, "meeting_slug": slug, "label": label,
            "display_name": name,
            "politician_id": str(pid) if pid else None, "politician_slug": pslug,
            "local_slug": lslug, "local_role": role, "speaker_status": status,
            "learn_voice": bool(learn), "seg_count": int(segs or 0), "embedding": emb,
            "embedding_error": err,
        })
    return out
