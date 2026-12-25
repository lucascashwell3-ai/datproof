"""SATA's dividend rate and the daily price bars of SATA and SATS from Strive's dashboard JSON, for the feed.

parse_sata began as a copy of the one in scripts/fetch_credit.py, so the feed's rate step needs nothing under
scripts/; tests/test_feed_sources.py checks they agree on the same fixture. Here the rate does not depend on the
price bars, and the bars are found by what they hold, not by where they sit, so a renamed or moved list is still read.
"""
from __future__ import annotations

import datetime as dt
import re
import statistics

STRIVE_AGG = "https://strive.com/treasury/api/dashboard/aggregates?fromDate={d0}&toDate={d1}"
STRIVE_PAGE = "https://strive.com/treasury"


class Bad(ValueError):
    """A feed answered but a value failed its check."""


def check(ok: bool, what: str) -> None:
    if not ok:
        raise Bad(what)


def num(x) -> float:
    if isinstance(x, str):
        x = x.replace(",", "").replace("$", "").strip()
    return float(x)


# What Strive calls each part of a daily bar, and other plain names for the same (compared without case or "_").
# Only a session's own close counts: "previousClose" or "adjClose" is another number and is not listed.
CLOSE = ("c", "close", "closeprice", "closingprice")
DAY = ("t", "date", "session", "sessiondate", "tradingday", "day", "timestamp")
VOLUME = ("v", "volume", "shares", "sharevolume", "sharestraded")
LABEL = ("symbol", "ticker")


def _part(row: dict, names: tuple[str, ...]):
    """The first of `names` that holds something in `row`."""
    plain = {str(k).lower().replace("_", ""): v for k, v in row.items()}
    return next((plain[n] for n in names if isinstance(plain.get(n), (str, int, float)) and plain[n] != ""), None)


def bar_day(x) -> dt.date:
    """A bar's trading day from an epoch in seconds or milliseconds (midnight in New York), 2026-11-16 or 11/16/2026."""
    text = str(x).strip()
    if re.fullmatch(r"\d{9,14}(\.0+)?", text):
        n = float(text)
        return dt.datetime.fromtimestamp(n / 1000 if n > 1e11 else n, dt.timezone.utc).date()
    if "/" in text:
        return dt.datetime.strptime(text.split()[0], "%m/%d/%Y").date()
    return dt.date.fromisoformat(text[:10])


def price_bars(agg: dict, sym: str) -> list[tuple[dt.date, float, int | None]]:
    """(day, close, volume or None) for every daily bar that the answer labels `sym`, newest first. The label may be
    the key above the bars, or a symbol beside them or in them. Refused, never guessed: a day with two closes, a
    close out of range, and an answer with no bar labelled `sym`."""
    found: dict[dt.date, tuple[float, int | None]] = {}

    def walk(node, owner: str | None) -> None:
        if isinstance(node, list):
            for x in node:
                walk(x, owner)
        elif isinstance(node, dict):
            owner = str(_part(node, LABEL) or owner or "").upper()
            day, close = _part(node, DAY), _part(node, CLOSE)
            if owner == sym and day is not None and close is not None:
                d, c, v = bar_day(day), num(close), _part(node, VOLUME)
                check(1 < c < 10_000, f"{sym} close {c} out of range")
                check(d not in found or found[d][0] == c, f"{sym}: two closes for {d}")
                found[d] = (c, None if v is None else int(round(num(v))))
            for k, v in node.items():
                walk(v, sym if str(k).upper() == sym else owner)

    walk(agg, None)
    check(bool(found), f"no {sym} price bars")
    return sorted(((d, c, v) for d, (c, v) in found.items()), reverse=True)


def pays_label(pay_dates: list[str], today: dt.date) -> str:
    """How often a security pays: the median gap between its consecutive payment dates over the
    last 90 days. A calendar that fits none of the three shapes is refused rather than guessed."""
    days = sorted({dt.date.fromisoformat(d) for d in pay_dates
                   if today - dt.timedelta(days=90) < dt.date.fromisoformat(d) <= today})
    if len(days) < 2:
        raise Bad("fewer than two payments in the last 90 days")
    gap = statistics.median((b - a).days for a, b in zip(days, days[1:]))
    if gap <= 4:
        return "every business day"
    if 10 <= gap <= 20:
        return "twice a month"
    if 25 <= gap <= 35:
        return "monthly"
    raise Bad(f"payment calendar fits no known schedule (median gap {gap} days)")


def parse_sata(calc: dict, agg: dict, base: dict, today: dt.date) -> dict:
    pref = [p for p in (calc.get("preferredStocks") or []) if p.get("ticker") == "SATA"]
    check(bool(pref), "sata: no preferred record")
    p = pref[0]
    rate = num(p["dividend_rate"])
    check(0 < rate < 0.5, "sata: rate")
    shares = num(p["shares_outstanding"])
    check(shares > 0, "sata: shares")
    try:
        day, price, _ = price_bars(agg, "SATA")[0]
        price_date = day.isoformat()
    except Exception:  # noqa: BLE001 - the price is an extra here; the rate stands without it
        price = price_date = None
    paid = [d["payDate"] for d in base["data"].get("preferredDividends") or [] if d.get("ticker") == "SATA"]
    pays = pays_label(paid, today) if paid else None  # Strive's payment list can be empty; the rate does not need it
    return {"rate_pct": round(rate * 100, 4), "shares": shares, "shares_as_of": p["date"],
            "size_usd": shares * 100, "price": price, "price_date": price_date, "pays": pays,
            "source": STRIVE_PAGE, "feed": STRIVE_AGG.split("?")[0]}
