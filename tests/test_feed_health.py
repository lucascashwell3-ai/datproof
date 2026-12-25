"""The daily job repairs itself: later runs mend earlier ones, holidays are not gaps, and only a real problem goes red."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re

import pytest

from datproof_feed import backup, build, health, market_days, pages, publish, sources
from tests.test_feed_one_source_down import _env, ins_of, published, site_in  # noqa: F401
from tests.test_feed_sources import TODAY, fake_fetch

ROOT = pathlib.Path(__file__).resolve().parents[1]
UTC = dt.timezone.utc
EVENING = dt.datetime(2026, 11, 13, 22, 10, tzinfo=UTC)
OK = ["--step", "feed=0", "--step", "pages=0"]


def run(site, day=TODAY, fail=None, now=EVENING, fetch=None):
    """One daily run: the feed, the pages, the result."""
    f = build.main(["--out", str(site / "v1"), "--date", day.isoformat()], fetch=fetch or fake_fetch(fail=fail))
    p = pages.main(["--site", str(site)])
    health.main(["--site", str(site), "--step", f"feed={f}", "--step", f"pages={p}"], now=now)
    return json.loads((site / "v1" / "status.json").read_text())["health"]


def nothing(url, headers=None, text=False):
    raise ConnectionError("source down")


# ---------- the exchange calendar ----------

def test_the_calendar_matches_a_year_of_real_sessions():
    rows = json.loads((ROOT / "site/v1/instrument/SATA.json").read_text())["closes"]["rows"]
    days = [dt.date.fromisoformat(d) for d, _ in rows]
    assert len(days) > 200
    assert all(market_days.is_session(d) for d in days)
    assert all(market_days.before(b) == a for a, b in zip(days, days[1:]))


def test_the_first_session_after_christmas_leaves_no_hole():
    assert backup.follows(dt.date(2026, 12, 24), dt.date(2026, 12, 28))
    assert not backup.follows(dt.date(2026, 12, 23), dt.date(2026, 12, 28))
    assert market_days.last_finished(dt.datetime(2026, 12, 28, 12, 50, tzinfo=UTC)) == dt.date(2026, 12, 24)
    assert market_days.last_finished(dt.datetime(2026, 12, 28, 22, 10, tzinfo=UTC)) == dt.date(2026, 12, 28)


# ---------- the record ----------

def test_a_missed_day_is_recovered_from_the_next_days_change():
    kpi = [{"timeStampUtc": "2026-12-28T21:00:00", "ufPrice": 98.0, "priceVarVal": "0.76", "negative": True}]
    now = dt.datetime(2026, 12, 28, 22, 10, tzinfo=UTC)
    got = backup.strategy_closes(kpi, now)
    assert got == [(dt.date(2026, 12, 28), 98.0), (dt.date(2026, 12, 24), 98.76)]
    rows, pending = backup.join(got, [(dt.date(2026, 12, 23), 98.46)])
    assert len(rows) == 3 and pending == []


def test_closes_beyond_a_hole_wait_and_join_once_it_is_filled():
    d = [dt.date(2026, 12, n) for n in (21, 22, 23, 24)]
    rows, pending = backup.join([(d[3], 4.0)], [(d[0], 1.0), (d[1], 2.0)])
    assert rows[0][0] == d[1] and pending == [(d[3], 4.0)]
    old = {"closes": {"rows": [[str(a), b] for a, b in rows], "pending": [[str(a), b] for a, b in pending]}}
    rows, pending = backup.join(backup.kept_rows(old), [(d[2], 3.0)])
    assert rows[0][0] == d[3] and len(rows) == 4 and pending == []


def test_the_filled_in_days_complete_the_published_record():
    """The closes Nasdaq did not give this job in December 2026: every session from the 2nd to the 24th."""
    for sym in ("STRC", "STRF", "STRK", "STRD"):
        days = [dt.date.fromisoformat(f["date"]) for f in backup.fills("closes", sym)]
        rows, pending = backup.join([(d, 1.0) for d in days], [(dt.date(2026, 12, 1), 1.0)])
        assert pending == [] and rows[0][0] == dt.date(2026, 12, 24)
    assert all(f["source"].startswith("https://") for f in backup.fills("closes", "STRC"))


def test_filled_in_dividends_add_up_to_the_filing():
    sats, sata = backup.fills("dividends", "SATS")["rows"], backup.fills("dividends", "SATA")["rows"]
    assert len(sats) == 60 and round(sum(r["usd"] for r in sats), 4) == 3.7522
    assert len(sata) == 19 and round(sum(r["usd"] for r in sata), 4) == 1.1267
    assert all(market_days.before(dt.date.fromisoformat(r["pay"])) == dt.date.fromisoformat(r["ex"]) for r in sats + sata)


# ---------- breaking it on purpose ----------

def test_a_total_outage_in_the_morning_is_mended_by_the_evening_run(tmp_path):
    site = site_in(tmp_path)
    assert run(site, dt.date(2026, 11, 12), now=dt.datetime(2026, 11, 12, 22, 10, tzinfo=UTC))["level"] in ("ok", "note", "repair")
    morning = run(site, fetch=nothing, now=EVENING.replace(hour=12))
    assert morning["level"] == "repair" and morning["red"] is False, "the next run has not had its chance"
    first = (site / "v1" / "days" / f"{TODAY}.json").read_bytes()
    run(site)
    feed = published(site)
    assert ins_of(feed, "SATS")["close_usd"]["stale"] is False and ins_of(feed, "SATS")["stated_rate_pct"].get("kept") is None
    assert (site / "v1" / "days" / f"{TODAY}.json").read_bytes() == first
    status = json.loads((site / "v1" / "status.json").read_text())
    assert re.fullmatch(r"days/2026-11-13-\d{4}\.json", status["snapshot"])
    assert publish.previous_day(site / "v1" / "days", "2026-11-14") == json.loads((site / "v1" / status["snapshot"]).read_text())


@pytest.mark.parametrize("host", ["api.nasdaq.com", "api.strategy.com", "strive.com", "sec.gov", "treasury.gov", "llama.fi", "bls.gov"])
def test_a_source_lost_in_the_evening_costs_nothing_the_morning_had(tmp_path, host):
    site = site_in(tmp_path)
    run(site, now=EVENING.replace(hour=12))
    was = published(site)
    assert run(site, fail=host)["level"] != "broken"
    for t in health.MAIN:
        for f in ("close_usd", "stated_rate_pct", "yield_pct"):
            assert ins_of(published(site), t)[f]["value"] is not None
            if f != "close_usd":
                assert abs(ins_of(published(site), t)[f]["value"] - ins_of(was, t)[f]["value"]) < 0.1


def test_one_instruments_surprise_does_not_cost_the_others_their_day(tmp_path, monkeypatch):
    site = site_in(tmp_path)
    run(site, dt.date(2026, 11, 12))
    real = sources._stated_rate

    def odd(sym, *a):
        if sym == "SATA":
            raise KeyError("a field that was renamed")
        return real(sym, *a)
    monkeypatch.setattr(sources, "_stated_rate", odd)
    h = run(site)
    assert h["level"] == "repair" and any("SATA: could not be worked out" in n for n in h["notes"])
    feed = published(site)
    assert feed["date"] == str(TODAY) and ins_of(feed, "SATA")["close_usd"]["kept"] and not ins_of(feed, "STRC")["close_usd"].get("kept")


def test_two_sources_that_differ_are_settled_and_written_down():
    def fetch(url, headers=None, text=False):
        out = fake_fetch()(url, headers, text)
        if "/SATA/historical" in url:
            out["data"]["tradesTable"]["rows"][0]["close"] = "$197.00"
        return out
    day = dt.date(2026, 11, 12)
    good = sources.gather(day, fetch=fake_fetch())
    snap = sources.gather(day, fetch=fetch, prev=good)
    was, now = ins_of(good, "SATA")["close_usd"], ins_of(snap, "SATA")["close_usd"]
    assert now["value"] == was["value"] and "confirmed_by" in was and "confirmed_by" not in now
    assert any(n.startswith("SATA close on 2026-11-12: Nasdaq 197.0") for n in snap["notes"])


# ---------- three sizes of problem ----------

def test_a_missing_bank_average_or_broker_link_is_a_note_and_never_red(tmp_path):
    site = site_in(tmp_path)
    run(site)
    health.main(["--site", str(site), *OK, "--step", "bank rates=1", "--step", "broker links=1", "--step", "picture=1"], now=EVENING)
    h = json.loads((site / "v1" / "status.json").read_text())["health"]
    assert h["red"] is False and h["broken"] == []
    assert any("bank rates" in n for n in h["notes"]) and any("broker links" in n for n in h["notes"])


def test_a_hosted_plugin_that_is_behind_is_a_note_and_never_red(tmp_path):
    site = site_in(tmp_path)
    run(site)
    health.main(["--site", str(site), *OK, "--step", "hosted plug-in=1"], now=EVENING)
    h = json.loads((site / "v1" / "status.json").read_text())["health"]
    assert not h["red"] and h["level"] == "note" and any("hosted plug-in is not the version" in n for n in h["notes"])
    health.main(["--site", str(site), *OK, "--step", "hosted plug-in=0"], now=EVENING)
    h = json.loads((site / "v1" / "status.json").read_text())["health"]
    assert not any("plug-in" in n for n in h["notes"])


def test_a_site_that_could_not_be_updated_is_broken_and_red(tmp_path):
    site = site_in(tmp_path)
    run(site)
    for bad in (["--step", "feed=1", "--step", "pages=0"], ["--step", "feed=0", "--step", "pages="]):
        health.main(["--site", str(site), *bad], now=EVENING)
        h = json.loads((site / "v1" / "status.json").read_text())["health"]
        assert h["level"] == "broken" and h["red"] is True


def test_a_main_figure_goes_red_only_after_two_days_of_failed_repairs(tmp_path):
    site = site_in(tmp_path)
    run(site)
    seen = []
    for k in range(1, 5):
        day = TODAY + dt.timedelta(days=k)
        seen.append(run(site, day, fetch=nothing, now=EVENING + dt.timedelta(days=k)))
    assert [h["level"] for h in seen] == ["repair"] * 4
    assert [h["red"] for h in seen] == [False, False, True, True]
    assert {r["item"]: r["since"] for r in seen[-1]["repair"]}["SATA rate"] == "2026-11-14"


def test_a_list_of_declared_payments_about_to_run_out_is_seen_coming(tmp_path):
    site = site_in(tmp_path)
    run(site)
    feed = published(site)
    one = {t: json.loads((site / "v1" / "instrument" / f"{t}.json").read_text()) for t in health.MAIN}
    assert not any("declared" in k for k in health.repairs(feed, one, EVENING))
    assert any("declared" in k for k in health.repairs(feed, one, EVENING + dt.timedelta(days=30)))


# ---------- the workflow ----------

def grid() -> dict:
    return pytest.importorskip("yaml").safe_load((ROOT / ".github" / "workflows" / "grid.yml").read_text())


def test_the_job_runs_three_times_a_day_and_only_its_result_turns_it_red():
    doc = grid()
    crons = [c["cron"] for c in doc[True]["schedule"]]
    assert len(crons) == 3
    hour = {int(c.split()[1]) * 60 + int(c.split()[0]) for c in crons}
    assert max(hour) >= market_days.SESSION_OVER.hour * 60 + market_days.SESSION_OVER.minute, "one run after the close"
    check = doc["jobs"]["feed-check"]["steps"][0]["run"]
    assert "needs.build.outputs.red" in check and "rates" not in check and "og" not in check.split()
    tests = next(s for s in doc["jobs"]["feed-tests"]["steps"] if "pytest" in str(s.get("run")))
    assert "|| echo" in tests["run"]


def test_every_package_the_job_installs_is_pinned_with_a_checksum():
    text = (ROOT / ".github" / "workflows" / "grid.yml").read_text()
    installs = re.findall(r"pip install (.*)", text)
    assert installs and all("--require-hashes" in i for i in installs)


def test_a_site_that_turns_away_a_browsers_name_is_asked_again_by_our_own(monkeypatch):
    """The FDIC answers a data centre calling itself a browser with 403, and the plain name with the page."""
    import httpx
    asked = []

    def get(url, headers=None, **kw):
        asked.append(headers["User-Agent"])
        return httpx.Response(200 if "datproof" in headers["User-Agent"] else 403, text="page", request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert sources._get("https://www.fdic.gov/x", text=True) == "page" and len(asked) == 2
