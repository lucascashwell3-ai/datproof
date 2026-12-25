"""If Strive renames or moves its daily price bars, the job still reads them. strive_agg_new_layout.json is an invented
answer: real closes to 13 Nov 2026 in another shape, and a made-up session on 16 Nov. A reader that knew one fixed
name kept Friday's close, and lost SATA's rate, which needs no price, with it."""
from __future__ import annotations

import copy
import datetime as dt
import json
import pathlib

import pytest

from datproof_feed import backup, build, sources
from tests.test_feed_sources import TODAY, fake_fetch, load

MONDAY = dt.date(2026, 11, 16)
NEW = json.loads((pathlib.Path(__file__).parent / "fixtures" / "feed" / "strive_agg_new_layout.json").read_text())
CLOSES = {"SATA": 98.12, "SATS": 97.30}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "test-suite test@example.com")
    monkeypatch.setenv("DATPROOF_STAMP", "off")


def strive_says(agg):
    """Every saved source, with Nasdaq down and Strive's price answer replaced by `agg`."""
    def fetch(url, headers=None, text=False):
        return copy.deepcopy(agg) if "aggregates" in url else fake_fetch(fail="nasdaq.com")(url, headers, text)
    return fetch


def of(snap: dict, ticker: str) -> dict:
    return next(i for i in snap["instruments"] if i["ticker"] == ticker)


def monday(tmp_path, agg) -> dict:
    """Friday's build from every source, then Monday's with Nasdaq down and Strive answering `agg`."""
    out = tmp_path / "v1"
    assert build.main(["--out", str(out), "--date", TODAY.isoformat()], fetch=fake_fetch()) == 0
    assert build.main(["--out", str(out), "--date", MONDAY.isoformat()], fetch=strive_says(agg)) == 0
    return json.loads((out / "days" / f"{MONDAY}.json").read_text())


def test_the_new_layout_gives_mondays_closes_and_rate(tmp_path):
    snap = monday(tmp_path, NEW)
    for t, close in CLOSES.items():
        c = of(snap, t)["close_usd"]
        assert (c["value"], c["as_of"], c["stale"]) == (close, "2026-11-16", False) and c["source"].startswith("https://strive.com/")
        assert of(snap, t)["closes"]["rows"][-1] == ["2026-11-16", close]
    rate = of(snap, "SATA")["stated_rate_pct"]
    assert rate["value"] == 13.0 and "kept" not in rate


def test_both_layouts_give_the_same_closes_and_volume():
    for t in CLOSES:
        old = {d: (c, v) for d, c, v in backup.strive_bars(load("strive_agg.json"), t)}
        same = [(old[d], (c, v)) for d, c, v in backup.strive_bars(NEW, t) if d in old]
        assert len(same) == 5
        assert all(a[0] == pytest.approx(b[0], abs=0.0051) and abs(a[1] - b[1]) <= 1 for a, b in same)


def test_a_monday_bar_counts_only_once_the_session_is_over():
    noon = dt.datetime(2026, 11, 16, 17, tzinfo=dt.timezone.utc)
    assert backup.strive_bars(NEW, "SATA", now=noon)[0][:2] == (TODAY, 97.73)


EPOCH = 1794805200  # 16 Nov 2026, midnight in New York


@pytest.mark.parametrize("data", [
    {"prices": {"SATA": [{"date": "2026-11-16", "close": 98.12, "volume": 5}]}},
    {"rows": [{"ticker": "SATA", "trading_day": "2026-11-16T05:00:00Z", "close_price": "98.12", "volume": "5"},
              {"ticker": "SATS", "trading_day": "2026-11-16T05:00:00Z", "close_price": "97.30", "volume": "6"}]},
    {"x": {"y": [{"symbol": "sata", "history": {"daily": [{"t": EPOCH, "c": "$98.12", "v": "5"}]}}]}},
    {"SATA": {"bars": [{"t": EPOCH * 1000, "c": 98.12, "v": 5.2, "o": 1.5}]}},
])
def test_another_name_place_or_format_is_still_read(data):
    assert backup.strive_bars({"data": data}, "SATA") == [(MONDAY, 98.12, 5)]


def test_no_volume_costs_only_the_volume():
    agg = {"data": {"SATA": [{"date": "2026-11-16", "close": 98.12}, {"date": "2026-11-13", "close": 97.73, "volume": 9}]}}
    assert backup.strive_bars(agg, "SATA") == [(MONDAY, 98.12), (TODAY, 97.73)]


@pytest.mark.parametrize("data, why", [
    ({"SATS": [{"date": "2026-11-16", "close": 97.30}]}, "no SATA price bars"),
    ({"prices": [{"date": "2026-11-16", "close": 98.12}]}, "no SATA price bars"),
    ({"SATA": [{"date": "2026-11-16", "previousClose": 97.73}]}, "no SATA price bars"),
    ({"SATA": [{"date": "2026-11-16", "close": 98.12}, {"date": "2026-11-16", "close": 97.0}]}, "two closes"),
    ({"SATA": [{"date": "2026-11-16", "close": "0"}]}, "out of range"),
])
def test_what_cannot_be_told_for_sure_is_refused(data, why):
    with pytest.raises(ValueError, match=why):
        backup.strive_bars({"data": data}, "SATA")


def test_closes_that_disagree_with_the_published_record_are_not_used(tmp_path):
    wrong = copy.deepcopy(NEW)
    for bar in wrong["data"]["preferredHistory"][0]["bars"]:
        bar["closePrice"] = "$100.00"
    c = of(monday(tmp_path, wrong), "SATA")["close_usd"]
    assert (c["value"], c["as_of"]) == (97.73, "2026-11-13") and "already published" in c["kept"]["reason"]


@pytest.mark.parametrize("agg", [{}, {"data": {}}, {"data": None}, {"data": {"SATA": [{"date": "soon", "close": 98}]}}])
def test_satas_rate_never_needs_the_price_bars(agg):
    assert of(sources.gather(TODAY, fetch=strive_says(agg)), "SATA")["stated_rate_pct"]["value"] == 13.0


@pytest.mark.parametrize("route", ["aggregates", "base-data"])
def test_satas_rate_survives_strives_other_routes_being_down(route):
    assert of(sources.gather(TODAY, fetch=fake_fetch(fail=route)), "SATA")["stated_rate_pct"]["value"] == 13.0
