"""The answer page: its figures are recomputed here from the daily closes and dividends, it is linked and listed, it
reads with no script, and a gap in it never holds back the home page."""
from __future__ import annotations

import copy
import datetime as dt
import json
import pathlib
import re

import pytest

from datproof_feed import answers, pages

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
PAGE, TWIN = f"{answers.SLUG}/index.html", f"{answers.SLUG}/index.md"


@pytest.fixture(scope="module")
def feed():
    return pages.load(SITE / "v1")


def render(feed):
    return pages.render(feed, (SITE / "index.html").read_text(), pages.load_config(SITE))


def results(days: int, start: dt.date) -> list[tuple[float, float]]:
    """(price paid, dollars gained or lost) for each hold, straight from the published closes and dividends."""
    one = json.loads((SITE / "v1" / "instrument" / f"{answers.TICKER}.json").read_text())
    closes = [(dt.date.fromisoformat(d), c) for d, c in one["closes"]["rows"] if dt.date.fromisoformat(d) >= start]
    divs = [(dt.date.fromisoformat(x["ex"]), x["usd"]) for x in one["dividends"]]
    out = []
    for d, c in closes:
        end = d + dt.timedelta(days=days)
        if end > closes[-1][0]:
            break
        sold, price = [x for x in closes if x[0] <= end][-1]
        out.append((c, price - c + sum(u for x, u in divs if d < x <= sold)))
    return out


def test_the_answer_matches_the_published_closes(feed):
    f = answers.facts(feed)
    start = dt.date.fromisoformat(f["odds"][answers.DAYS]["closes_from"])
    got = results(answers.DAYS, start)
    under, over = [r for c, r in got if c < answers.LINE], [r for c, r in got if c >= answers.LINE]
    assert f["under"] == (sum(r < 0 for r in under), len(under))
    assert f["over"] == (sum(r < 0 for r in over), len(over))


def test_page_and_twin_say_the_same(feed):
    files, c = render(feed), answers.content(feed, pages)
    for text in (c["lede"], c["often"], c["bands_note"], c["wait"], c["falls_note"], *[cell for row in c["bands"] + c["falls"] + c["earn"] + c["holds"] for cell in row]):
        assert pages.e(text) in files[PAGE] and text in files[TWIN], text


def test_the_page_stands_alone(feed):
    page = render(feed)[PAGE]
    assert "<script" not in page and "Content-Security-Policy" in page
    assert "not advice" in page and "Its maker holds some of the products shown." in page
    assert page.count("<h1>") == 1 and f'<link rel="canonical" href="{pages.HOME}{answers.SLUG}/">' in page


def test_it_is_linked_and_listed(feed):
    files = render(feed)
    assert f'<a href="{answers.SLUG}/">{answers.QUESTION}</a>' in files["index.html"]
    for twin in ("", "index.md"):
        assert f"<loc>{pages.HOME}{answers.SLUG}/{twin}</loc>" in files["sitemap.xml"]
        for rel in ("index.md", "llms.txt"):
            assert f"{pages.HOME}{answers.SLUG}/{twin}" in files[rel]
    adds = next(x for x in (ROOT / ".github/workflows/grid.yml").read_text().splitlines() if "git add data/" in x)
    assert f"site/{answers.SLUG}" in adds, "the daily job would build the page and never publish it"


def test_a_gap_leaves_the_last_page_up_and_the_rest_goes_out(feed, monkeypatch, capsys):
    no_closes = dict(feed, _closes={})
    assert answers.files(no_closes, (SITE / "index.html").read_text(), pages) == {}
    for broken in (lambda *a: {}, lambda *a: {PAGE: "costs None"}, lambda *a: 1 / 0):
        monkeypatch.setattr(answers, "files", broken)
        files = render(feed)
        assert PAGE not in files and "index.html" in files
        assert f"{answers.SLUG}/ not rebuilt" in capsys.readouterr().out


def with_bands(feed, change):
    new = copy.deepcopy(feed)
    bands = pages.inst(new, answers.TICKER)["by_buy_price"][str(answers.DAYS)]["bands"]
    for b in bands:
        change(b)
    return answers.content(new, pages)["lede"]


def test_the_answer_follows_the_results(feed):
    def dips_lost(b):
        b.update(buys=10, lost=9 if (b["under_usd"] or 1e9) <= answers.LINE else 1)

    def no_dips(b):
        if (b["under_usd"] or 1e9) <= answers.LINE:
            b.update(buys=0, lost=None)
    assert with_bands(feed, dips_lost).startswith("It depends on the price you pay")
    lede = with_bands(feed, no_dips)
    assert "under $" not in lede and re.search(r"Of \d+ three-month holds over the past year", lede)


def series(*prices):
    return [(dt.date(2026, 1, 1) + dt.timedelta(days=n), p) for n, p in enumerate(prices)]


def test_the_wait_to_get_back_to_100():
    # par, a small slip and back; par, a fall to $95 and back; par, then under and not back yet
    w = answers.waits(series(100, 99.2, 100, 97, 95, 98, 99.5, 97.5, 98))
    assert [(low, days, over) for _, low, days, over in w["falls"]] == [(95, 4, True), (97.5, 2, False)]
    assert w["buys"] == [1, 3, None]
    words = answers._wait_words(w["buys"])
    assert "2 days on average" in words and "within 3 days" in words and "3 buys" in words and "1 is still waiting" in words
    assert "Half were" not in answers._wait_words([4, None, None])
    assert answers.waits(series(100, 99.9, 100)) == {"falls": [], "buys": []} and answers._wait_words([None]) is None


def test_no_falls_no_section(feed):
    flat = dict(feed, _closes={answers.TICKER: [[d, 100.0] for d, _ in feed["_closes"][answers.TICKER]]})
    page, twin = answers.to_html(flat, (SITE / "index.html").read_text(), pages), answers.to_md(flat, pages)
    assert page and answers.WAIT_HEAD not in page and answers.WAIT_HEAD not in twin
    assert answers.WAIT_HEAD in render(feed)[PAGE]
