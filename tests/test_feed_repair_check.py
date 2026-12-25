"""The repair check lets through a repaired source and stops everything else."""
from __future__ import annotations

import copy
import json
import pathlib
import shutil

import pytest

from datproof_feed import repair_check as rc

SITE = pathlib.Path(__file__).resolve().parents[1] / "site"
GOOD = "12\t3\tdatproof_feed/sources.py\n20\t0\ttests/test_feed_new_page.py\n"
BEHIND = {"level": "repair", "broken": [], "repair": [{"item": "STRC price", "what": "", "since": "2026-12-28"}], "notes": []}
FINE = {"level": "ok", "broken": [], "repair": [], "notes": []}


@pytest.fixture
def two(tmp_path):
    """The published site with one price behind, and a rehearsal that mends it."""
    for name, health in (("live", BEHIND), ("new", FINE)):
        shutil.copytree(SITE / "v1", tmp_path / name / "v1", ignore=shutil.ignore_patterns("days"))
        edit(tmp_path / name, "status.json", lambda s, h=health: s.update(health=h))
    return tmp_path / "live", tmp_path / "new"


def edit(root, name, change):
    p = root / "v1" / name
    doc = json.loads(p.read_text())
    change(doc)
    p.write_text(json.dumps(doc))


def strc(doc):
    return next(i for i in doc["instruments"] if i["ticker"] == "STRC")


def test_a_repaired_source_passes(two):
    live, new = two
    edit(new, "instruments.json", lambda d: strc(d)["close_usd"].update(value=97.9, as_of="2099-01-02"))
    assert rc.compare(live, new) == []
    assert rc.files(GOOD, "+URL = 'https://example.com/new'") == []
    assert rc.main(["--live", str(live), "--rehearsal", str(new)]) == 0


@pytest.mark.parametrize("change, says", [
    (lambda d: strc(d)["close_usd"].update(value=70.0), "for the same day"),
    (lambda d: strc(d)["close_usd"].update(value=None), "is gone"),
    (lambda d: strc(d)["close_usd"].update(as_of="2020-01-02"), "goes back"),
    (lambda d: strc(d)["close_usd"].update(value=9.8, as_of="2099-01-02"), "over the one-day limit"),
    (lambda d: strc(d)["stated_rate_pct"].update(value=11.0), "for the same day"),
    (lambda d: d["comparison_rates"]["rates"].pop(0), "is gone"),
    (lambda d: d["instruments"].remove(strc(d)), "is gone"),
])
def test_a_changed_figure_is_stopped(two, change, says):
    live, new = two
    edit(new, "instruments.json", change)
    assert any(says in w for w in rc.compare(live, new))
    assert rc.main(["--live", str(live), "--rehearsal", str(new)]) == 1


def test_rewritten_history_is_stopped(two):
    live, new = two
    edit(new, "instrument/SATA.json", lambda d: d["closes"]["rows"][-5].__setitem__(1, 50.0))
    edit(new, "instrument/SATS.json", lambda d: d["dividends"].pop())
    why = "\n".join(rc.compare(live, new))
    assert "SATA: 1 past closes changed" in why and "SATS: 1 payments changed" in why


def test_the_oldest_day_dropping_off_is_not_a_rewrite(two):
    live, new = two
    edit(new, "instrument/SATA.json", lambda d: d["closes"]["rows"].pop(0))
    assert rc.compare(live, new) == []


@pytest.mark.parametrize("live, new, says", [
    (FINE, BEHIND, "now behind, and was not: STRC price"),
    (BEHIND, {**FINE, "broken": ["feed step failed"]}, "the rehearsal is broken"),
    (BEHIND, copy.deepcopy(BEHIND), "nothing that was wrong is now right"),
    (BEHIND, {}, "the rehearsal has no result"),
])
def test_a_repair_that_does_not_help_is_stopped(live, new, says):
    assert any(says in w for w in rc.result(live, new))


@pytest.mark.parametrize("numstat, diff, says", [
    (GOOD + "1\t1\tdatproof_feed/compare.py\n", "", "not one of the source readers"),
    (GOOD + "1\t0\t.github/workflows/grid.yml\n", "", "not one of the source readers"),
    (GOOD + "1\t1\tdata/record_fills.json\n", "", "not one of the source readers"),
    (GOOD + "1\t0\tdatproof_feed/repair_check.py\n", "", "not one of the source readers"),
    ("3\t1\tdatproof_feed/sources.py\n", "", "no test was added"),
    (GOOD + "0\t4\ttests/test_feed_guards.py\n", "", "an existing test"),
    (GOOD, '+JUMP_LIMITS = {"close_usd": ("pct", 90.0)}', "a limit was changed"),
])
def test_only_source_readers_may_change(numstat, diff, says):
    assert any(says in w for w in rc.files(numstat, diff))
