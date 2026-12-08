#!/usr/bin/env python
"""One-time backfill: push existing local meetings to the cloud review store.

For every local meeting folder whose slug exists in meetings.meetings:
  * upload the review JSON files (diarization, embeddings, ...) to Storage;
  * upload audio.opus only when meetings.audio_source is a local path;
  * seed meetings.speaker_reviews (ON CONFLICT DO NOTHING) with one complete
    identity snapshot per published speaker.

Usage:
  .venv/bin/python scripts/backfill_review_cloud.py [--apply] [--limit N] [--only SLUG]

Without --apply this is a dry run: it reads the database and prints the plan,
and makes no uploads and no writes. Needs DATABASE_URL, SUPABASE_URL and
SUPABASE_SERVICE_ROLE_KEY in .env.local.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.review_cloud import ReviewUploadError  # noqa: E402  (no env needed at import)

UNIDENTIFIED_NAME = "Unidentified Speaker"
NON_SPEAKER_NAME = "Non-speaker"
BACKFILL_ACTOR = "backfill"


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def normalize_identity(name, politician_id, politician_slug, local_slug, speaker_status) -> dict:
    """Complete identity snapshot; placeholder names become a status with no name.

    A marked speaker (unidentified or non_speaker) carries no identity at all:
    name and every link are None. Placeholder names match case-insensitively
    (the web API's seedOf mirrors this rule). local_slug is dropped when an
    essentials identity is present, mirroring what publishing stores (one
    identity per speaker).
    """
    name = _clean(name)
    status = _clean(speaker_status)
    folded = name.casefold() if name else None
    if folded == UNIDENTIFIED_NAME.casefold():
        status = status or "unidentified"
    elif folded == NON_SPEAKER_NAME.casefold():
        status = status or "non_speaker"
    if status:
        return {"display_name": None, "politician_id": None, "politician_slug": None,
                "local_slug": None, "speaker_status": status}
    pol_id, pol_slug, loc = _clean(politician_id), _clean(politician_slug), _clean(local_slug)
    if pol_id or pol_slug:
        loc = None
    return {
        "display_name": name,
        "politician_id": pol_id,
        "politician_slug": pol_slug,
        "local_slug": loc,
        "speaker_status": status,
    }


def _key(identity: dict) -> tuple:
    name = identity.get("display_name")
    name = " ".join(name.split()).casefold() if name else None
    return (name, identity.get("politician_id"), identity.get("local_slug"),
            identity.get("speaker_status"))


def _has_identity(identity: dict) -> bool:
    return any(identity.get(k) for k in
               ("display_name", "politician_id", "politician_slug", "local_slug", "speaker_status"))


def classify_meeting(local_speakers: dict, db_speakers: dict, db_status: str) -> dict[str, str]:
    """Per published label: approved | proposed | unreviewed.

    Only a ``published`` meeting can be approved (allow-list: status has no CHECK
    constraint and also holds values such as 'scheduled' and 'draft'). In a published
    meeting the live identity wins: it is what the public sees and may hold corrections
    made after publishing, so a differing Mac copy is dropped, never proposed (a later
    approval would otherwise undo those corrections)."""
    out: dict[str, str] = {}
    for label, db_ident in db_speakers.items():
        if db_status == "published":
            out[label] = "approved" if _has_identity(db_ident) else "unreviewed"
            continue
        local = local_speakers.get(label)
        if local is None or not _has_identity(local):
            out[label] = "unreviewed"
        else:
            out[label] = "proposed"
    return out


def _local_speakers(meeting_dir: Path) -> dict:
    data = json.loads((meeting_dir / "transcript_named.json").read_text(encoding="utf-8"))
    out = {}
    for label, m in (data.get("speakers") or {}).items():
        out[label] = normalize_identity(
            m.get("speaker_name"), m.get("politician_id"), m.get("politician_slug"),
            m.get("local_slug"), m.get("speaker_status"))
    return out


def _db_speakers(cur, meeting_uuid) -> dict:
    cur.execute(
        "SELECT label, display_name, politician_id, politician_slug, local_slug "
        "FROM meetings.speakers WHERE meeting_id = %s",
        (meeting_uuid,),
    )
    return {
        label: normalize_identity(name, pol_id, pol_slug, local_slug, None)
        for label, name, pol_id, pol_slug, local_slug in cur.fetchall()
    }


def _seed(cur, meeting_uuid, label, status, ident) -> bool:
    """Insert one row; True if it was inserted, False if already present.

    learn_voice is always FALSE: these identities were already enrolled (or not) by
    the local pipeline, so a first --enroll-approved must not re-learn them all.
    Web-made proposals start FALSE too (ev-accounts CA_0580, #325): a reviewer ticks
    "Learn this voice" to turn it on.
    """
    cur.execute(
        """
        INSERT INTO meetings.speaker_reviews
          (meeting_id, label, status, speaker_status, display_name, politician_id,
           politician_slug, local_slug, proposed_by, proposed_at, approved_by,
           approved_at, updated_at, learn_voice)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s,
                %s, CASE WHEN %s THEN NOW() END, %s, CASE WHEN %s THEN NOW() END, NOW(),
                FALSE)
        ON CONFLICT (meeting_id, label) DO NOTHING
        """,
        (
            meeting_uuid, label, status, ident["speaker_status"], ident["display_name"],
            ident["politician_id"], ident["politician_slug"], ident["local_slug"],
            BACKFILL_ACTOR if status != "unreviewed" else None, status != "unreviewed",
            BACKFILL_ACTOR if status == "approved" else None, status == "approved",
        ),
    )
    return cur.rowcount == 1


def backfill(conn, meetings_dir: Path, *, apply: bool, upload_files, upload_audio,
             only: str | None = None, limit: int | None = None) -> dict:
    summary = {"meetings": 0, "files": 0, "audio": 0, "skipped": [], "warnings": [],
               "counts": {"approved": 0, "proposed": 0, "unreviewed": 0},
               "inserted": {"approved": 0, "proposed": 0, "unreviewed": 0}}
    cur = conn.cursor()
    done = 0
    for mdir in sorted(p for p in Path(meetings_dir).iterdir() if p.is_dir()):
        slug = mdir.name
        if only and slug != only:
            continue
        if not (mdir / "transcript_named.json").is_file():
            continue
        cur.execute(
            "SELECT id, status, audio_source FROM meetings.meetings WHERE slug = %s", (slug,))
        row = cur.fetchone()
        if not row:
            continue
        if limit is not None and done >= limit:
            break
        done += 1
        meeting_uuid, db_status, audio_source = str(row[0]), row[1], row[2] or ""
        try:
            local = _local_speakers(mdir)
        except (OSError, ValueError) as exc:
            summary["skipped"].append((slug, f"unreadable transcript_named.json: {exc}"))
            continue
        db = _db_speakers(cur, meeting_uuid)
        classes = classify_meeting(local, db, db_status)
        audio_path = mdir / "audio.opus"
        local_audio = audio_source.startswith("/")
        want_audio = local_audio and audio_path.is_file()
        if local_audio and not want_audio:
            summary["warnings"].append((slug, "audio_source is a local path but audio.opus is missing"))

        files_n = audio_n = 0
        if apply:
            try:
                uploaded = upload_files(mdir, meeting_uuid)
                if "diarization.json" not in uploaded:
                    raise ReviewUploadError("diarization.json was not uploaded")
                if want_audio:
                    upload_audio(audio_path, meeting_uuid)
            except ReviewUploadError as exc:
                summary["skipped"].append((slug, str(exc)))
                continue
            files_n, audio_n = len(uploaded), int(want_audio)
        else:
            files_n = sum(1 for n in ("diarization.json", "embeddings.json",
                                      "name_suggestions.json", "quality.json")
                          if (mdir / n).is_file())
            audio_n = int(want_audio)

        inserted = dict.fromkeys(classes.values() or (), 0)
        if apply:
            try:
                for label, status in classes.items():
                    ident = local[label] if status == "proposed" else db[label]
                    if _seed(cur, meeting_uuid, label, status, ident):
                        inserted[status] += 1
                conn.commit()
            except psycopg2.Error as exc:
                conn.rollback()
                summary["skipped"].append((slug, f"database error while seeding: {exc}"))
                continue
        for label, status in classes.items():
            summary["counts"][status] += 1
        for status, n in inserted.items():
            summary["inserted"][status] += n
        summary["meetings"] += 1
        summary["files"] += files_n
        summary["audio"] += audio_n
    return summary


def print_summary(summary: dict, apply: bool) -> None:
    mode = "APPLIED" if apply else "DRY RUN (nothing uploaded or written)"
    c = summary["counts"]
    print(f"\nBackfill review cloud: {mode}")
    print(f"  meetings:      {summary['meetings']}")
    print(f"  review files:  {summary['files']}")
    print(f"  audio uploads: {summary['audio']}")
    ins = summary["inserted"]
    for status in ("approved", "proposed", "unreviewed"):
        line = f"  {status}: {c[status]}"
        if apply:
            line += f" (inserted {ins[status]}, already present {c[status] - ins[status]})"
        print(line)
    for slug, reason in summary["warnings"]:
        print(f"  warning {slug}: {reason}")
    print(f"  skipped:       {len(summary['skipped'])}")
    for slug, reason in summary["skipped"]:
        print(f"    - {slug}: {reason}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true",
                    help="upload and seed (default is a dry run)")
    ap.add_argument("--dry-run", action="store_true", help="explicit dry run (the default)")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--only", default=None, help="only this meeting slug")
    args = ap.parse_args(argv)
    apply = args.apply and not args.dry_run

    from gui.env import load_env_local
    load_env_local()  # before src.config so CS_DATA_DIR is visible
    import psycopg2
    from src import config
    from src.publish import _require_db_url
    from src.review_cloud import upload_review_audio, upload_review_files

    conn = psycopg2.connect(_require_db_url())
    try:
        if not apply:
            conn.set_session(readonly=True)  # enforce zero writes in a dry run
        summary = backfill(
            conn, config.MEETINGS_DIR, apply=apply, only=args.only, limit=args.limit,
            upload_files=upload_review_files, upload_audio=upload_review_audio)
    finally:
        conn.close()
    print_summary(summary, apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
