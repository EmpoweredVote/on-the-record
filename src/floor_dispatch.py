"""Discover new US House floor sessions and dispatch the CREC oracle pipeline.

Run weekly, off-Mac (GitHub Actions). For each calendar date in the lookback
window that (a) has a House Clerk CDN HLS stream (`src.house_cdn.resolve_session`),
(b) has House Congressional Record data (`src.govinfo.has_chamber_data`), and
(c) is not already in the meetings database, run run_local.py once (via
`--house-floor DATE`) as a subprocess to process it and publish it as a
not-live draft.

The Clerk CDN serves public-domain HLS that ffmpeg fetches directly with no
bot-check and no cookies, so this module no longer touches YouTube/yt-dlp.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import os
import subprocess
import sys
from typing import Callable, Optional

from src import govinfo
from src import house_cdn
from src.publish import existing_meeting_slugs


def _date_range(since: str, until: str) -> list[str]:
    """ISO dates from `until` down to `since`, inclusive, newest first."""
    start = _dt.date.fromisoformat(since)
    end = _dt.date.fromisoformat(until)
    out: list[str] = []
    d = end
    while d >= start:
        out.append(d.isoformat())
        d -= _dt.timedelta(days=1)
    return out


def _already_processed(date: str, slugs: set[str]) -> bool:
    """True if any existing meeting slug is a floor meeting on this date."""
    return any(s.startswith(date) and "floor" in s for s in slugs)


def discover_sessions(
    *,
    since: str,
    until: str,
    existing_slugs: set[str],
    has_cdn: Callable[[str], bool],
    has_house: Callable[[str], bool],
) -> list[str]:
    """Dates in range with a CDN stream + House CREC data, not yet processed.

    Newest first (matches `_date_range` order).
    """
    out: list[str] = []
    for date in _date_range(since, until):
        if _already_processed(date, existing_slugs):
            continue
        if not has_cdn(date):
            continue
        if not has_house(date):
            continue
        out.append(date)
    return out


def dispatch(
    date: str,
    *,
    runner: Callable[..., "subprocess.CompletedProcess"] = subprocess.run,
) -> int:
    """Run run_local.py --house-floor for one session, publishing it as a draft.

    Returns the subprocess exit code.
    """
    run_local = os.path.join(os.path.dirname(os.path.dirname(__file__)), "run_local.py")
    argv = [
        sys.executable, run_local,
        "--house-floor", date,
        "--compute", "modal",
        "--no-review",
        "--publish-as-draft",
    ]
    result = runner(argv, check=False)
    return int(getattr(result, "returncode", 1))


def _default_since(lookback_days: int) -> str:
    return (_dt.date.today() - _dt.timedelta(days=lookback_days)).strftime("%Y-%m-%d")


def main(
    argv: Optional[list[str]] = None,
    *,
    clock: Callable[[], "_dt.datetime"] = _dt.datetime.now,
) -> int:
    parser = argparse.ArgumentParser(description="Weekly House-floor discovery + dispatch")
    parser.add_argument("--since", default=None,
                        help="Only sessions on/after this YYYY-MM-DD "
                             "(default: today minus --lookback-days).")
    parser.add_argument("--lookback-days", type=int, default=10)
    parser.add_argument("--max-sessions", type=int, default=6,
                        help="Cap the number of sessions dispatched per run.")
    parser.add_argument("--max-runtime-minutes", type=int, default=None,
                        help="Stop STARTING new sessions once elapsed wall-clock "
                             "exceeds this many minutes (a session already running "
                             "still finishes). Leaves headroom under the job's own "
                             "timeout; undispatched sessions are picked up next run "
                             "(DB dedup — nothing is lost). Default: no limit.")
    parser.add_argument("--dates", default=None,
                        help="Comma-separated YYYY-MM-DD dates to (re)process. Skips "
                             "discovery and the already-in-DB check, so a session "
                             "that is already a draft is run again and updated in "
                             "place (publish upserts by slug). Used to re-process "
                             "sessions whose review files were lost.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the plan; do not dispatch.")
    args = parser.parse_args(argv)

    if args.dates:
        sessions = [d.strip() for d in args.dates.split(",") if d.strip()]
        for d in sessions:
            try:
                if _dt.date.fromisoformat(d).isoformat() != d:
                    raise ValueError
            except ValueError:
                parser.error(f"--dates: {d!r} is not a YYYY-MM-DD date")
        sessions = sessions[: args.max_sessions]
        print(f"Re-processing {len(sessions)} named House-floor session(s).")
    else:
        since = args.since or _default_since(args.lookback_days)
        until = _dt.date.today().isoformat()

        sessions = discover_sessions(
            since=since,
            until=until,
            existing_slugs=existing_meeting_slugs(),
            has_cdn=lambda d: house_cdn.resolve_session(d) is not None,
            has_house=lambda d: govinfo.has_chamber_data(d, "house"),
        )
        sessions = sessions[: args.max_sessions]

        print(f"Discovered {len(sessions)} new House-floor session(s) since {since}.")
    for date in sessions:
        print(f"  {date}")
    if args.dry_run or not sessions:
        return 0

    start = clock()
    failures = 0
    dispatched = 0
    for date in sessions:
        if args.max_runtime_minutes is not None:
            elapsed_min = (clock() - start).total_seconds() / 60.0
            if elapsed_min > args.max_runtime_minutes:
                remaining = sessions[dispatched:]
                print(f"\nStopping: {elapsed_min:.0f}min elapsed > "
                      f"--max-runtime-minutes {args.max_runtime_minutes}. "
                      f"{len(remaining)} session(s) deferred to next run: "
                      f"{', '.join(remaining)}")
                break
        print(f"\n=== Dispatching {date} ===")
        code = dispatch(date)
        dispatched += 1
        if code != 0:
            failures += 1
            print(f"  FAILED ({date}) exit={code}")
    print(f"\nDone: {dispatched - failures} ok, {failures} failed, "
          f"{len(sessions) - dispatched} deferred.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
