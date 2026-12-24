"""What the feed does when a source fails: a second source for prices, then the last good figure.

Prices, volume and dividends come from Nasdaq. When Nasdaq does not answer:
  SATA, SATS              Strive's own daily bars (the same closes and volume, a year back)
  STRC, STRF, STRK, STRD  the last close on Strategy's own feed, added to the closes already published
A figure with no second source keeps the last published one, with its own date, marked stale and "kept" with
the reason. Nothing is estimated: a day missing between two closes is never filled in, so the daily record
then stays at its last unbroken day while the price itself moves on.
"""
from __future__ import annotations

import datetime as dt

KEEP = ("close_usd", "stated_rate_pct", "avg_volume_30d")
SETTLED = dt.timedelta(hours=1)     # a quote this old no longer moves: the session is over
SESSION_OVER = dt.time(21, 15)       # UTC; 4:15 pm New York in winter, 5:15 in summer


def _utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def strive_bars(agg: dict, sym: str, now: dt.datetime | None = None) -> list[tuple[dt.date, float, int]]:
    """(date, close, volume) from Strive's daily bars, newest first; a session still open is left out."""
    now = now or _utc()
    out = []
    for b in ((agg.get("data") or {}).get("preferredStockAggregates") or {}).get(sym) or []:
        at = dt.datetime.fromtimestamp(b["t"] / 1000, dt.timezone.utc)
        close = float(b["c"])
        if not 1 < close < 10_000:
            raise ValueError(f"{sym} close {close} out of range")
        if now >= dt.datetime.combine(at.date(), SESSION_OVER, dt.timezone.utc):
            out.append((at.date(), close, int(round(float(b["v"])))))
    if not out:
        raise ValueError(f"no {sym} price bars")
    return sorted(out, reverse=True)


def strategy_close(kpi: list | dict, now: dt.datetime | None = None) -> tuple[dt.date, float]:
    """(date, last regular-session price) from Strategy's feed; refused while the session is open."""
    now = now or _utc()
    row = kpi[0] if isinstance(kpi, list) else kpi
    at = dt.datetime.fromisoformat(row["timeStampUtc"].replace("Z", "")).replace(tzinfo=dt.timezone.utc)
    close = float(row["ufPrice"])
    if not 1 < close < 10_000:
        raise ValueError(f"close {close} out of range")
    if now - at < SETTLED:
        raise ValueError("the session is still open")
    return at.date(), close


def kept_rows(old: dict | None) -> list[tuple[dt.date, float]]:
    """The closes already published for one instrument, newest first."""
    rows = ((old or {}).get("closes") or {}).get("rows") or []
    return sorted(((dt.date.fromisoformat(str(d)[:10]), float(c)) for d, c in rows), reverse=True)


def follows(last: dt.date, new: dt.date) -> bool:
    """True when no weekday lies between two closes, so adding `new` leaves no hole."""
    days = [last + dt.timedelta(days=k) for k in range(1, (new - last).days)]
    return new > last and all(d.weekday() >= 5 for d in days)


def keep(new: dict | None, old: dict | None, today: str) -> dict | None:
    """The last published figure in place of a missing one; the missing one when there is nothing to keep."""
    if not isinstance(new, dict) or new.get("value") is not None:
        return new
    if not isinstance(old, dict) or old.get("value") is None or not (old.get("source") and old.get("fetched_at")):
        return new
    since = (old.get("kept") or {}).get("since") or today
    base = {k: v for k, v in old.items() if k not in ("held", "accepted_after_hold")}
    return {**base, "stale": True, "kept": {"since": since, "reason": new.get("reason")}}


def kept_now(snap: dict) -> list[str]:
    """Every figure in a snapshot carried over from an earlier day, as NAME.field."""
    out = [f"{i['ticker']}.{f}" for i in snap.get("instruments") or [] for f in KEEP
           if isinstance(i.get(f), dict) and i[f].get("kept")]
    return out + [f"{b['id']}.yield_pct" for b in snap.get("benchmarks") or [] if (b.get("yield_pct") or {}).get("kept")]
