"""Build the day's file: gather every source, check every number names its source, write
days/<date>.json, hash it, publish the /v1/ files, stamp it.

    python -m datproof_feed.build              # writes site/v1
    python -m datproof_feed.build --dry-run    # writes to a temp folder, never stamps
    python -m datproof_feed.build --date 2026-11-13 --out some/folder

The first build of a day writes days/<date>.json, stamped and never rewritten. A later build the same day reads
every source again; when a figure changed it is published, and the record behind it is saved beside the first as
days/<date>-<HHMM>.json, stamped too. So a later run repairs an earlier one, and a figure read earlier the same day
is never lost to a source that fails later.
A failed source, a disagreement or an over-limit move never stops the files: backup.py and sources.py say what is
used instead, and status.json lists it (held, kept, notes). Exit code 1 means the files were not written.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
import tempfile

from datproof_feed import backup, publish, snapshot, sources

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "site" / "v1"


def _dump(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None, fetch=None) -> int:
    ap = argparse.ArgumentParser(prog="datproof_feed.build")
    ap.add_argument("--dry-run", action="store_true", help="write to a temp folder; never stamp")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--date", help="build date, YYYY-MM-DD (default: today, UTC)")
    args = ap.parse_args(argv)

    today = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(dt.timezone.utc).date()
    out = pathlib.Path(tempfile.mkdtemp(prefix="datproof-feed-")) if args.dry_run else pathlib.Path(args.out)
    days = out / "days"
    days.mkdir(parents=True, exist_ok=True)
    day_file = days / f"{today.isoformat()}.json"

    # A dry run compares with, and falls back to, the same published days a real run would.
    real_days = pathlib.Path(args.out) / "days"
    before = publish.previous_day(real_days, today.isoformat())
    latest = publish.previous_day(real_days, (today + dt.timedelta(days=1)).isoformat())
    snap = sources.gather(today, fetch=fetch or sources._get, prev=latest)
    # An over-limit one-day move keeps the last published figure (see sources.JUMP_LIMITS).
    sources.hold_jumps(snap, latest)
    rescue(snap, latest, today)
    errors = snapshot.validate(snap)
    status = {"date": snap["date"], "built_at": snap["built_at"], "sources": snap["sources"],
              "source_errors": snap.get("source_errors", {}), "problems": snap["problems"] + errors,
              "notes": snap.get("notes", []), "nulls": snapshot.nulls(snap), "stale": snapshot.stale(snap),
              "held": [], "accepted": [], "kept": [], "snapshot": None, "snapshot_sha256": None, "stamp": None,
              "health": _last_health(out)}  # health.py writes today's over it

    if status["problems"]:
        status["stamp"] = "skipped (day file not written)"
        (out / "status.json").write_text(_dump(status))
        print(_dump(status), end="")
        print(f"not written: {len(status['problems'])} problem(s); status in {out}", file=sys.stderr)
        return 1

    if day_file.exists():
        latest_file = publish.newest_file(days, today.isoformat())
        saved = json.loads(latest_file.read_text())
        if figures(saved) == figures(snap):
            snap, day_file = saved, latest_file  # nothing new since the last build today
        else:
            day_file = days / f"{today.isoformat()}-{dt.datetime.now(dt.timezone.utc):%H%M}.json"
    wrote = not day_file.exists()
    if wrote:
        day_file.write_text(_dump(snap))
    status["snapshot"] = f"days/{day_file.name}"
    status["snapshot_sha256"] = snapshot.sha256_file(day_file)
    status["held"] = sources.held_now(snap)
    status["accepted"] = sources.accepted_now(snap)
    status["kept"] = backup.kept_now(snap)
    publish.publish(snap, out, before)
    if args.dry_run:
        status["stamp"] = "skipped (dry run)"
    elif not wrote:
        status["stamp"] = "skipped (no figure changed since the last build today)"
    else:
        older = sorted(p for i in range(8) for p in days.glob(f"{(today - dt.timedelta(days=i)).isoformat()}*.json.ots"))
        status["stamp"] = snapshot.stamp(day_file, older)
    (out / "status.json").write_text(_dump(status))
    print(_dump(status), end="")
    print(f"day file: {day_file}" + ("" if wrote else " (kept existing)"), file=sys.stderr)
    if status["held"]:
        print(f"held back (over the one-day limit, last good figure kept): {', '.join(status['held'])}", file=sys.stderr)
    return 0


def _last_health(out: pathlib.Path) -> dict | None:
    try:
        return json.loads((out / "status.json").read_text()).get("health")
    except (OSError, ValueError):
        return None


def figures(node):
    """A snapshot without its clock times, to tell whether any figure changed."""
    if isinstance(node, dict):
        return {k: figures(v) for k, v in node.items()
                if k not in ("fetched_at", "built_at", "source_errors", "sources", "notes", "price_backup", "dividends_reason")}
    return [figures(v) for v in node] if isinstance(node, list) else node


def rescue(snap: dict, latest: dict | None, today: dt.date) -> None:
    """An instrument with a figure that fails the source check is swapped for its last published self, in place."""
    was = {i.get("ticker"): i for i in (latest or {}).get("instruments") or []}
    for n, inst in enumerate(snap["instruments"]):
        errs = snapshot.validate({"instruments": [inst]})
        if errs and inst["ticker"] in was:
            snap["instruments"][n] = sources.whole_from_last(was[inst["ticker"]], errs[0], today)
            snap.setdefault("notes", []).append(f"{errs[0]}; the last published figures are shown")


if __name__ == "__main__":
    sys.exit(main())
