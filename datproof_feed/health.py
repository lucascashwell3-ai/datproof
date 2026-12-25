"""How the daily run went, in three sizes, and whether anyone needs to be told.

    python -m datproof_feed.health --site site --step feed=0 --step pages=0 ...

  broken   the site could not be updated: the feed or the pages were not written. The run goes red.
  repair   a main figure (price, stated rate, T-bill, daily record, payments) is behind where it should be. The
           next run tries again by itself; the run goes red only once the same item has been behind for two days.
  note     everything else: a source that did not answer and was replaced by another, a bank average or a broker
           link kept from an earlier day, two sources that differed. Never red.

A price or rate that was held back and later accepted on one source's word is listed under "accepted" for a week.

Writes "health" into site/v1/status.json with the day each repair item was first seen (the feed build carries the
last one over), and prints the list. Exits 0
always; the level goes to GITHUB_OUTPUT as `level`, `red` and `again` (worth a second try in this run).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys

from datproof_feed import market_days

MAIN = ("STRC", "SATA", "SATS")   # the stocks on the page
PLUGIN = "hosted plug-in"         # the step that asks the hosted copy (scripts/listing_gate.py)
MUST = ("feed", "pages")          # steps without which the site did not update
RED_AFTER = 2                     # days the same repair item may stand before the run goes red
TBILL_SESSIONS = 3                # the Treasury posts each evening; more sessions behind than this is late
ACCEPTED_DAYS = 7                 # how long a figure accepted after a hold stays listed for a look
RATE_DAYS = 45                    # a stated rate confirmed longer ago than this has missed a monthly reset


def _day(x) -> dt.date | None:
    return dt.date.fromisoformat(str(x)[:10]) if x else None


def repairs(feed: dict, one: dict[str, dict], now: dt.datetime) -> dict[str, str]:
    """{item: what is wrong} for the main figures. `one` holds instrument/<T>.json by ticker."""
    want = market_days.last_finished(now)
    out = {}
    by = {i.get("ticker"): i for i in feed.get("instruments") or []}
    for t in MAIN:
        ins, full = by.get(t) or {}, one.get(t) or {}
        close, rate = ins.get("close_usd") or {}, ins.get("stated_rate_pct") or {}
        have = _day(close.get("as_of"))
        if close.get("value") is None or have is None:
            out[f"{t} price"] = "no price"
        elif market_days.missed(have, want):
            out[f"{t} price"] = f"last close is {have}, the last session was {want}"
        if close.get("held"):
            out[f"{t} price"] = f"a jump to {close['held'].get('rejected')} is held back until a second source agrees or it stands the next day"
        rows = (full.get("closes") or {}).get("rows") or []
        to = _day(rows[-1][0]) if rows else None
        if to is None or (have and market_days.missed(to, have)):
            out[f"{t} daily record"] = f"stops at {to}, before the last close on {have}"
        set_on = _day(rate.get("as_of"))
        if rate.get("value") is None:
            out[f"{t} rate"] = "no stated rate"
        elif rate.get("held"):
            out[f"{t} rate"] = f"a change to {rate['held'].get('rejected')} is held back until a second source agrees or it stands the next day"
        elif rate.get("kept") or (set_on and (now.date() - set_on).days > RATE_DAYS):
            out[f"{t} rate"] = f"not confirmed since {str(rate.get('fetched_at'))[:10]}"
        if (ins.get("payments") or {}).get("last_paid") is None:
            out[f"{t} payments"] = "no source confirms the payments made"
        pays = [_day(d.get("pay")) for d in full.get("dividends") or []]
        if ins.get("schedule") == "every business day" and (not pays or max(pays) <= now.date()):
            out[f"{t} declared payments"] = f"the list ends {max(pays) if pays else 'before it starts'}; the next month's are needed"
    bill = next((b.get("yield_pct") or {} for b in feed.get("benchmarks") or [] if b.get("id") == "tbill_4w"), {})
    if bill.get("value") is None:
        out["T-bill rate"] = "no rate"
    elif market_days.missed(_day(bill.get("as_of")), want) > TBILL_SESSIONS:
        out["T-bill rate"] = f"last rate is from {bill.get('as_of')}"
    return out


def notes(status: dict, feed: dict, steps: dict[str, int]) -> list[str]:
    out = [f"{name}: did not answer; another source or the last figure was used" for name, s in (status.get("sources") or {}).items() if s != "ok"]
    out += status.get("notes") or []
    out += [f"kept from an earlier day: {k}" for k in status.get("kept") or []]
    out += [f"rate {f}" for f in (feed.get("comparison_rates") or {}).get("failed_checks") or []]
    out += [f"step {n} ended with code {c}; its last good output stays up" for n, c in steps.items() if c and n not in (*MUST, PLUGIN)]
    if steps.get(PLUGIN):
        out.append("the hosted plug-in is not the version in this repository, did not answer, or is behind; this run's log says which")
    return out


def accepted(status: dict, before: dict | None, now: dt.datetime) -> list[dict]:
    """Held figures since accepted on one source's word: this run's and those of the past week, newest per item."""
    out = {a["item"]: a for a in ((before or {}).get("accepted") or []) + (status.get("accepted") or [])}
    return [a for a in out.values() if (now.date() - _day(a["accepted_on"])).days < ACCEPTED_DAYS]


def assess(status: dict, feed: dict, one: dict, steps: dict[str, int], now: dt.datetime, before: dict | None = None) -> dict:
    broken = [f"{n} step failed (code {steps[n]})" for n in MUST if steps.get(n)] + list(status.get("problems") or [])
    if (_day(feed.get("date")) or dt.date.min) < now.date() - dt.timedelta(days=1):  # a run may cross midnight
        broken.append(f"the feed is still dated {feed.get('date')}")
    was = {r["item"]: r["since"] for r in (before or {}).get("repair") or []}
    rep = [{"item": k, "what": v, "since": was.get(k, now.date().isoformat())} for k, v in repairs(feed, one, now).items()]
    old = [r for r in rep if (now.date() - _day(r["since"])).days >= RED_AFTER]
    took = accepted(status, before, now)
    small = notes(status, feed, steps) + [
        f"{a['item']} moved from {a['from']} to {a['to']}, accepted on {a['accepted_on']} after a hold since "
        f"{a['held_since']}: compare it with a second source" for a in took]
    level = "broken" if broken else "repair" if rep else "note" if small else "ok"
    return {"level": level, "red": bool(broken or old), "checked_at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "broken": broken, "repair": rep, "accepted": took, "notes": small}


def _read(p: pathlib.Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def main(argv: list[str] | None = None, now: dt.datetime | None = None) -> int:
    ap = argparse.ArgumentParser(prog="datproof_feed.health")
    ap.add_argument("--site", default="site")
    ap.add_argument("--step", action="append", default=[], metavar="NAME=CODE")
    args = ap.parse_args(argv)
    now = now or dt.datetime.now(dt.timezone.utc)
    v1 = pathlib.Path(args.site) / "v1"
    steps = {}
    for s in args.step:
        name, _, code = s.partition("=")
        steps[name] = int(code) if code.strip().lstrip("-").isdigit() else 1  # no code: the step never finished
    status = _read(v1 / "status.json")
    h = assess(status, _read(v1 / "instruments.json"), {t: _read(v1 / "instrument" / f"{t}.json") for t in MAIN},
               steps, now, status.get("health"))
    if status:
        (v1 / "status.json").write_text(json.dumps({**status, "health": h}, indent=2, ensure_ascii=False) + "\n")
    lines = [f"Run result: {h['level']}"] + [f"BROKEN  {b}" for b in h["broken"]]
    lines += [f"REPAIR  {r['item']}: {r['what']} (since {r['since']})" for r in h["repair"]] + [f"note    {n}" for n in h["notes"]]
    print("\n".join(lines))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("```\n" + "\n".join(lines) + "\n```\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"level={h['level']}\nred={str(h['red']).lower()}\nagain={str(h['level'] in ('broken', 'repair')).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
