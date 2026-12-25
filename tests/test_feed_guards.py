"""One-day limits on each instrument's close, stated rate and yield. Each check has a planted failure."""
from __future__ import annotations

import copy
import datetime as dt
import json

import pytest

from datproof_feed import build, health, sources
from tests.test_feed_sources import fake_fetch

PREV = "2026-11-12"


def node(v, as_of=PREV, **kw):
    return {"value": v, "unit": "usd", "as_of": as_of, "source": "https://example.com/x",
            "fetched_at": "2026-11-12T21:00:00Z", "stale": False, "reason": None, **kw}


def snap(date, close=100.0, rate=12.0, yld=12.0, ticker="STRC", **close_kw):
    return {"date": date, "instruments": [{"ticker": ticker, "par_usd": 100, "close_usd": node(close, date, **close_kw),
                                           "stated_rate_pct": node(rate, date),
                                           "yield_pct": {"value": yld, "formula": "f", "inputs": ["a"], "stale": False,
                                                         "reason": None}}]}


def test_ordinary_moves_pass_untouched():
    today = snap("2026-11-13", close=110.0, rate=12.5, yld=13.5)  # 10%, 0.5 point, 1.5 points
    before = copy.deepcopy(today)
    assert sources.hold_jumps(today, snap(PREV)) == []
    assert today == before


def test_largest_real_moves_of_the_past_year_pass():
    today = snap("2026-11-13", close=83.67)
    assert sources.hold_jumps(today, snap(PREV, close=74.57)) == []  # STRC, 29 Jun 2026


@pytest.mark.parametrize("field,new", [("close_usd", 160.0), ("close_usd", 40.0), ("stated_rate_pct", 18.0),
                                       ("yield_pct", 19.0)])
def test_planted_jump_keeps_the_last_good_figure(field, new):
    today = snap("2026-11-13")
    today["instruments"][0][field]["value"] = new
    held = sources.hold_jumps(today, snap(PREV))
    assert held[0].startswith(f"STRC.{field} held")
    kept = today["instruments"][0][field]
    assert kept["value"] in (100.0, 12.0)
    assert kept["stale"] is True and kept["held"]["rejected"] == new and kept["held"]["since"] == "2026-11-13"
    if field != "yield_pct":
        assert kept["as_of"] == PREV, "the kept figure carries its own date"
    assert f"STRC.{field}" in sources.held_now(today)


def test_planted_rate_jump_cannot_reach_the_page_through_the_yield():
    # rate 12 -> 15.9 is held; the fresh yield moved only 3.9 points, under its own limit
    today = snap("2026-11-13", rate=15.9, yld=15.9)
    held = sources.hold_jumps(today, snap(PREV))
    i = today["instruments"][0]
    assert i["stated_rate_pct"]["value"] == 12.0
    assert i["yield_pct"]["value"] == 12.0 and i["yield_pct"]["held"]["rejected"] == 15.9
    assert sources.held_now(today) == ["STRC.stated_rate_pct", "STRC.yield_pct"] and len(held) == 2


def test_planted_close_jump_rebuilds_the_yield_from_the_kept_close():
    today = snap("2026-11-13", close=130.0, yld=12.0 * 100 / 130)  # close +30%, yield -2.8 points
    sources.hold_jumps(today, snap(PREV))
    assert today["instruments"][0]["yield_pct"]["value"] == 12.0


def test_no_day_before_or_no_figure_means_nothing_to_compare():
    assert sources.hold_jumps(snap("2026-11-13", close=500.0), None) == []
    prev = snap(PREV)
    prev["instruments"][0]["close_usd"]["value"] = None
    assert sources.hold_jumps(snap("2026-11-13", close=500.0), prev) == []
    assert sources.hold_jumps(snap("2026-11-13", close=500.0), snap(PREV, ticker="SATA")) == []


def test_real_jump_is_accepted_when_the_source_repeats_it_the_next_day():
    day1 = snap("2026-11-13", close=160.0)
    sources.hold_jumps(day1, snap(PREV))
    day2 = snap("2026-11-14", close=161.0)
    assert sources.hold_jumps(day2, day1) == []
    assert day2["instruments"][0]["close_usd"]["value"] == 161.0
    assert day2["instruments"][0]["close_usd"]["accepted_after_hold"]["held_since"] == "2026-11-13"


def test_the_same_jump_read_again_the_same_day_stays_held():
    first = snap("2026-11-13", close=160.0)
    sources.hold_jumps(first, snap(PREV))
    second = snap("2026-11-13", close=160.0)
    assert sources.hold_jumps(second, first)
    assert second["instruments"][0]["close_usd"]["value"] == 100.0


def test_a_different_wild_figure_stays_held_with_its_first_date():
    day1 = snap("2026-11-13", close=160.0)
    sources.hold_jumps(day1, snap(PREV))
    day2 = snap("2026-11-14", close=400.0)
    assert sources.hold_jumps(day2, day1)
    kept = day2["instruments"][0]["close_usd"]
    assert kept["value"] == 100.0 and kept["as_of"] == PREV and kept["held"]["since"] == "2026-11-13"
    again = snap("2026-11-14", close=400.0)
    assert sources.hold_jumps(again, day2), "400 was first seen today, whatever was held the day before"


def test_back_to_normal_after_a_glitch_passes():
    day1 = snap("2026-11-13", close=160.0)
    sources.hold_jumps(day1, snap(PREV))
    day2 = snap("2026-11-14", close=101.0)
    assert sources.hold_jumps(day2, day1) == []
    assert "held" not in day2["instruments"][0]["close_usd"]


# ---------- the daily build: files written with the kept figure ----------

