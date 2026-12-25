"""Is the hosted plug-in fit to list today? Asks it the way an AI app would, and exits 1 with the reasons if not.

    python3 scripts/listing_gate.py [address]

It must run the version in server.json, answer every tool, carry figures at most two business days old, and have
daily closes that reach the last close for each ticker (else its past results leave out recent price moves)."""
from __future__ import annotations

import json
import pathlib
import sys
import urllib.request

LISTING = json.loads((pathlib.Path(__file__).resolve().parents[1] / "server.json").read_text())
CALLS = {"compare": {}, "instrument": {"ticker": "STRC"}, "instruments": {}, "changes": {}, "scenarios": {},
         "method": {}, "check": {"ticker": "STRC", "limits": {"max_age_business_days": 2}}}


def ask(url: str, method: str, params: dict) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                          "Accept": "application/json, text/event-stream",
                                                          "User-Agent": "datproof-listing-gate"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["result"]


def problems(ask_one) -> list[str]:
    """What is wrong, in words. ask_one(method, params) returns one result."""
    out = []
    live = ask_one("initialize", {"protocolVersion": "2025-11-25"})["serverInfo"]["version"]
    if live != LISTING["version"]:
        out.append(f"the hosted copy runs version {live}, the listing says {LISTING['version']}")
    named = {t["name"] for t in ask_one("tools/list", {})["tools"]}
    if named != set(CALLS):
        out.append(f"tools differ: {sorted(named ^ set(CALLS))}")
    answers = {}
    for tool, args in CALLS.items():
        r = ask_one("tools/call", {"name": tool, "arguments": args})
        if r.get("isError"):
            out.append(f"{tool} failed: {r['content'][0]['text'][:200]}")
        else:
            answers[tool] = json.loads(r["content"][0]["text"])
    if "check" in answers:
        age = next(c for c in answers["check"]["checks"] if c["id"] == "feed_age")
        if age["result"] != "pass":
            out.append(f"the figures are too old: feed date {answers['check'].get('feed_date')}")
    for c in answers.get("compare", {}).get("columns", []):
        warning = c.get("past_year_fall", {"warning": "no past-year fall"})["warning"]
        if warning:
            out.append(f"{c['ticker']}: {warning}")
    return out


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else LISTING["remotes"][0]["url"]
    bad = problems(lambda method, params: ask(url, method, params))
    print("\n".join(["not ready to list:"] + bad) if bad else "ready to list")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
