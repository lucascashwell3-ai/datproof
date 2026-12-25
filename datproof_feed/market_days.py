"""US stock exchange days, worked out by rule, so a holiday is never read as a missing day."""
from __future__ import annotations

import datetime as dt

SESSION_OVER = dt.time(21, 15)  # UTC; 4:15 pm New York in winter, 5:15 in summer


def _nth(y: int, m: int, weekday: int, n: int) -> dt.date:
    first = dt.date(y, m, 1)
    return first + dt.timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _good_friday(y: int) -> dt.date:
    a, b, c = y % 19, y // 100, y % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    month, day = divmod(h + k - 7 * m + 114, 31)
    return dt.date(y, month, day + 1) - dt.timedelta(days=2)


def holidays(y: int) -> set[dt.date]:
    """The exchange's full-day holidays: Saturday ones are taken on Friday (except New Year's Day), Sunday ones on Monday."""
    last_may = max(d for d in (_nth(y, 5, 0, 4), _nth(y, 5, 0, 5)) if d.month == 5)
    out = {_nth(y, 1, 0, 3), _nth(y, 2, 0, 3), _good_friday(y), last_may, _nth(y, 9, 0, 1), _nth(y, 11, 3, 4)}
    for m, d in ((1, 1), (6, 19), (7, 4), (12, 25)):
        day = dt.date(y, m, d)
        if day.weekday() == 5 and m != 1:
            day -= dt.timedelta(days=1)
        elif day.weekday() == 6:
            day += dt.timedelta(days=1)
        if day.weekday() < 5:
            out.add(day)
    return out


def is_session(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def before(d: dt.date) -> dt.date:
    """The session before `d`."""
    d -= dt.timedelta(days=1)
    while not is_session(d):
        d -= dt.timedelta(days=1)
    return d


def last_finished(now: dt.datetime) -> dt.date:
    """The newest session that is over at `now` (UTC)."""
    d = now.date()
    return d if is_session(d) and now.time() >= SESSION_OVER else before(d)


def missed(have: dt.date, want: dt.date) -> int:
    """Sessions after `have`, up to and including `want`."""
    n = 0
    while want > have:
        n += is_session(want)
        want -= dt.timedelta(days=1)
    return n
