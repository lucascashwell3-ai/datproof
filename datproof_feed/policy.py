"""Each page's content security policy: a <meta> tag naming the only places the page may load from or send to.

`add` works the list out from the page itself: the font hosts and the visitor counter it really names, and the
fingerprint of each script written into the page. Anything else, such as a script slipped in from another site, is
refused by the browser. GitHub Pages sends no headers of ours, so a <meta> is the only way to say it.
"""
from __future__ import annotations

import base64
import hashlib
import re
from html.parser import HTMLParser

FONTS = {"https://fonts.googleapis.com": "https://fonts.gstatic.com", "https://api.fontshare.com": "https://cdn.fontshare.com"}
TAG = re.compile(r'<meta http-equiv="Content-Security-Policy" content="[^"]*">\n')
CHARSET = '<meta charset="utf-8">'


class _Scripts(HTMLParser):
    """Collects the code of each script written into the page. Data (JSON-LD) never runs, so it is left out."""

    def __init__(self, html: str):
        super().__init__()
        self.code, self.inside = [], False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        self.inside = tag == "script" and "src" not in given and given.get("type") != "application/ld+json"
        if self.inside:
            self.code.append("")

    def handle_data(self, data):
        if self.inside:
            self.code[-1] += data

    def handle_endtag(self, tag):
        self.inside = False


def _written_in(html: str) -> list[str]:
    """The fingerprint of each script written into the page."""
    return ["'sha256-" + base64.b64encode(hashlib.sha256(c.encode()).digest()).decode() + "'" for c in _Scripts(html).code]


def policy(html: str) -> str:
    styles = [h for h in FONTS if f'"{h}/' in html]
    script, send = _written_in(html), []
    counter = re.search(r'data-goatcounter="(https://[a-z0-9-]+\.goatcounter\.com)/count"', html)
    if counter:
        send.append(counter.group(1))
    if "static.cloudflareinsights.com/beacon" in html:
        script.append("https://static.cloudflareinsights.com")
        send.append("https://cloudflareinsights.com")
    rules = {"default-src": ["'none'"], "script-src": ["'self'", *script],
             "style-src": ["'self'", "'unsafe-inline'", *styles],  # the charts set their sizes in style attributes
             "font-src": [FONTS[h] for h in styles] or ["'none'"], "img-src": ["'self'", *send], "connect-src": ["'self'", *send],
             "object-src": ["'none'"], "base-uri": ["'none'"], "form-action": ["'none'"]}
    return "; ".join(f"{k} {' '.join(v)}" for k, v in rules.items())


def add(html: str) -> str:
    """The page with its policy as the first thing after the character set, in place of any it had."""
    html = TAG.sub("", html)
    after = CHARSET if CHARSET in html else "<head>"
    if after not in html:
        return html  # not a whole page: nowhere to put a policy
    head, rest = html.split(after, 1)
    return f'{head}{after}\n<meta http-equiv="Content-Security-Policy" content="{policy(html)}">\n{rest.removeprefix(chr(10))}'
