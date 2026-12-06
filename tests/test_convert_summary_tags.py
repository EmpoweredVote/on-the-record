"""Tests for scripts/convert_summary_tags.py (one-time name -> [[LABEL]] conversion).

Pure functions are tested directly; the DB flow uses fake connections only.
"""
from __future__ import annotations

import csv
import importlib.util
import pathlib
import sys

from src.summarize import resolve_speaker_tags

_spec = importlib.util.spec_from_file_location(
    "convert_summary_tags",
    pathlib.Path(__file__).resolve().parent.parent / "scripts" / "convert_summary_tags.py")
mod = importlib.util.module_from_spec(_spec)
sys.modules["convert_summary_tags"] = mod  # dataclasses need the module registered
_spec.loader.exec_module(mod)

NAMES = {"SPEAKER_01": "Jane Doe", "SPEAKER_02": "Ann", "SPEAKER_03": "Bob Roe"}


def test_name_replaced_by_tag():
    assert mod.tag_text("Jane Doe moved to adopt.", NAMES) == "[[SPEAKER_01]] moved to adopt."


def test_possessive_replaced():
    assert mod.tag_text("Jane Doe's motion", NAMES) == "[[SPEAKER_01]]'s motion"


def test_longer_name_wins():
    names = {"SPEAKER_01": "Jane Doe", "SPEAKER_02": "Jane"}
    assert mod.tag_text("Jane Doe and Jane spoke", names) == "[[SPEAKER_01]] and [[SPEAKER_02]] spoke"


def test_raw_label_replaced():
    assert mod.tag_text("SPEAKER_07 objected.", NAMES) == "[[SPEAKER_07]] objected."


def test_existing_tag_untouched():
    assert mod.tag_text("[[SPEAKER_01]] (Jane Doe) spoke", NAMES) == "[[SPEAKER_01]] ([[SPEAKER_01]]) spoke"
    assert mod.tag_text("[[SPEAKER_01]] spoke", NAMES) == "[[SPEAKER_01]] spoke"


def test_partial_word_not_replaced():
    assert mod.tag_text("The Annual report", NAMES) == "The Annual report"
    assert mod.tag_text("Ann spoke", NAMES) == "[[SPEAKER_02]] spoke"


def test_case_sensitive():
    assert mod.tag_text("jane doe spoke", NAMES) == "jane doe spoke"


def test_ambiguous_name_untouched_and_reported():
    names = {"SPEAKER_01": "Jane Doe", "SPEAKER_02": "Jane Doe", "SPEAKER_03": "Bob Roe"}
    assert mod.ambiguous_names(names) == ["Jane Doe"]
    assert mod.tag_text("Jane Doe and Bob Roe", names) == "Jane Doe and [[SPEAKER_03]]"


def test_placeholder_names_never_tagged():
    names = {"SPEAKER_01": "Unidentified Speaker", "SPEAKER_02": "Non-speaker", "SPEAKER_03": None}
    text = "An Unidentified Speaker and a Non-speaker"
    assert mod.tag_text(text, names) == text
    assert mod.ambiguous_names(names) == []


def test_vague_mention_detected():
    assert mod.vague_mentions("An unidentified speaker and a public commenter; Speaker 4 too") == [
        "unidentified speaker", "a public commenter", "speaker 4"]
    assert mod.vague_mentions("[[SPEAKER_01]] spoke") == []


def test_round_trip():
    text = "Jane Doe's motion; Bob Roe seconded. Ann agreed."
    assert resolve_speaker_tags(mod.tag_text(text, NAMES), NAMES) == text


def test_convert_summary_prose_only():
    summary = {
        "executive_summary": "Jane Doe led.",
        "key_decisions": ["Bob Roe moved."],
        "highlights": ["Ann spoke."],
        "sections": [
            {"section_type": "discussion", "title": "Jane Doe intro", "content": "Bob Roe said hi.", "start": 1},
            {"section_type": "roll_call", "title": "Roll call", "content": "Present: Jane Doe, Bob Roe"},
            {"section_type": "vote", "title": "Vote", "content": "Ayes: Jane Doe"},
        ],
        "model": "Jane Doe-model",
        "generated_at": "2026-01-01",
    }
    conv = mod.convert_summary(summary, NAMES)
    new, vague, amb = conv.summary, conv.vague, conv.ambiguous
    assert new["executive_summary"] == "[[SPEAKER_01]] led."
    assert new["key_decisions"] == ["[[SPEAKER_03]] moved."]
    assert new["highlights"] == ["[[SPEAKER_02]] spoke."]
    # Titles are never tagged: meeting_topics.section_title copies them as plain text.
    assert new["sections"][0]["title"] == "Jane Doe intro"
    assert new["sections"][0]["content"] == "[[SPEAKER_03]] said hi."
    assert new["sections"][0]["start"] == 1
    assert new["sections"][1] == summary["sections"][1]
    assert new["sections"][2] == summary["sections"][2]
    assert new["model"] == "Jane Doe-model" and new["generated_at"] == "2026-01-01"
    assert summary["executive_summary"] == "Jane Doe led."  # input not mutated
    assert vague == [] and amb == []


