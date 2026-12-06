#!/usr/bin/env python3
"""One-time conversion of stored meeting summaries from plain names to [[LABEL]] tags.

Summaries written before speaker tags existed contain display names as plain
text. This rewrites each reader-facing prose string so a known speaker's name
becomes `[[SPEAKER_nn]]`, which the API resolves to the current display name.

Default is a DRY RUN on a read-only connection: nothing is written. `--apply`
writes meetings.meetings.summary, one transaction per meeting, and only for
meetings whose summary actually changes.

A name claimed by two labels is ambiguous and is left alone (reported).
Placeholder names ("Unidentified Speaker", "Non-speaker") are never tagged.
roll_call and vote sections are skipped entirely: their member lists are names.
Section titles are never tagged.

This only updates the database. A later re-publish from the Mac rewrites the
summary from the local summary.json (plain names), so re-run this conversion
after any Mac re-publish of a converted meeting, or regenerate the summary.

Usage (standalone scripts do NOT auto-load .env.local):

    set -a; . ./.env.local; set +a
    .venv/bin/python scripts/convert_summary_tags.py [--apply] [--report PATH]

Run --apply only after the API resolves tags on public pages, or readers would
see raw tags.
"""
from __future__ import annotations

import argparse
import copy
import csv
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

VAGUE_PATTERNS = (
    r"\bunidentified speaker\b",
    r"\bunknown speaker\b",
    r"\ban? (?:public )?commenter\b",
    r"\bSpeaker \d+\b",
)

PLACEHOLDER_NAMES = {"unidentified speaker", "non-speaker"}
SKIPPED_SECTION_TYPES = {"roll_call", "vote"}

_TAG_SPLIT_RE = re.compile(r"(\[\[[^\]]*\]\])")
_RAW_LABEL = r"SPEAKER_\d+"


def _usable_names(names_by_label: dict[str, str | None]) -> dict[str, list[str]]:
    """name -> labels claiming it, placeholders and blanks dropped."""
    claims: dict[str, list[str]] = defaultdict(list)
    for label, name in names_by_label.items():
        if not name or name != name.strip() or name.lower() in PLACEHOLDER_NAMES:
            continue  # blank, whitespace-padded (resolvers do not trim) or placeholder
        claims[name].append(label)
    return claims


def ambiguous_names(names_by_label: dict[str, str | None]) -> list[str]:
    """Names claimed by two or more labels, sorted."""
    return sorted(n for n, labels in _usable_names(names_by_label).items() if len(labels) > 1)


def _tag_regex(names_by_label: dict[str, str | None]):
    claims = _usable_names(names_by_label)
    unique = {n: ls[0] for n, ls in claims.items() if len(ls) == 1}
    parts = [re.escape(n) for n in sorted(unique, key=len, reverse=True)]
    parts.append(_RAW_LABEL)
    return re.compile(r"(?<!\w)(" + "|".join(parts) + r")(?!\w)"), unique


def _tag_counted(text: str, names_by_label: dict[str, str | None]):
    """tag_text plus a Counter of what was inserted, keyed by name or raw label."""
    counts: Counter = Counter()
    if not text:
        return text, counts
    rx, unique = _tag_regex(names_by_label)

    def repl(m: re.Match) -> str:
        tok = m.group(1)
        counts[tok] += 1
        return f"[[{unique.get(tok, tok)}]]"

    out = "".join(
        part if i % 2 else rx.sub(repl, part)
        for i, part in enumerate(_TAG_SPLIT_RE.split(text))
    )
    return out, counts


def tag_text(text: str, names_by_label: dict[str, str | None]) -> str:
    """Replace whole-word names and raw SPEAKER_nn labels with [[LABEL]].

    Possessives ("Jane Doe's") keep their suffix. Existing [[...]] tags and
    ambiguous or placeholder names are left untouched.
    """
    return _tag_counted(text, names_by_label)[0]


def vague_mentions(text: str) -> list[str]:
    """Distinct vague speaker references outside [[tags]], lowercased, in order."""
    outside = _TAG_SPLIT_RE.sub(" ", text or "")
    found: list[str] = []
    for pat in VAGUE_PATTERNS:
        for m in re.finditer(pat, outside, re.IGNORECASE):
            s = m.group(0).lower()
            if s not in found:
                found.append(s)
    return found


def _map_prose(value, fn):
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_map_prose(v, fn) for v in value]
    return value


@dataclass
class Conversion:
    summary: dict
    vague: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    skipped_names: list[str] = field(default_factory=list)
    replacements: Counter = field(default_factory=Counter)
    single_word_names: list[str] = field(default_factory=list)
    raw_labels: dict[str, str] = field(default_factory=dict)


def _raw_label_outcome(label: str, names_by_label: dict[str, str | None]) -> str:
    if label not in names_by_label:
        return "no_row"
    name = names_by_label[label]
    if not name or not name.strip():
        return "empty_name"
    return f"named:{name}"