@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "test-suite test@example.com")
    monkeypatch.setenv("DATPROOF_STAMP", "off")


def clock(monkeypatch, at):
    monkeypatch.setattr(sources, "_now", lambda: at)


def one_source(price=None, rate=None, change=None):
    """Nasdaq down; Strategy's STRC feed answers with a planted price or rate."""
    ok = fake_fetch(fail="api.nasdaq.com")

    def fetch(url, headers=None, text=False):
        out = ok(url, headers, text)
        if "strcKpiData" in url:
            row = {**out[0]}
            if price is not None:
                row["ufPrice"] = price
            if change is not None:
                row["priceVarVal"], row["negative"] = change, True
            if rate is not None:
                row["currentDividend"] = rate
            out = [row]
        return out
    return fetch


def strc(tmp_path):
    return json.loads((tmp_path / "instrument" / "STRC.json").read_text())


def build_on(tmp_path, monkeypatch, at, fetch=None):
    clock(monkeypatch, at)
    assert build.main(["--out", str(tmp_path), "--date", at[:10]], fetch=fetch or fake_fetch()) == 0
    return json.loads((tmp_path / "status.json").read_text()), strc(tmp_path)


SAME = ("close_usd", "stated_rate_pct", "yield_pct", "worst_drop_pct")


@pytest.mark.parametrize("planted,field,wrong", [({"price": 40.0}, "close_usd", 40.0), ({"rate": 30.0}, "stated_rate_pct", 30.0)])
def test_a_wrong_figure_fed_twice_in_one_run_never_publishes(tmp_path, monkeypatch, planted, field, wrong):
    _, before = build_on(tmp_path, monkeypatch, "2026-11-13T21:40:00Z", one_source())
    for at in ("2026-11-13T22:10:00Z", "2026-11-13T22:14:00Z"):
        status, now = build_on(tmp_path, monkeypatch, at, one_source(**planted))
        assert f"STRC.{field}" in status["held"] and status["accepted"] == []
        assert now[field]["held"]["rejected"] == wrong
        assert {f: now[f]["value"] for f in SAME} == {f: before[f]["value"] for f in SAME}
        assert now[field]["as_of"] == before[field]["as_of"], "the kept figure shows its own date"
        assert now["closes"]["rows"] == before["closes"]["rows"] and now["trading_days"] == before["trading_days"]
        assert now["hold_odds"] == before["hold_odds"] and now["by_buy_price"] == before["by_buy_price"]


def test_a_wrong_price_on_a_new_day_leaves_no_row_in_the_daily_record(tmp_path, monkeypatch):
    # the feed also gives the close before, worked back from the wrong price: that must not replace the real one
    _, before = build_on(tmp_path, monkeypatch, "2026-11-12T22:10:00Z")
    _, now = build_on(tmp_path, monkeypatch, "2026-11-13T22:10:00Z", one_source(price=40.0))
    assert now["closes"]["rows"][-1] == before["closes"]["rows"][-1] == ["2026-11-12", 99.96]
    assert now["worst_drop_pct"]["value"] == before["worst_drop_pct"]["value"]


def test_a_hold_that_starts_before_midnight_is_not_settled_minutes_later(tmp_path, monkeypatch):
    build_on(tmp_path, monkeypatch, "2026-11-13T21:40:00Z", one_source())
    build_on(tmp_path, monkeypatch, "2026-11-13T23:58:00Z", one_source(price=40.0))
    status, now = build_on(tmp_path, monkeypatch, "2026-11-14T00:02:00Z", one_source(price=40.0))
    assert "STRC.close_usd" in status["held"] and now["close_usd"]["value"] == 99.91


def test_a_real_fall_is_accepted_the_next_day_and_listed_for_a_check(tmp_path, monkeypatch):
    build_on(tmp_path, monkeypatch, "2026-11-13T21:40:00Z", one_source())
    fell = one_source(price=40.0, change=59.96)
    build_on(tmp_path, monkeypatch, "2026-11-13T22:10:00Z", fell)
    status, now = build_on(tmp_path, monkeypatch, "2026-11-14T12:50:00Z", fell)
    assert status["held"] == [] and now["close_usd"]["value"] == 40.0 and now["closes"]["rows"][-1] == ["2026-11-13", 40.0]
    assert now["yield_pct"]["value"] == 30.0 and now["worst_drop_pct"]["value"] > 59
    want = [{"item": "STRC.close_usd", "from": 99.91, "to": 40.0, "held_since": "2026-11-13", "accepted_on": "2026-11-14"}]
    assert status["accepted"] == want


def test_an_accepted_figure_stays_listed_for_a_week():
    a = {"item": "STRC.close_usd", "from": 99.91, "to": 40.0, "held_since": "2026-11-13", "accepted_on": "2026-11-14"}
    at = lambda d: dt.datetime(2026, 11, d, 22, 10, tzinfo=dt.timezone.utc)  # noqa: E731
    first = health.assess({"accepted": [a]}, {}, {}, {}, at(14))
    assert first["accepted"] == [a] and any("compare it with a second source" in n for n in first["notes"])
    later = health.assess({"accepted": []}, {}, {}, {}, at(20), before=first)
    assert later["accepted"] == [a], "a later run the same week still lists it"
    assert health.assess({"accepted": []}, {}, {}, {}, at(21), before=later)["accepted"] == []


def test_a_jump_two_sources_agree_on_is_taken_at_once():
    today = snap("2026-11-13", close=160.0, yld=7.5, confirmed_by="https://issuer.example")
    assert sources.hold_jumps(today, snap(PREV)) == []
    i = today["instruments"][0]
    assert i["close_usd"]["value"] == 160.0 and i["yield_pct"]["value"] == 7.5
