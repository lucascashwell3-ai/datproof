"""May a repair to the daily job go out? Compares a rehearsal of the repair with the site as published.

    python -m datproof_feed.repair_check --live site --rehearsal /tmp/site --base origin/main

A repair may change how a figure is fetched, never what a healthy figure says. It passes only when:
  files    only the source readers changed, and tests were added, none edited away
  figures  every published figure is still there: the same value for the same day, or a newer day within the one-day
           limits; no past close or payment is rewritten
  result   the rehearsal is not broken, nothing new is behind, and something that was wrong is now right
Anything else is a change for a person to approve. Exit 0 is a pass; 1 lists why not.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

from datproof_feed import backup, sources

READERS = {f"datproof_feed/{n}.py" for n in ("sources", "backup", "rates", "backing", "strive_sata", "brokers")}
# The limits that decide whether a figure is believed. Loosening one is not a repair.
LIMITS = re.compile(r"^\s*(JUMP_LIMITS|AGREE|SETTLED|AMOUNT_TOLERANCE|QUARTERLY_MAX_GAP|VALUE_RANGE|MOVE_MAX|STALE_DAYS|"
                    r"INFLATION_STALE_DAYS|HELD_MOVE_MAX|BACKING_RANGE|PRICE_GAP_MAX|DEBT_GAP_MAX)\s*=")
RATE_MOVE = 2.0  # points, for bank and fund rates


def files(numstat: str, diff: str) -> list[str]:
    """What is wrong with the list of changed files. `numstat` and `diff` are git's own output."""
    out, new_tests = [], 0
    for line in numstat.strip().splitlines():
        added, gone, path = line.split("\t")
        if path.startswith("tests/"):
            if gone != "0":
                out.append(f"{path}: lines of an existing test were removed or changed")
            new_tests += path.endswith(".py") and added not in ("0", "-")
        elif path not in READERS:
            out.append(f"{path}: not one of the source readers")
    if not new_tests:
        out.append("no test was added")
    for line in diff.splitlines():
        if line[:1] in "+-" and line[:3] not in ("+++", "---") and LIMITS.match(line[1:]):
            out.append(f"a limit was changed: {line[1:].strip()[:80]}")
    return out


def _figures(feed: dict) -> dict[str, tuple[dict, str, float]]:
    """{name: (figure, how a move is measured, its limit)} for every figure read from a source."""
    out = {}
    for i in feed.get("instruments") or []:
        for f in ("close_usd", "stated_rate_pct"):
            out[f"{i['ticker']} {f}"] = (i.get(f) or {}, *sources.JUMP_LIMITS[f])
    for b in feed.get("benchmarks") or []:
        out[b["id"]] = (b.get("yield_pct") or {}, *sources.JUMP_LIMITS["yield_pct"])
    for r in (feed.get("comparison_rates") or {}).get("rates") or []:
        out[r["id"]] = (r.get("yield_pct") or {}, "points", RATE_MOVE)
    out["inflation"] = (feed.get("inflation_yoy_pct") or {}, "points", RATE_MOVE)
    return out


def figures(live: dict, new: dict) -> list[str]:
    out, after = [], _figures(new)
    for name, (was, kind, limit) in _figures(live).items():
        if was.get("value") is None:
            continue
        now = after.get(name, ({},))[0]
        a, b, day_a, day_b = was["value"], now.get("value"), str(was.get("as_of"))[:10], str(now.get("as_of"))[:10]
        if b is None:
            out.append(f"{name}: {a} is gone")
        elif day_b < day_a:
            out.append(f"{name}: goes back from {day_a} to {day_b}")
        elif day_a == day_b and not (a == b or name.endswith("close_usd") and backup.agree(b, a)):
            out.append(f"{name}: {a} became {b} for the same day, {day_a}")
        elif (abs(b / a - 1) * 100 if kind == "pct" and a else abs(b - a)) > limit:
            out.append(f"{name}: moved from {a} to {b}, over the one-day limit")
    return out


def history(ticker: str, live: dict, new: dict) -> list[str]:
    """Past closes and payments already published must still be there, unchanged."""
    def closes(o):
        c = o.get("closes") or {}
        return {d: v for d, v in (c.get("rows") or []) + (c.get("pending") or [])}

    def pays(o):
        return {d["pay"]: d["usd"] for d in o.get("dividends") or []}

    out = []
    a, b = closes(live), closes(new)
    first = min(b, default="9999")  # the record is a year long, so its oldest days drop off
    bad = [d for d, v in a.items() if (d >= first or not b) and (d not in b or not backup.agree(b[d], v))]
    if bad:
        out.append(f"{ticker}: {len(bad)} past closes changed or gone, first {min(bad)}")
    a, b = pays(live), pays(new)
    bad = [d for d, v in a.items() if d not in b or abs(b[d] - v) > sources.AMOUNT_TOLERANCE]
    if bad:
        out.append(f"{ticker}: {len(bad)} payments changed or gone, first {min(bad)}")
    return out


def result(live: dict, new: dict) -> list[str]:
    """`live` and `new` are the "health" parts of status.json."""
    def behind(h):
        return {r["item"] for r in h.get("repair") or []}

    out = [f"the rehearsal is broken: {b}" for b in new.get("broken") or []]
    out += [f"now behind, and was not: {i}" for i in sorted(behind(new) - behind(live))]
    better = (len(live.get("broken") or []) > len(new.get("broken") or []) or behind(live) - behind(new)
              or len(new.get("notes") or []) < len(live.get("notes") or []))
    if not new:
        out.append("the rehearsal has no result")
    elif not better:
        out.append("nothing that was wrong is now right")
    return out


def compare(live: pathlib.Path, new: pathlib.Path) -> list[str]:
    def read(root, name):
        try:
            return json.loads((root / "v1" / name).read_text())
        except (OSError, ValueError):
            return {}

    out = figures(read(live, "instruments.json"), read(new, "instruments.json"))
    for t in sources.TICKERS:
        out += history(t, read(live, f"instrument/{t}.json"), read(new, f"instrument/{t}.json"))
    return out + result(read(live, "status.json").get("health") or {}, read(new, "status.json").get("health") or {})


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="datproof_feed.repair_check")
    ap.add_argument("--live", default="site", help="the site as published")
    ap.add_argument("--rehearsal", required=True, help="the site the repaired code just built")
    ap.add_argument("--base", help="the published code to compare files with, such as origin/main")
    args = ap.parse_args(argv)
    why = []
    if args.base:
        why += files(_git("diff", "--numstat", "--no-renames", f"{args.base}...HEAD"), _git("diff", f"{args.base}...HEAD"))
    why += compare(pathlib.Path(args.live), pathlib.Path(args.rehearsal))
    print("Repair check: " + ("needs a person\n" + "\n".join(f"  {w}" for w in why) if why else "pass"))
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())
