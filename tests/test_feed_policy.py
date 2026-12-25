"""Every page carries a content security policy that fits it: only the hosts it uses, only its own scripts."""
from __future__ import annotations

import pathlib
import re

import pytest

from datproof_feed import pages, policy

SITE = pathlib.Path(__file__).resolve().parents[1] / "site"
PAGES = sorted(p.relative_to(SITE).as_posix() for p in SITE.rglob("*.html"))


def rules(html: str) -> dict[str, list[str]]:
    found = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', html)
    assert len(found) == 1
    return {r.split()[0]: r.split()[1:] for r in found[0].split("; ")}


@pytest.mark.parametrize("rel", PAGES)
def test_every_page_has_the_policy_its_content_calls_for(rel):
    html = (SITE / rel).read_text()
    assert policy.add(html) == html, f"{rel}: its scripts or hosts changed; run it through policy.add again"
    r = rules(html)
    assert r["default-src"] == r["object-src"] == r["base-uri"] == ["'none'"]
    assert "'unsafe-inline'" not in r["script-src"] and "'unsafe-eval'" not in r["script-src"]
    assert not any(v in ("*", "https:", "data:") for values in r.values() for v in values)
    assert html.index("Content-Security-Policy") < re.search(r"<(script|style|link)\b", html).start(), "before anything it governs"


def test_only_the_home_page_may_send_to_the_counter():
    for rel in PAGES:
        sends = [h for h in rules((SITE / rel).read_text())["connect-src"] if h != "'self'"]
        assert sends == (["https://lucascashwell.goatcounter.com"] if rel == "index.html" else []), rel


def test_a_planted_script_changes_the_policy_so_the_check_above_catches_it():
    html = (SITE / "grid/index.html").read_text()
    planted = html.replace("</body>", "<script>steal()</script></body>")
    assert planted != html and policy.add(planted) != planted


def test_the_policy_follows_the_counter_setting():
    page = (SITE / "index.html").read_text()
    feed = pages.load(SITE / "v1")
    off = rules(pages.render(feed, page, {})["index.html"])
    assert off["connect-src"] == off["script-src"] == ["'self'"]
    cf = rules(pages.render(feed, page, {"counter": {"provider": "cloudflare", "code": "0" * 32}})["index.html"])
    assert cf["script-src"] == ["'self'", "https://static.cloudflareinsights.com"]
    assert cf["connect-src"] == ["'self'", "https://cloudflareinsights.com"]


def test_a_script_closed_in_an_unusual_way_is_still_seen():
    page = '<head><meta charset="utf-8"></head><script>one()</script ><SCRIPT>two()</SCRIPT\n><script src="a.js"></script>'
    assert len([v for v in rules(policy.add(page))["script-src"] if v.startswith("'sha256-")]) == 2