def convert_summary(summary: dict, names_by_label: dict[str, str | None]) -> Conversion:
    """Convert prose and describe every change that alters public text.

    Converts executive_summary, key_decisions, highlights, and each section's
    content. Section titles are kept as plain text (meeting_topics.section_title
    copies them and is shown without tag resolution). Everything else, and
    roll_call/vote sections, is kept.
    """
    new = copy.deepcopy(summary)
    prose_before: list[str] = []
    prose_after: list[str] = []
    counts: Counter = Counter()

    def conv(s: str) -> str:
        prose_before.append(s)
        out, c = _tag_counted(s, names_by_label)
        counts.update(c)
        prose_after.append(out)
        return out

    for key in ("executive_summary", "key_decisions", "highlights"):
        if key in new:
            new[key] = _map_prose(new[key], conv)
    for sec in new.get("sections") or []:
        if not isinstance(sec, dict) or sec.get("section_type") in SKIPPED_SECTION_TYPES:
            continue
        if "content" in sec:
            sec["content"] = _map_prose(sec["content"], conv)

    outside = _TAG_SPLIT_RE.sub(" ", "\n".join(prose_before))

    def present(n: str) -> bool:
        return bool(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", outside))

    raw = {t: _raw_label_outcome(t, names_by_label) for t in counts if re.fullmatch(_RAW_LABEL, t)}
    padded = sorted({n.strip() for n in names_by_label.values()
                     if n and n.strip() and n != n.strip() and present(n.strip())})
    return Conversion(
        summary=new,
        vague=vague_mentions("\n".join(prose_after)),
        ambiguous=[n for n in ambiguous_names(names_by_label) if present(n)],
        skipped_names=padded,
        replacements=counts,
        single_word_names=sorted(t for t in counts if t not in raw and " " not in t),
        raw_labels=raw,
    )


REPORT_COLUMNS = ["slug", "replacements", "single_word_names", "raw_labels",
                  "skipped_names", "vague_mentions", "ambiguous_names"]


def run(conn, apply: bool, report_path: Path) -> dict:
    """Scan every meeting with a summary; write changes only when apply is True."""
    if not apply:
        conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute("SELECT id, slug, summary FROM meetings.meetings WHERE summary IS NOT NULL ORDER BY slug")
        meetings = cur.fetchall()
        cur.execute("SELECT meeting_id, label, display_name FROM meetings.speakers")
        speakers = cur.fetchall()
    conn.commit()

    names: dict[str, dict[str, str | None]] = defaultdict(dict)
    for meeting_id, label, display_name in speakers:
        names[str(meeting_id)][label] = display_name

    stats = {"scanned": 0, "changed": 0, "vague": 0, "ambiguous": 0}
    report_rows = []
    for meeting_id, slug, summary in meetings:
        if not isinstance(summary, dict):
            continue
        stats["scanned"] += 1
        conv = convert_summary(summary, names.get(str(meeting_id), {}))
        new = conv.summary
        if conv.vague:
            stats["vague"] += 1
        if conv.ambiguous:
            stats["ambiguous"] += 1
        if new != summary:
            stats["changed"] += 1
            if apply:
                from psycopg2.extras import Json
                with conn:  # own transaction per meeting
                    with conn.cursor() as cur:
                        cur.execute("UPDATE meetings.meetings SET summary = %s WHERE id = %s",
                                    (Json(new), meeting_id))
        row = {
            "slug": slug,
            "replacements": "; ".join(f"{k}:{v}" for k, v in sorted(conv.replacements.items())),
            "single_word_names": "; ".join(conv.single_word_names),
            "raw_labels": "; ".join(f"{k}={v}" for k, v in sorted(conv.raw_labels.items())),
            "skipped_names": "; ".join(conv.skipped_names),
            "vague_mentions": "; ".join(conv.vague),
            "ambiguous_names": "; ".join(conv.ambiguous),
        }
        if any(v for k, v in row.items() if k != "slug"):
            report_rows.append(row)

    with open(report_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REPORT_COLUMNS)
        w.writeheader()
        w.writerows(report_rows)
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write changed summaries (default: dry run)")
    ap.add_argument("--report", type=Path, help="CSV report path (default: a temp file)")
    args = ap.parse_args()

    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set. Standalone scripts do not load .env.local:\n"
                 "    set -a; . ./.env.local; set +a")
    report = args.report or Path(tempfile.gettempdir()) / f"summary-tags-{date.today()}.csv"

    import psycopg2
    conn = psycopg2.connect(url)
    try:
        stats = run(conn, apply=args.apply, report_path=report)
    finally:
        conn.close()
    print(f"{'APPLIED' if args.apply else 'DRY RUN'}")
    print(f"  meetings scanned: {stats['scanned']}")
    print(f"  meetings changed: {stats['changed']}")
    print(f"  with vague mentions: {stats['vague']}")
    print(f"  with ambiguous names: {stats['ambiguous']}")
    print(f"Report: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
