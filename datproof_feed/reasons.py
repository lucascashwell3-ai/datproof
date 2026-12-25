"""Why a figure could not be had, in our own words.

A source's error text can quote whatever the source sent, and everything under /v1/ is read by people's AI apps. So
the published reason is always one of the short lines below, and the raw text goes to the job log only.
"""
from __future__ import annotations

import sys

SLOW = "the source did not answer in time"
UNREACHABLE = "the source could not be reached"
REFUSED = "the source answered with an error (HTTP {code})"
CHECK = "the answer failed a check"
UNREADABLE = "the answer could not be read"
SKIPPED = "skipped: the source had already failed to answer in this run"
FILE = "a saved file could not be read"
OTHER = "the source could not be read"

_logged: set[str] = set()


class Skipped(Exception):
    """A source not asked again, because it did not answer earlier in the same run."""


def reason(e: Exception) -> str:
    """The fixed line for an exception. The raw text is printed once, on one line, to the job log."""
    raw = ascii(f"{type(e).__name__}: {e}"[:300])
    if raw not in _logged:
        _logged.add(raw)
        print(f"source error, not published: {raw}", file=sys.stderr)
    names = {c.__name__ for c in type(e).__mro__}
    code = getattr(getattr(e, "response", None), "status_code", None)
    if isinstance(code, int):
        return REFUSED.format(code=code)
    if "Skipped" in names:
        return SKIPPED
    if any("Timeout" in n for n in names):
        return SLOW
    if names & {"ConnectionError", "TransportError"}:
        return UNREACHABLE
    if "Bad" in names:
        return CHECK
    if names & {"ValueError", "LookupError", "TypeError", "AttributeError", "ArithmeticError"}:
        return UNREADABLE
    return FILE if "OSError" in names else OTHER
