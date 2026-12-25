"""server.json, the official MCP Registry listing, matches the plug-in it lists; publishing it is by hand only."""
from __future__ import annotations

import json
import pathlib

import pytest

from datproof_feed import pages, publish, server
from scripts import listing_gate
from tests.test_feed_server import SNAP

ROOT = pathlib.Path(__file__).resolve().parents[1]
LISTING = json.loads((ROOT / "server.json").read_text())


def problems(doc: dict) -> list[str]:
    out = []
    if [r.get("url") for r in doc.get("remotes", [])] != [pages.HOSTED_MCP]:
        out.append(f"remotes is not only {pages.HOSTED_MCP}")
    if doc.get("version") != server.SERVER_INFO["version"]:
        out.append("version differs from the plug-in's own")
    if doc.get("websiteUrl") != server.HOME:
        out.append("websiteUrl is not the home page")
    if not 1 <= len(doc.get("description", "")) <= 100:  # the registry refuses longer
        out.append("description is not 1 to 100 characters")
    if doc.get("packages"):
        out.append("lists a package, but none is published")
    return out


def test_listing_matches_the_plugin():
    assert problems(LISTING) == []


@pytest.mark.parametrize("change", [{"remotes": []}, {"version": "0.0.1"}, {"websiteUrl": "https://example.com/"},
                                    {"description": "x" * 101}, {"packages": [{}]}])
def test_planted_mismatch_is_caught(change):
    assert problems({**LISTING, **change})


def test_listing_workflow_runs_by_hand_and_publishes_only_when_asked():
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / "registry.yml").read_text())
    on = doc[True]  # YAML reads the key `on` as true
    assert list(on) == ["workflow_dispatch"]
    assert on["workflow_dispatch"]["inputs"]["publish"]["default"] is False
    runs = [s for s in doc["jobs"]["list"]["steps"] if '" publish' in str(s.get("run", "")) or "login" in str(s.get("run", ""))]
    assert len(runs) == 1 and "inputs.publish" in runs[0]["if"] and "refs/heads/main" in runs[0]["if"]


# ---------- the gate the workflow runs before it publishes ----------

@pytest.fixture
def ask(tmp_path, monkeypatch):
    """The plug-in on a feed dated today whose closes reach the last close."""
    import datetime as dt
    publish.publish(SNAP, tmp_path, None)
    f = tmp_path / "instruments.json"
    doc = json.loads(f.read_text())
    for i in doc["instruments"]:
        i["closes_to"] = i["close_usd"]["as_of"]
    f.write_text(json.dumps(doc))
    monkeypatch.setenv("DATPROOF_FEED", str(tmp_path))
    monkeypatch.setattr(server, "_today", lambda: dt.date.fromisoformat(SNAP["date"]))
    return lambda method, params: server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})["result"]


def test_gate_passes_a_fresh_plugin(ask):
    assert listing_gate.problems(ask) == []


def test_planted_faults_stop_the_listing(ask, tmp_path, monkeypatch):
    import datetime as dt
    monkeypatch.setitem(server.SERVER_INFO, "version", "0.9")
    monkeypatch.setattr(server, "_today", lambda: dt.date.fromisoformat(SNAP["date"]) + dt.timedelta(days=9))
    doc = json.loads((tmp_path / "instruments.json").read_text())
    doc["instruments"][0]["closes_to"] = "2020-01-01"
    (tmp_path / "instruments.json").write_text(json.dumps(doc))
    (tmp_path / "changes.json").unlink()
    bad = " | ".join(listing_gate.problems(ask))
    for word in ("version 0.9", "changes failed", "too old", "past results stop at 2020-01-01"):
        assert word in bad
