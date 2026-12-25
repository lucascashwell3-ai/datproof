"""Strategy's own average trading value stands in when Nasdaq does not answer, and only then."""
from __future__ import annotations

import copy
import datetime as dt
import json

import pytest

from datproof_feed import backup, compare, pages, publish, server, sources
from tests.test_feed_one_source_down import NASDAQ_DAY, SOURCES, _env, day_run, published, site_in  # noqa: F401
from tests.test_feed_pages import loaded, make_feed
from tests.test_feed_sources import TODAY, fake_fetch, load

STRATEGY = ("STRC", "STRF", "STRK", "STRD")
CLOSED = dt.datetime(2026, 11, 14, 1, 0, tzinfo=dt.timezone.utc)


def by_ticker(feed: dict) -> dict:
    return {i["ticker"]: i for i in feed["instruments"]}


@pytest.mark.parametrize("sym", STRATEGY)
def test_the_average_agrees_with_30_trading_days_of_nasdaq(sym):
    """The second source: Nasdaq's saved rows end a day earlier, so the last day is Strategy's own."""
    kpi = load(f"strategy_{sym.lower()}.json")[0]
    day, value = backup.strategy_average(kpi, now=CLOSED)
    assert day == TODAY
    rows = [(day, kpi["ufPrice"], kpi["sharesVolume"]), *sources.parse_nasdaq_closes(load(f"nasdaq_{sym}_historical.json"))][:30]
    assert value == pytest.approx(sum(c * v for _, c, v in rows) / 30, rel=0.01)


def test_nasdaq_down_uses_strategys_average_and_says_so(tmp_path):
    site = site_in(tmp_path)
    assert day_run(site, NASDAQ_DAY) == (0, 0)
    before = by_ticker(published(site))
    assert "formula" in before["STRC"]["avg_value_30d_usd"], "with Nasdaq up, volume times price as before"
    assert day_run(site, TODAY, fail=SOURCES["nasdaq"]) == (0, 0)
    now = by_ticker(published(site))
    v = now["STRC"]["avg_value_30d_usd"]
    assert (v["value"], v["as_of"], v["stale"]) == (172_700_000, TODAY.isoformat(), False)
    assert v["source"] == "https://api.strategy.com/btc/strcKpiData" and "formula" not in v
    assert now["STRC"]["avg_volume_30d"]["value"] == before["STRC"]["avg_volume_30d"]["value"], "no share count is made up"
    assert "formula" in now["SATA"]["avg_value_30d_usd"], "Strive gives share counts, so nothing changes there"
    kept = json.loads((site / "v1" / "status.json").read_text())["kept"]
    assert "STRC.avg_volume_30d" in kept, "the old share count is still listed as old"
    assert "stale" not in now["STRC"]["flags"], "but nothing shown is worked out from it"
    page = (site / "index.html").read_text()
    assert "Trading value for STRC is Strategy's own daily average, to 13 Nov 2026." in page.replace("&#x27;", "'").replace("&#39;", "'")
    assert "Average trading value: STRC" in page, "no number of days is claimed"
    assert day_run(site, TODAY + dt.timedelta(days=1)) == (0, 0)
    assert "formula" in by_ticker(published(site))["STRC"]["avg_value_30d_usd"], "Nasdaq is back, so is its figure"


def test_a_figure_that_cannot_be_trusted_is_not_used():
    kpi = load("strategy_strc.json")[0]
    for bad in ({"averageVolume": "0"}, {"averageVolume": None}, {"averageVolume": "nan"},
                {"dailyVolume": "192600.0"}, {"dailyVolume": "0.2"}):  # planted: another unit
        with pytest.raises((ValueError, TypeError)):
            backup.strategy_average({**kpi, **bad}, now=CLOSED)
    with pytest.raises(ValueError, match="still open"):
        backup.strategy_average(kpi, now=dt.datetime(2026, 11, 13, 21, 5, tzinfo=dt.timezone.utc))


def test_a_bad_answer_keeps_the_last_average_then_the_old_way():
    def fetch(url, headers=None, text=False):
        out = fake_fetch(fail=SOURCES["nasdaq"])(url, headers, text)
        if "KpiData" in url:
            out = copy.deepcopy(out)
            out[0]["averageVolume"] = "n/a"
        return out
    good = sources.gather(TODAY, fetch=fake_fetch(fail=SOURCES["nasdaq"]))
    late = by_ticker(sources.gather(TODAY + dt.timedelta(days=6), fetch=fetch, prev=good))["STRC"]["avg_value_30d_usd"]
    assert (late["value"], late["as_of"], late["stale"]) == (172_700_000, TODAY.isoformat(), True)
    first = by_ticker(sources.gather(TODAY, fetch=fetch, prev=sources.gather(NASDAQ_DAY, fetch=fake_fetch())))["STRC"]
    assert "avg_value_30d_usd" not in first
    assert "formula" in publish.tidy(first, TODAY.isoformat(), {})["avg_value_30d_usd"]


def ours(value=100_000_000, stale=False) -> dict:
    return {"kind": "preferred", "trading_days": 250, "close_usd": {"value": 100.0},
            "avg_volume_30d": {"value": 10, "stale": True},
            "avg_value_30d_usd": {"value": value, "source": "https://api.strategy.com/btc/strcKpiData", "stale": stale}}


def test_the_thin_trading_flag_follows_the_average_in_use():
    def flags(ins, amount):
        return compare.instrument_flags(ins, amount, 30, TODAY)
    assert "thin_trading" not in flags(ours(), 1_000_000) and "thin_trading" in flags(ours(), 1_000_001)
    assert "stale" not in flags(ours(), 1) and "stale" in flags(ours(stale=True), 1)
    computed = {**ours(), "avg_value_30d_usd": {"value": 100_000_000, "formula": "avg_volume_30d * close_usd"}}
    assert "thin_trading" in flags(computed, 1_000_000), "without a source of its own it is volume times price"


def test_check_names_strategys_feed_and_no_number_of_days():
    feed = loaded(make_feed())
    strc = by_ticker(feed)["STRC"]
    strc["avg_value_30d_usd"]["source"] = "https://api.strategy.com/btc/strcKpiData"
    out = server.check_answer({"ticker": "STRC", "amount_usd": 10_000, "limits": {}}, feed, dt.date(2026, 11, 20))
    row = next(c for c in out["checks"] if c["id"] == "share_of_daily_trading")
    assert "30 days" not in row["question"] and row["fact"]["source"] == strc["avg_value_30d_usd"]["source"]
    assert "past 30 days" not in pages.liquid(feed)
