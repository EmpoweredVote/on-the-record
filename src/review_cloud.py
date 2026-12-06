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
