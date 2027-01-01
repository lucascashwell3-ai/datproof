"""What the feed does when a source fails: a second source for prices, then the last good figure.

Prices, volume and dividends come from Nasdaq. When Nasdaq does not answer:
  SATA, SATS              Strive's own daily bars (the same closes and volume, a year back)
  STRC, STRF, STRK, STRD  the last close on Strategy's own feed, added to the closes already published, and its
                          own average trading value in dollars (it gives no share count to average)
Dividends then come from the issuers' own lists (Strategy's feed, Strive's payment record), on top of the list
already published. data/record_fills.json holds closes and declared dividends read from a named page for days no
source covered. A figure with no second source keeps the last published one, with its own date, marked stale and
"kept" with the reason. Nothing is estimated: when a session's close is missing, the daily record stops at the
last unbroken day, and the closes after it wait in "pending" until the hole is filled.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib

from datproof_feed import market_days
from datproof_feed.strive_sata import price_bars

KEEP = ("close_usd", "stated_rate_pct", "avg_volume_30d")
SETTLED = dt.timedelta(minutes=30)  # a quote this old no longer moves: the session is over
SESSION_OVER = market_days.SESSION_OVER
AGREE = 0.005                        # two sources within half a percent say the same price
FILLS_FILE = pathlib.Path(__file__).resolve().parents[1] / "data" / "record_fills.json"


def _utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def fills(kind: str, sym: str) -> list | dict:
    """The filled-in rows for one instrument; empty when there are none or the file cannot be read."""
    try:
        return json.loads(FILLS_FILE.read_text())[kind][sym]
    except (OSError, ValueError, KeyError):
        return []


def strive_bars(agg: dict, sym: str, now: dt.datetime | None = None) -> list[tuple]:
    """(date, close, volume) from Strive's daily bars, newest first; a session still open is left out. Without the
    volume, (date, close), when any bar lacks it: an average over part of the days would be wrong."""
    now = now or _utc()
    out = [r for r in price_bars(agg, sym) if now >= dt.datetime.combine(r[0], SESSION_OVER, dt.timezone.utc)]
    if not out:
        raise ValueError(f"no {sym} price bars")
    return out if all(v is not None for *_, v in out) else [r[:2] for r in out]


def strategy_closes(kpi: list | dict, now: dt.datetime | None = None) -> list[tuple[dt.date, float]]:
    """The newest finished session's close from Strategy's feed and the one before it, newest first. The feed gives
    the last price and its change from the previous close, so one missed day is recovered on the next. While a
    session is open its price is not a close, and only the previous one is returned."""
    now = now or _utc()
    row = kpi[0] if isinstance(kpi, list) else kpi
    at = dt.datetime.fromisoformat(row["timeStampUtc"].replace("Z", "")).replace(tzinfo=dt.timezone.utc)
    price = float(row["ufPrice"])
    out = [(at.date(), price)] if now - at >= SETTLED else []
    try:
        change = abs(float(row["priceVarVal"]))
        out.append((market_days.before(at.date()), round(price + (change if row["negative"] else -change), 2)))
    except (KeyError, TypeError, ValueError):
        pass  # the change is an extra; the price stands without it
    if any(not 1 < c < 10_000 for _, c in out):
        raise ValueError(f"close {price} out of range")
    if not out:
        raise ValueError("the session is still open")
    return out


def strategy_average(kpi: list | dict, now: dt.datetime | None = None) -> tuple[dt.date, int]:
    """(date, average dollars traded a day) from Strategy's feed, which gives it in millions and does not say how many
    days it covers. The unit is proved on the same answer: the day's own dollars, in the same unit, must be the day's
    shares times its price. While a session is open the day's part-count is in it, and it is not used."""
    now = now or _utc()
    row = kpi[0] if isinstance(kpi, list) else kpi
    at = dt.datetime.fromisoformat(row["timeStampUtc"].replace("Z", "")).replace(tzinfo=dt.timezone.utc)
    if now - at < SETTLED:
        raise ValueError("the session is still open")

    def millions(key):
        return float(str(row[key]).replace(",", ""))

    average, day, worked = millions("averageVolume"), millions("dailyVolume"), float(row["sharesVolume"]) * float(row["ufPrice"]) / 1e6
    if not average > 0 or abs(day - worked) > 0.051 + AGREE * worked:  # the feed rounds to 0.1 million
        raise ValueError("the average trading value is not in the unit expected")
    return at.date(), round(average * 1e6)


