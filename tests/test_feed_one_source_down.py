"""One source down for a day must not freeze the feed. Replays the daily build on saved copies of each source.

What went wrong once: the Treasury page answered 404 for a day, so the page was published with its past-holds
section blank. The daily job ran the tests ahead of the build, and two of them read that published page. They
failed every day after, so the build that would have filled the gap never ran again.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import pathlib

import pytest

from datproof_feed import build, pages, publish, sources
from tests.test_feed_pages import NEXT_HTML, make_rates
from tests.test_feed_sources import TODAY, fake_fetch

ROOT = pathlib.Path(__file__).resolve().parents[1]
NEXT_DAY = TODAY + dt.timedelta(days=1)
KEPT = {"value": 4.05, "unit": "pct", "as_of": "2026-11-12", "source": "https://home.treasury.gov/kept", "stale": True,
        "fetched_at": "2026-11-12T13:00:00Z", "reason": "fetch failed, last good value kept: 404"}
# One part of each source's address: a fetch of any address containing it fails.
SOURCES = {"nasdaq": "api.nasdaq.com", "strategy": "api.strategy.com", "strive": "strive.com", "sec": "sec.gov",
           "treasury": "treasury.gov", "llama": "yields.llama.fi", "bls": "api.bls.gov"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("SEC_USER_AGENT", "test-suite test@example.com")
    monkeypatch.setenv("DATPROOF_STAMP", "off")
    rates = make_rates()
    next(r for r in rates["rates"] if r["id"] == "tbill_4w")["yield_pct"] = copy.deepcopy(KEPT)
    f = tmp_path / "comparison_rates.json"
    f.write_text(json.dumps(rates))
    monkeypatch.setattr(publish, "RATES_FILE", f)


def site_in(tmp_path) -> pathlib.Path:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(NEXT_HTML)
    return site


def day_run(site: pathlib.Path, day: dt.date, fail: str | None = None) -> tuple[int, int]:
    """The daily job's two steps, in its order: the feed, then the pages."""
    feed = build.main(["--out", str(site / "v1"), "--date", day.isoformat()], fetch=fake_fetch(fail=fail))
    return feed, pages.main(["--site", str(site)])


def published(site: pathlib.Path) -> dict:
    return json.loads((site / "v1" / "instruments.json").read_text())


def tbill_of(feed: dict) -> dict:
    return next(b for b in feed["benchmarks"] if b["id"] == "tbill_4w")["yield_pct"]


def test_every_source_is_replayed():
    assert set(SOURCES) == set(sources.gather(TODAY, fetch=fake_fetch())["sources"])


def test_treasury_down_keeps_the_last_rate_and_no_section_goes_blank(tmp_path):
    site = site_in(tmp_path)
    assert day_run(site, TODAY, fail=SOURCES["treasury"]) == (0, 0)
    feed = published(site)
    assert tbill_of(feed) == KEPT, "the last good rate, with its own date and marked stale"
    strc = next(i for i in feed["instruments"] if i["ticker"] == "STRC")
    assert strc["hold_odds"]["90"]["beat_tbill_pct"] is not None and strc["hold_odds"]["90"]["tbill_pct"] == 4.05
    assert strc["sharpe"]["total_return_pct"] is not None
    page = (site / "index.html").read_text()
    assert not {"odds", "oddsnote"} & set(pages.blank_parts(page))
    assert "T-bill rate as of 12 Nov 2026." in page and "T-bill rate as of 12 Nov 2026." in (site / "index.md").read_text()
    assert "dividends plus price change" in (site / "llms.txt").read_text()
    raw = json.loads((site / "v1" / "days" / f"{TODAY}.json").read_text())
    assert tbill_of(raw)["value"] is None and "source down" in tbill_of(raw)["reason"], "the day file stays as read"
    assert json.loads((site / "v1" / "status.json").read_text())["sources"]["treasury"] == "failed"


def test_a_fresh_treasury_rate_is_never_replaced_by_the_kept_one(tmp_path):
    site = site_in(tmp_path)
    assert day_run(site, TODAY) == (0, 0)
    assert tbill_of(published(site))["value"] == 4.02
    assert "T-bill rate as of" not in (site / "index.html").read_text()


def test_no_kept_rate_either_still_publishes_with_the_reason(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(publish, "RATES_FILE", tmp_path / "nothing.json")
    site = site_in(tmp_path)
    assert day_run(site, TODAY, fail=SOURCES["treasury"]) == (0, 0)
    assert tbill_of(published(site))["value"] is None and tbill_of(published(site))["reason"]
    warned = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("::warning::sections"))
    assert "odds" in warned and "oddsnote" in warned


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_any_one_source_down_still_publishes_the_day_and_the_next_day_recovers(tmp_path, name):
    site = site_in(tmp_path)
    feed_code, pages_code = day_run(site, TODAY, fail=SOURCES[name])
    assert feed_code == 0 and published(site)["date"] == TODAY.isoformat()
    assert json.loads((site / "v1" / "status.json").read_text())["sources"][name] == "failed"
    # Every price comes from Nasdaq: without it there is no yield to print, so the home page waits a day.
    assert pages_code == (1 if name == "nasdaq" else 0)
    assert day_run(site, NEXT_DAY) == (0, 0)
    assert published(site)["date"] == NEXT_DAY.isoformat()
    assert "data for 14 Nov 2026" in (site / "index.html").read_text()


def test_prices_stuck_for_weeks_still_publish_and_say_how_old_they_are(tmp_path):
    site, late = site_in(tmp_path), TODAY + dt.timedelta(days=41)  # the source answers, with its last row 41 days old
    assert day_run(site, late) == (0, 0)
    strc = next(i for i in published(site)["instruments"] if i["ticker"] == "STRC")
    assert published(site)["date"] == late.isoformat() and strc["close_usd"]["stale"] is True
    past = json.loads((site / "v1" / "scenarios.json").read_text())["lookback"][0]["instruments"][0]
    assert past["skipped"] and "older than" in past["reason"]


# ---------- the daily job: no test stands between the sources and the published files ----------

def publish_gates(doc: dict) -> list[str]:
    """What in the workflow could let a failed test hold back the figures; empty when nothing can."""
    jobs, bad = doc["jobs"], []
    testers = {n for n, j in jobs.items() if any("-m pytest" in str(s.get("run", "")) for s in j["steps"])}
    if not testers:
        bad.append("no job runs the tests")
    if "build" in testers:
        bad.append("tests run inside the build job")
    for name in ("build", "deploy"):
        needs = jobs[name].get("needs") or []
        needs = [needs] if isinstance(needs, str) else needs
        bad += [f"{name} waits for {n}" for n in needs if n in testers]
    return bad


def grid() -> dict:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((ROOT / ".github" / "workflows" / "grid.yml").read_text())


def test_no_test_can_hold_back_the_figures():
    assert publish_gates(grid()) == []


def test_planted_test_gates_are_caught():
    doc = grid()
    feed = next(s for s in doc["jobs"]["build"]["steps"] if s.get("id") == "feed")
    feed["run"] = feed["run"].replace("python -m datproof_feed.build", "python -m pytest tests -q && python -m datproof_feed.build")
    assert "tests run inside the build job" in publish_gates(doc)
    doc = grid()
    doc["jobs"]["deploy"]["needs"] = ["build", "feed-tests"]
    assert publish_gates(doc) == ["deploy waits for feed-tests"]
