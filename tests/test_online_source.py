"""A meeting that came from an online link keeps that link as its source.

Two published meetings (bloomington-city-council-2026-05-06, 2026-09-30-debate)
lost their links: each was resumed from the downloaded WAV, so audio_source
became a Mac path, the site had no player, and the review backfill tried to
upload audio over Supabase's size limit. The link was in pipeline_state.json
(source_key) the whole time.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.source_key import citation_source, source_key, url_from_source_key

CATS = "https://catstv.blob.core.windows.net/videoarchive/B_CC_260506.m4v"
YT = "https://www.youtube.com/watch?v=-jlCBgtxwRw"
MAC = "/Users/x/CouncilScribe/meetings/m/audio.wav"
WIN = r"C:\Users\x\CouncilScribe\meetings\m\audio.wav"


# --- url_from_source_key ----------------------------------------------------

def test_youtube_key_round_trips_to_a_watch_url():
    assert url_from_source_key("youtube:-jlCBgtxwRw") == YT


def test_url_key_round_trips_to_https():
    assert url_from_source_key(source_key(CATS)) == CATS


def test_url_key_keeps_its_query():
    url = "https://example.org/play?id=7"
    assert url_from_source_key(source_key(url)) == url


@pytest.mark.parametrize("key", [None, "", "file:/tmp/a.wav", "youtube:", "url:", "junk"])
def test_keys_with_no_link_give_none(key):
    assert url_from_source_key(key) is None


# --- citation_source --------------------------------------------------------

@pytest.mark.parametrize("local", [MAC, WIN])
def test_local_input_with_an_online_key_uses_the_link(local):
    assert citation_source(local, "youtube:-jlCBgtxwRw") == YT
    assert citation_source(local, source_key(CATS)) == CATS


def test_url_input_is_kept_as_typed():
    typed = "https://youtu.be/-jlCBgtxwRw?t=5"
    assert citation_source(typed, "youtube:-jlCBgtxwRw") == typed


def test_local_input_with_a_file_key_stays_local():
    # A recording we made ourselves has no online source: keep the path.
    assert citation_source(MAC, source_key(MAC)) == MAC
    assert citation_source(MAC, None) == MAC


# --- publish guard ------------------------------------------------------------

def _meeting(audio_source):
    return SimpleNamespace(meeting_id="m", audio_source=audio_source)


def _state(tmp_path, key):
    (tmp_path / "pipeline_state.json").write_text(json.dumps({"source_key": key}))
    return tmp_path


def test_publish_refuses_a_local_path_when_the_link_is_known(tmp_path):
    from src.publish import _refuse_lost_online_source
    d = _state(tmp_path, "youtube:-jlCBgtxwRw")
    with pytest.raises(RuntimeError) as exc:
        _refuse_lost_online_source(_meeting(MAC), d)
    msg = str(exc.value)
    assert YT in msg and "transcript_named.json" in msg


@pytest.mark.parametrize("audio_source,key", [
    (YT, "youtube:-jlCBgtxwRw"),          # link already stored
    (MAC, None),                           # no state at all
    (MAC, "file:" + MAC),                  # our own recording
    ("", "youtube:-jlCBgtxwRw"),           # nothing stored to compare
])
def test_publish_allows_everything_else(tmp_path, audio_source, key):
    from src.publish import _refuse_lost_online_source
    d = _state(tmp_path, key) if key is not None else tmp_path
    _refuse_lost_online_source(_meeting(audio_source), d)  # no raise


def test_publish_guard_tolerates_a_missing_dir(tmp_path):
    from src.publish import _refuse_lost_online_source
    _refuse_lost_online_source(_meeting(MAC), tmp_path / "absent")