def kept_rows(old: dict | None) -> list[tuple[dt.date, float]]:
    """The closes already published for one instrument, with any waiting beyond a hole, newest first."""
    closes = (old or {}).get("closes") or {}
    rows = (closes.get("rows") or []) + (closes.get("pending") or [])
    return sorted(((dt.date.fromisoformat(str(d)[:10]), float(c)) for d, c in rows), reverse=True)


def join(*lists) -> tuple[list[tuple[dt.date, float]], list[tuple[dt.date, float]]]:
    """One daily record from several, the first list winning on a shared day: (unbroken rows, rows beyond the first
    missing session), both newest first."""
    seen: dict[dt.date, float] = {}
    for rows in lists:
        for d, c in rows:
            seen.setdefault(d, c)
    days = sorted(seen)
    cut = next((i for i in range(1, len(days)) if not follows(days[i - 1], days[i])), len(days))
    rows = [(d, seen[d]) for d in days]
    return rows[:cut][::-1], rows[cut:][::-1]


def follows(last: dt.date, new: dt.date) -> bool:
    """True when no trading session lies between two closes, so adding `new` leaves no hole."""
    return new > last and market_days.missed(last, new - dt.timedelta(days=1)) == 0


def agree(a: float, b: float) -> bool:
    return abs(a / b - 1) <= AGREE


def same_series(new: list, published: list) -> bool:
    """False when three or more days are in both lists and most of their closes differ: `new` is not this
    instrument's close, whatever its source calls it."""
    was = dict(r[:2] for r in published)
    shared = [agree(r[1], was[r[0]]) for r in new if r[0] in was]
    return len(shared) < 3 or 2 * sum(shared) >= len(shared)


def strive_paid(doc: dict) -> tuple[list[tuple[dt.date, float]], dict[str, dict]]:
    """Strive's payment record: SATA's payments made (pay date, amount), and for each ticker how many were paid and
    when the last one was."""
    t = doc["treasury"]
    paid = [(dt.date.fromisoformat(r["payment_date"]), float(r["amount_per_share"]))
            for r in t["sataDividends"]["paid"] if r.get("status") == "paid"]
    # the count is quoted in a published note, so it is a whole number or it is not used
    counts = {k: v for k, v in t["dividends"].items() if isinstance(v, dict) and type(v.get("paid")) is int
              and v["paid"] > 0 and v.get("last")}
    if not paid or any(not 0 < a < 5 for _, a in paid):
        raise ValueError("payment record empty or out of range")
    return sorted(paid), counts


def strive_month_rate(doc: dict, today: dt.date) -> float | None:
    """SATA's rate for today's month, in percent a year, from Strive's payment record: the month it lists as declared,
    or this month's newest payment. `current` turns to the next month when that is declared, about two weeks early, so
    its month is checked. None when the record says nothing about this month."""
    s, month = doc["treasury"]["sataDividends"], today.isoformat()[:7]
    now = s["current"]
    made = [r for r in s["paid"] if r.get("status") == "paid" and month <= r["payment_date"] <= today.isoformat()]
    if now["month"] == month:
        rate = float(now["rate"])
    elif made:
        rate = float(max(made, key=lambda r: r["payment_date"])["rate"])
    else:
        return None
    if not 0 < rate < 0.5:  # a share of 1, the same range as the other record
        raise ValueError(f"rate {rate} out of range")
    return round(rate * 100, 4)


def add_payments(rows: list, more: list) -> list:
    """`rows` of (ex, pay, amount) plus those of `more` whose pay date is not there yet."""
    have = {p for _, p, _ in rows}
    return sorted(rows + [r for r in more if r[1] not in have])


def keep(new: dict | None, old: dict | None, today: str) -> dict | None:
    """The last published figure in place of a missing one; the missing one when there is nothing to keep. One read
    earlier the same day is simply still current."""
    if not isinstance(new, dict) or new.get("value") is not None:
        return new
    if not isinstance(old, dict) or old.get("value") is None or not (old.get("source") and old.get("fetched_at")):
        return new
    if str(old["fetched_at"])[:10] == today and not old.get("kept"):
        return old
    since = (old.get("kept") or {}).get("since") or today
    base = {k: v for k, v in old.items() if k not in ("held", "accepted_after_hold")}
    return {**base, "stale": True, "kept": {"since": since, "reason": new.get("reason")}}


def kept_now(snap: dict) -> list[str]:
    """Every figure in a snapshot carried over from an earlier day, as NAME.field."""
    out = [f"{i['ticker']}.{f}" for i in snap.get("instruments") or [] for f in KEEP
           if isinstance(i.get(f), dict) and i[f].get("kept")]
    return out + [f"{b['id']}.yield_pct" for b in snap.get("benchmarks") or [] if (b.get("yield_pct") or {}).get("kept")]