def test_convert_summary_reports_ambiguous_present_in_prose():
    names = {"SPEAKER_01": "Jane Doe", "SPEAKER_02": "Jane Doe"}
    conv = mod.convert_summary({"executive_summary": "Jane Doe and an unknown speaker"}, names)
    new, vague, amb = conv.summary, conv.vague, conv.ambiguous
    assert new["executive_summary"] == "Jane Doe and an unknown speaker"
    assert amb == ["Jane Doe"] and vague == ["unknown speaker"]


# ---- DB flow with fakes ----

class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if "FROM meetings.meetings" in sql:
            self._rows = self.conn.meetings
        elif "FROM meetings.speakers" in sql:
            self._rows = self.conn.speakers

    def fetchall(self):
        return self._rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self):
        self.executed = []
        self.session = None
        self.commits = 0
        self.meetings = [
            ("id-1", "m-one", {"executive_summary": "Jane Doe led."}),
            ("id-2", "m-two", {"executive_summary": "Nothing to tag, an unidentified speaker."}),
        ]
        self.speakers = [("id-1", "SPEAKER_01", "Jane Doe"), ("id-2", "SPEAKER_01", "Bob Roe")]

    def set_session(self, **kw):
        self.session = kw

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.commits += 1
        return False


def test_dry_run_is_readonly_and_writes_nothing(tmp_path):
    conn = FakeConn()
    report = tmp_path / "r.csv"
    stats = mod.run(conn, apply=False, report_path=report)
    assert conn.session.get("readonly") is True
    assert not any(sql.lstrip().upper().startswith("UPDATE") for sql, _ in conn.executed)
    assert stats == {"scanned": 2, "changed": 1, "vague": 1, "ambiguous": 0}
    rows = {r["slug"]: r for r in csv.DictReader(report.open())}
    assert rows["m-two"]["vague_mentions"] == "unidentified speaker"
    assert rows["m-one"]["replacements"] == "Jane Doe:1"  # every change is listed


def test_apply_updates_only_changed_meetings(tmp_path):
    conn = FakeConn()
    mod.run(conn, apply=True, report_path=tmp_path / "r.csv")
    updates = [(s, p) for s, p in conn.executed if s.lstrip().upper().startswith("UPDATE")]
    assert len(updates) == 1
    assert updates[0][1][1] == "id-1"
    assert not conn.session or not conn.session.get("readonly")


def test_raw_label_outcomes_reported():
    names = {"SPEAKER_01": "Jane Doe", "SPEAKER_02": None, "SPEAKER_03": "  "}
    text = "SPEAKER_01, SPEAKER_02, SPEAKER_03 and SPEAKER_09 spoke."
    conv = mod.convert_summary({"executive_summary": text}, names)
    assert conv.raw_labels == {
        "SPEAKER_01": "named:Jane Doe", "SPEAKER_02": "empty_name",
        "SPEAKER_03": "empty_name", "SPEAKER_09": "no_row"}
    assert conv.summary["executive_summary"].count("[[") == 4


def test_whitespace_padded_name_skipped_and_reported():
    names = {"SPEAKER_01": "Jane Doe "}
    conv = mod.convert_summary({"executive_summary": "Jane Doe spoke."}, names)
    assert conv.summary["executive_summary"] == "Jane Doe spoke."
    assert conv.skipped_names == ["Jane Doe"]


def test_replacements_and_single_word_names():
    conv = mod.convert_summary(
        {"executive_summary": "Jane Doe, Ann, Jane Doe and SPEAKER_07."}, NAMES)
    assert conv.replacements == {"Jane Doe": 2, "Ann": 1, "SPEAKER_07": 1}
    assert conv.single_word_names == ["Ann"]


def test_report_csv_has_new_columns(tmp_path):
    conn = FakeConn()
    conn.meetings = [("id-1", "m-one", {"executive_summary": "Jane Doe and SPEAKER_09"})]
    conn.speakers = [("id-1", "SPEAKER_01", "Jane Doe")]
    report = tmp_path / "r.csv"
    mod.run(conn, apply=False, report_path=report)
    row = next(csv.DictReader(report.open()))
    assert row["raw_labels"] == "SPEAKER_09=no_row"
    assert row["replacements"] == "Jane Doe:1; SPEAKER_09:1"


def test_apply_commits_once_per_changed_meeting(tmp_path):
    conn = FakeConn()
    mod.run(conn, apply=True, report_path=tmp_path / "r.csv")
    # one commit after the read, plus one per changed meeting (1 changed)
    assert conn.commits == 2
