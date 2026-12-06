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


def upload_review_files(meeting_dir: Path, meeting_uuid: str) -> list[str]:
    """Upload the review JSON files that exist; return the names uploaded."""
    base, key = _config()
    uploaded: list[str] = []
    for name in REVIEW_FILES:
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


def apply_approved_reviews(cur, meeting, meeting_uuid: str) -> dict:
    """Overlay approved speaker_reviews onto meeting.speakers before upsert.

    A review row is a complete identity snapshot, so an approved row overwrites
    the mapping's identity fields (null means cleared). An approved review whose
    label is not in the new run is reset to ``proposed`` (its picks stay as hints)
    and the meeting must be published as a draft.

    Returns {"applied": [labels], "reset": [labels], "back_to_draft": bool}.
    """
    import psycopg2.errors

    result = {"applied": [], "reset": [], "back_to_draft": False}
    # Savepoint: the table may not exist yet, and that error must not abort the
    # caller's transaction.
    cur.execute("SAVEPOINT speaker_reviews_read")
    try:
        cur.execute(
            """
            SELECT label, status, speaker_status, display_name,
                   politician_id, politician_slug, local_slug
            FROM meetings.speaker_reviews
            WHERE meeting_id = %s
            """,
            (meeting_uuid,),
        )
        rows = cur.fetchall()
    except psycopg2.errors.UndefinedTable:
        cur.execute("ROLLBACK TO SAVEPOINT speaker_reviews_read")
        return result
    cur.execute("RELEASE SAVEPOINT speaker_reviews_read")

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
        # local_role belongs to whoever the new run matched; keep it only when the
        # approved person is that same local person.
        if pol_id or pol_slug or not local_slug or local_slug != mapping.local_slug:
            mapping.local_role = None
        mapping.speaker_name = display_name
        mapping.politician_id = pol_id
        mapping.politician_slug = pol_slug
        mapping.local_slug = local_slug
        mapping.speaker_status = speaker_status
        mapping.id_method = "human_review"
        mapping.confidence = 1.0
        mapping.needs_review = False
        for seg in meeting.segments:
            if seg.speaker_label == label:
                seg.speaker_name = display_name
        result["applied"].append(label)
    return result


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
