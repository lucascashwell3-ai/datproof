"""SATA's rate changes on the first of a month. Strive's dashboard record went on showing 13.25% on 1 January 2027, while
its own page and its payment record gave 13.50%. strive_rate_2027-01-01.json is what both addresses answered that day, cut
down to the rate and the newest payments."""
from __future__ import annotations

import copy
import datetime as dt

import pytest

from datproof_feed import backup, sources
from tests.test_feed_sources import TODAY, fake_fetch, load

NEW_YEAR = dt.date(2027, 1, 1)
SAVED = "strive_rate_2027-01-01.json"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "test-suite test@example.com")


def strive_says(change=None, fail=None):
    """Every saved source, with Strive's rate record and payment record as on 1 January, edited by `change(record, sata)`."""
    saved = copy.deepcopy(load(SAVED))
    if change:
        change(saved["calculated"]["preferredStocks"][0], saved["payments"]["treasury"]["sataDividends"])

    def fetch(url, headers=None, text=False):
        if fail and fail in url:
            raise ConnectionError("source down")
        if "strive.com/api/treasury" in url:
            return saved["payments"]
        return {**fake_fetch()(url), **saved["calculated"]} if "calculated" in url else fake_fetch()(url, headers, text)
    return fetch


def sata(day=NEW_YEAR, **kw) -> tuple[dict, dict, list[str]]:
    """(rate, yield, notes about the rate)"""
    snap = sources.gather(day, fetch=strive_says(**kw))
    ins = next(i for i in snap["instruments"] if i["ticker"] == "SATA")
    return ins["stated_rate_pct"], ins["yield_pct"], [n for n in snap["notes"] if n.startswith("SATA rate")]


def test_a_new_months_rate_is_shown_from_its_first_day():
    rate, y, notes = sata()
    assert (rate["value"], rate["as_of"], rate["source"]) == (13.5, "2027-01-01", "https://strive.com/api/treasury")
    close = next(i for i in sources.gather(NEW_YEAR, fetch=strive_says())["instruments"] if i["ticker"] == "SATA")["close_usd"]
    assert y["value"] == round(13.5 * 100 / close["value"], 3)
    assert notes == ["SATA rate: 13.5% declared for 2027-01, 13.25% in Strive's dashboard record; used the declared one"]


def test_a_rate_declared_early_waits_for_its_month():
    """In mid-November the payment record already named December and 13.25%. November's 13% stood."""
    assert load("strive_payments.json")["treasury"]["sataDividends"]["current"]["month"] == "2026-12"
    assert backup.strive_month_rate(load("strive_payments.json"), TODAY) == 13.0
    rate, _, notes = sata(dt.date(2026, 12, 31))
    assert (rate["value"], notes) == (13.25, [])


def test_once_the_record_has_caught_up_its_date_never_goes_back():
    def caught_up(record, _):
        record["dividend_rate"] = 0.135  # the same row, still dated 24 December
    rate, _, notes = sata(dt.date(2027, 1, 5), change=caught_up)
    assert (rate["value"], rate["as_of"], notes) == (13.5, "2027-01-01", [])

    def next_row(record, _):
        record.update(dividend_rate=0.135, date="2027-01-08")
    rate, _, notes = sata(dt.date(2027, 1, 11), change=next_row)
    assert (rate["value"], rate["as_of"], notes) == (13.5, "2027-01-08", []) and "calculated" in rate["source"]


@pytest.mark.parametrize("bad", [
    lambda _, s: s.pop("current"),
    lambda _, s: s.pop("paid"),
    lambda _, s: s["current"].update(rate=13.5),
    lambda _, s: s["current"].update(rate=None),
    lambda _, s: s.update(current="2027-01"),
])
def test_a_payment_record_that_cannot_be_trusted_leaves_the_dashboard_record(bad):
    rate, _, notes = sata(change=bad)
    assert (rate["value"], rate["as_of"]) == (13.25, "2026-12-24")
    assert len(notes) == 1 and "could not be read" in notes[0], "and the day's result says so"


def test_either_address_alone_still_gives_a_rate():
    rate, _, notes = sata(fail="strive.com/api/treasury")
    assert rate["value"] == 13.25 and "could not be read" in notes[0]
    rate, _, notes = sata(fail="calculated")
    assert (rate["value"], notes) == (13.5, [])


def test_a_month_with_no_word_on_it_changes_nothing():
    doc = load(SAVED)["payments"]
    assert backup.strive_month_rate(doc, dt.date(2027, 2, 1)) is None
    assert backup.strive_month_rate(doc, dt.date(2026, 12, 31)) == 13.25, "December from its own payments"
