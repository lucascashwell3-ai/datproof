"""Answer pages: one real question each, answered from today's feed. Written by pages.render() with the rest of the
site, so every figure and date follows the daily build. When a figure an answer rests on is missing, that page is left
as it was and the rest of the site still goes out."""
from __future__ import annotations

import datetime as dt
import math
import statistics

from datproof_feed import compare as cmp

SLUG = "strc-for-idle-cash"
TICKER = "STRC"
QUESTION = "When is STRC a good place for idle cash?"
LINE = 95  # a band edge in the feed's by_buy_price: holds bought under it against holds bought at it or over
AT_PAR = 99.5  # a close this high counts as back at $100
SLIP = 0.5     # a buy near $100 starts waiting once a close is this far under the price paid
FALL = 2       # a fall gets its own row once a close is this far under $100
AMOUNT = 10_000
DAYS = 90
SPANS = [(30, "1 month"), (90, "3 months"), (180, "6 months")]
# The same question asked of every row: can you get back less than you put in?
PLACES = [("hys_top", "Top high-yield savings", "No, up to the $250,000 FDIC limit"),
          ("tbill_4w", "4-week T-bill", "No, if held to the end"),
          ("mmf_spaxx", "Money market fund (SPAXX)", "Rarely")]


def _v(node):
    return node.get("value") if isinstance(node, dict) else None


def facts(feed: dict) -> dict | None:
    """Every figure the page prints, worked out once for both the page and its Markdown twin. None when one that the
    answer rests on is missing."""
    ins = next((i for i in feed.get("instruments") or [] if i.get("ticker") == TICKER), None)
    rates = {r.get("id"): r for r in (feed.get("comparison_rates") or {}).get("rates") or []}
    if not ins:
        return None
    y, close, rate = _v(ins.get("yield_pct")), _v(ins.get("close_usd")), _v(ins.get("stated_rate_pct"))
    odds = {d: (ins.get("hold_odds") or {}).get(str(d)) or {} for d, _ in SPANS}
    rows = [(k, d) for k, d in ((dt.date.fromisoformat(str(a)[:10]), float(b))
            for a, b in (feed.get("_closes") or {}).get(TICKER) or [])]
    places = [(label, _v(rates[i].get("yield_pct")), rates[i]["yield_pct"], less) for i, label, less in PLACES
              if i in rates and _v(rates[i].get("yield_pct")) is not None]
    if None in (y, close, rate) or odds[DAYS].get("median_pct") is None or not rows or not places:
        return None
    start = max(rows[-1][0] - dt.timedelta(days=365), dt.date.fromisoformat(odds[DAYS]["closes_from"]))  # the tables' own first day
    rows = [r for r in rows if r[0] >= start]
    bands = {d: ((ins.get("by_buy_price") or {}).get(str(d)) or {}).get("bands") or [] for d, _ in SPANS}
    known = [b for b in bands[DAYS] if b.get("lost") is not None and b.get("buys")]
    under, over = [b for b in known if (b.get("under_usd") or 1e9) <= LINE], [b for b in known if (b.get("from_usd") or 0) >= LINE]
    if not known:
        return None
    tally = lambda bs: (sum(b["lost"] for b in bs), sum(b["buys"] for b in bs))  # noqa: E731
    return {"ins": ins, "y": y, "close": close, "close_as_of": ins["close_usd"].get("as_of"), "rate": rate,
            "odds": odds, "rows": rows, "low": min(rows, key=lambda r: r[1]), "places": places, "bands": bands,
            "under": tally(under), "over": tally(over),
            "fall": _v(ins.get("worst_drop_pct")), "closes_to": cmp.history(ins)["closes_to"],
            "div_share": rate * (ins.get("par_usd") or 100) / 100 * DAYS / 365,
            "back": (ins.get("backing") or {}), "date": feed["date"],
            "settle": ((feed.get("where_to_buy") or {}).get("settlement") or {}),
            "tax": (feed.get("tax_statements") or {}).get("Strategy") or {}}


def waits(rows: list[tuple[dt.date, float]]) -> dict:
    """How long it took to get back to $100. `falls`: each stretch between two closes at par that went $2 or more under it, as
    (last day at par, lowest close, days, over). `buys`: for each close at par that then slipped, days from the slip to the next
    close at par, or None while it is still under."""
    par = [n for n, (_, c) in enumerate(rows) if c >= AT_PAR]
    end, falls, buys = rows[-1][0], [], []
    for a, b in zip(par, [*par[1:], None]):
        between = [c for _, c in rows[a + 1:b]]
        if between and min(between) <= 100 - FALL:
            falls.append((rows[a][0], min(between), ((rows[b][0] if b else end) - rows[a][0]).days, b is not None))
    for a in par:
        slip = next((n for n in range(a + 1, len(rows)) if rows[n][1] < rows[a][1] - SLIP), None)
        if slip is not None:
            back = next((n for n in par if n >= slip), None)
            buys.append((rows[back][0] - rows[slip][0]).days if back is not None else None)
    return {"falls": falls, "buys": buys}


def _wait_words(buys: list[int | None]) -> str | None:
    done = [b for b in buys if b is not None]
    if not done:
        return None
    still, half = len(buys) - len(done), statistics.median([math.inf if b is None else b for b in buys])
    days = lambda n: f"{n} day{'' if n == 1 else 's'}"  # noqa: E731
    return (f"After buying near $100 and seeing it slip by 50 cents or more, the wait to get back was {days(round(statistics.mean(done)))} on average"
            + (f". Half were back within {days(math.ceil(half))}" if math.isfinite(half) else "")
            + f". That is {len(buys)} buys, one for each close near $100"
            + (f"; {still} {'is' if still == 1 else 'are'} still waiting and not in the average." if still else "."))


def _in_band(b: dict, price: float) -> bool:
    return (b.get("from_usd") is None or price >= b["from_usd"]) and (b.get("under_usd") is None or price < b["under_usd"])


def content(feed: dict, p) -> dict | None:
    """The page's words and tables, once. p is the pages module: its rounding, dates and escaping."""
    f = facts(feed)
    if not f:
        return None
    o = f["odds"][DAYS]
    top = f["places"][0]
    earns = lambda rate: p.usd(AMOUNT * rate / 100 * DAYS / 365)  # noqa: E731
    (ul, un), (ol, on) = f["under"], f["over"]
    if un and on:
        lede = (("Going by the past year, when it was bought on a dip and given time." if ul / un < ol / on else
                 "It depends on the price you pay and how long you can wait.")
                + f" Of {un} three-month holds bought under ${LINE}, {ul or 'none'} lost money. Of {on} bought at ${LINE} or more, "
                f"{ol or 'none'} did.")
    else:  # every hold in the past year was bought on one side of the line, so there is nothing to compare
        lede = (f"It depends on the price you pay and how long you can wait. Of {un + on} three-month holds over the past year, "
                f"{(ul + ol) or 'none'} lost money.")
    lede += (f" {TICKER} last closed at {p.usd(f['close'], 2)}, and yields {p.pct(f['y'])} a year at that price against "
             f"{p.pct(top[1])} in a top high-yield savings account.")
    earn = [[TICKER, p.pct(f["y"]), earns(f["y"]), "Yes, the price moves daily"]]
    earn += [[label, p.pct(r), earns(r), less] for label, r, _, less in f["places"]]
    holds = [[name, p.pct(c["ahead_pct"]), p.pct(c["beat_tbill_pct"]), p.signed(c["median_pct"]), p.signed(c["worst_pct"])]
             for d, name in SPANS for c in [f["odds"][d]] if c.get("median_pct") is not None]
    cell = lambda b: ("Too few yet" if b.get("lost") is None else f"{b['lost']} of {b['buys']} lost, {p.signed(b['avg_pct'])}")  # noqa: E731
    bands = [[b["label"][0].upper() + b["label"][1:] + (" (today)" if _in_band(b, f["close"]) else "")]
             + [cell(f["bands"][d][n]) for d, _ in SPANS] for n, b in enumerate(f["bands"][DAYS])]
    low_days = [d for d, c in f["rows"] if c < LINE]
    last, dips = f["rows"][-1][0] - dt.timedelta(days=DAYS), [0]  # three-month holds under the line, dip by dip
    for d, c in f["rows"]:
        if c >= LINE:
            dips.append(0)
        elif d <= last:
            dips[-1] += 1
    most = max(dips)
    same = f", and {most} of the {un} three-month holds under ${LINE} began in the same dip" if most > 1 else ""
    runs = sum(1 for (_, a), (_, c) in zip([(None, 1e9), *f["rows"]], f["rows"]) if c < LINE <= a)
    span = f"{p.day(o['closes_from'])} to {p.day(f['closes_to'])}"
    w = waits(f["rows"])
    falls = [["From " + p.day(d.isoformat()), p.usd(low, 2), f"{n} days" + ("" if over else " so far, not back yet")] for d, low, n, over in w["falls"]]
    asks = [("Is STRC insured like a savings account?",
             "No. It is a preferred stock on Nasdaq, not a bank deposit, so FDIC insurance does not cover it."),
            ("How often does it pay?",
             "Every business day. Each dividend is declared by Strategy's board, and Strategy sets the rate, which it can "
             "raise or lower. Strategy says it adjusts the rate to keep the price near $100."),
            ("How fast can I get the cash back?",
             "You sell it at the market price on any day the market is open. " + (f["settle"].get("plain") or
             "US stock trades settle one business day later."))]
    if f["tax"].get("quote"):
        asks.append(("How are the dividends taxed?",
                     "Strategy reported that all of its 2025 distributions on its preferred stock were a nontaxable return "
                     "of capital, which lowers your cost basis. It says this can change. Check your own situation."))
    back = f["back"]
    behind = (f"Strategy holds {p.usd(back['backing_x'], 2)} of bitcoin and cash for each $1 it owes on {TICKER} "
              f"and everything ahead of it in line." if back.get("backing_x") is not None else None)
    ins = f["ins"]
    src = [(f"{TICKER} price, {p.day(f['close_as_of'])}", ins["close_usd"].get("source")),
           (f"{TICKER} rate, {p.day((ins['stated_rate_pct'] or {}).get('as_of'))}", ins["stated_rate_pct"].get("source"))]
    src += [(f"{label}, {p.day(n.get('as_of'))}", n.get("source")) for label, _, n, _ in f["places"]]
    prof = (ins.get("profile") or {}).get("issuer_aims_price_near_100") or {}
    if prof.get("source"):
        src.append(("Strategy's filing on the rate and the $100 price", prof["source"]))
    if f["tax"].get("source_url"):
        src.append(("Strategy on taxes", f["tax"]["source_url"]))
    return {"f": f, "lede": lede, "earn": earn, "holds": holds, "bands": bands, "span": span, "asks": asks,
            "behind": behind, "sources": src, "falls": falls, "wait": _wait_words(w["buys"]),
            "falls_note": (f"Falls to ${100 - FALL} or lower, counted from the last close at ${AT_PAR:.2f} or higher to the next one. One year of closes, "
                           "so a short record."),
            "bands_note": (f"Holds that lost money, then the average result. Dividends plus price change, bought on each trading day. "
                           f"Daily closes, {span}. The holds overlap{same}. "
                           f"This is one year's record, not a rule."),
            "often": (f"{TICKER} closed under ${LINE} on {len(low_days)} of {len(f['rows'])} trading days, in {runs} separate "
                      f"dip{'s' if runs != 1 else ''}. The lowest close was {p.usd(f['low'][1], 2)} on {p.day(f['low'][0].isoformat())}."),
            "earn_note": "Dividends or interest only, before tax, at today's rates.",
            "holds_note": "Every price together, dividends plus price change, over the same closes.",
            "cushion": (f"Three months of dividends come to about {p.usd(f['div_share'], 2)} a share. If the price falls by "
                        "more than that while you hold, you end with less than you put in."),
            "suits": [("Cash with no deadline", "If the price dips, you can keep collecting dividends and wait."),
                      ("Cash with a date on it", "For rent, payroll or taxes, insured savings or a T-bill held to the end "
                       "gives the full amount back.")]}


HEAD_EARN = ["Where", "Pays a year", f"${AMOUNT:,} for 3 months", "Can you get back less?"]
HEAD_HOLDS = ["Held for", "Ended ahead", "Beat a T-bill", "Typical", "Worst"]
HEAD_FALLS = ["Fall", "Lowest close", "Back near $100 after"]
HEAD_BANDS = ["Price paid"] + [f"Held {name}" for _, name in SPANS]


def _table(head, rows, p, caption: str, mark: str | None = None) -> str:
    th = "".join(f'<th scope="col">{p.e(h)}</th>' for h in head)
    body = "".join(f'<tr{" class=aq-here" if mark and mark in r[0] else ""}><th scope="row">{p.e(r[0])}</th>'
                   + "".join(f'<td data-h="{p.e(h)}">{p.e(c)}</td>' for h, c in zip(head[1:], r[1:])) + "</tr>" for r in rows)
    return f'<table class="aq-an"><caption class="vh">{p.e(caption)}</caption><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'


def chart(f: dict, p) -> str:
    """The daily closes as one line, drawn into the page so it needs no script."""
    rows, w, h, left, right, top, bottom = f["rows"], 720, 260, 44, 12, 26, 28
    lo = 10 * int(min(c for _, c in rows) // 10)
    hi = max(105, 5 * (int(max(c for _, c in rows) // 5) + 1))
    d0, d1 = rows[0][0], rows[-1][0]
    x = lambda d: left + (d - d0).days / (d1 - d0).days * (w - left - right)  # noqa: E731
    y = lambda c: top + (hi - c) / (hi - lo) * (h - top - bottom)  # noqa: E731
    line = " ".join(f"{x(d):.1f},{y(c):.1f}" for d, c in rows)
    grid = "".join(f'<line x1="{left}" x2="{w - right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="{"par" if v == 100 else "gl"}"/>'
                   f'<text x="{left - 8}" y="{y(v) + 4:.1f}" text-anchor="end">${v}</text>' for v in range(lo, int(hi) + 1, 10))
    grid = (f'<rect x="{left}" y="{y(LINE):.1f}" width="{w - left - right}" height="{y(lo) - y(LINE):.1f}"/>' + grid
            + f'<text class="k" x="{left + 8}" y="{y(lo) - 12:.1f}">Under ${LINE}</text>')
    ld, lc = f["low"]
    side = "end" if x(ld) > w * 0.7 else "start"
    lab = f'<circle cx="{x(ld):.1f}" cy="{y(lc):.1f}" r="4"/><text class="k" x="{x(ld) + (-10 if side == "end" else 10):.1f}" y="{y(lc) + 5:.1f}" text-anchor="{side}">{p.usd(lc, 2)}, {p.day(ld.isoformat())}</text>'
    ends = (f'<text x="{left}" y="{h - 6}">{p.day(d0.isoformat())}</text>'
            f'<text x="{w - right}" y="{h - 6}" text-anchor="end">{p.day(d1.isoformat())}</text>')
    title = f"{TICKER} daily closing price, {p.day(d0.isoformat())} to {p.day(d1.isoformat())}, lowest {p.usd(lc, 2)}"
    return f'<svg class="aq-px" viewBox="0 0 {w} {h}" role="img" aria-label="{p.e(title)}">{grid}<polyline points="{line}"/>{lab}{ends}</svg>'


CSS = """.aq > * { max-width: 52rem; }
.aq p, .aq ul { max-width: 62ch; }
.aq .lede { max-width: 62ch; font-size: var(--t-lg); line-height: 1.5; }
.aq h2 { margin-top: 3.25rem; font-size: var(--t-lg); }
.aq .fine { margin-top: 0.875rem; font-size: var(--t-sm); color: var(--ink-3); }
.aq h2 + .aq-an, .aq h2 + .aq-px { margin-top: 1rem; }
.aq-an { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
.aq-an th, .aq-an td { padding: 0.75rem 1rem 0.75rem 0; text-align: left; border-bottom: 1px solid var(--line); vertical-align: baseline; }
.aq-an thead th { font-size: var(--t-sm); font-weight: 500; color: var(--ink-3); }
.aq-an tbody th { font-weight: 600; color: var(--ink); }
.aq-an td { color: var(--ink-2); }
.aq-an .aq-here th, .aq-an .aq-here td { color: var(--ink); font-weight: 700; }
.aq-px { display: block; width: 100%; height: auto; overflow: visible; }
.aq-px + p { margin-top: 1rem; }
.aq-px polyline { fill: none; stroke: var(--accent); stroke-width: 2; stroke-linejoin: round; }
.aq-px rect { fill: var(--accent-wash); }
.aq-px circle { fill: var(--accent); }
.aq-px .gl { stroke: var(--line); } .aq-px .par { stroke: var(--ink-3); stroke-dasharray: 4 4; }
.aq-px text { fill: var(--ink-3); font-size: 13px; font-family: var(--f-text); } .aq-px .k { fill: var(--ink); font-weight: 600; }
.aq-two { display: grid; grid-template-columns: 1fr 1fr; gap: 1.5rem; margin-top: 1rem; }
.aq-two h3, .aq-qa h3 { font-family: var(--f-text); letter-spacing: 0; font-size: var(--t-md); font-weight: 600; color: var(--ink); }
.aq-two p, .aq-qa p { margin-top: 0.375rem; }
.aq-qa h3 { margin-top: 1.5rem; }
.aq .doors { margin-top: 3rem; }
@media (max-width: 40rem) {
  .aq-two { grid-template-columns: 1fr; }
  .aq-an thead { position: absolute; clip-path: inset(50%); width: 1px; height: 1px; overflow: hidden; }
  .aq-an tr { display: block; padding: 0.875rem 0; border-bottom: 1px solid var(--line); }
  .aq-an th, .aq-an td { display: flex; justify-content: space-between; gap: 1rem; padding: 0.1875rem 0; border: 0; text-align: right; }
  .aq-an tbody th { text-align: left; }
  .aq-an td::before { content: attr(data-h); color: var(--ink-3); text-align: left; }
  .aq-px text { font-size: 22px; }
}"""


WAIT_HEAD = "How long it takes to get back to $100"


def _wait_html(c: dict, p) -> str:
    if not c["falls"] or not c["wait"]:
        return ""
    return (f"  <h2>{WAIT_HEAD}</h2>\n  {_table(HEAD_FALLS, c['falls'], p, 'Each fall from $100 and the days to get back')}\n"
            f'  <p class="fine">{p.e(c["falls_note"])}</p>\n  <p>{p.e(c["wait"])}</p>\n')


def to_html(feed: dict, home_html: str, p) -> str | None:
    c = content(feed, p)
    if not c:
        return None
    f, date = c["f"], f"{feed['date']}"
    links = "".join(f'<li><a href="{p.url(u)}" rel="noopener">{p.e(t)}</a></li>' for t, u in c["sources"] if u)
    body = f"""  <h1>{p.e(QUESTION)}</h1>
  <p class="upd">Updated <time datetime="{date}">{p.day(date)}</time></p>
  <p class="lede">{p.e(c['lede'])}</p>
  <h2>Results by the price you pay</h2>
  {_table(HEAD_BANDS, c['bands'], p, "Past holds by the price paid and the time held", "(today)")}
  <p class="fine">{p.e(c['bands_note'])}</p>
  <p>{p.e(c['cushion'])}</p>
  <h2>How often it trades under ${LINE}</h2>
  {chart(f, p)}
  <p>{p.e(c['often'])}</p>
{_wait_html(c, p)}  <h2>What {p.usd(AMOUNT)} earns in three months</h2>
  {_table(HEAD_EARN, c['earn'], p, f"What {p.usd(AMOUNT)} earns in three months, by place")}
  <p class="fine">{p.e(c['earn_note'])}</p>
  <h2>How long to wait</h2>
  {_table(HEAD_HOLDS, c['holds'], p, "Past results by holding time")}
  <p class="fine">{p.e(c['holds_note'])}</p>
  <h2>Which cash it suits</h2>
  <div class="aq-two">{''.join(f'<div><h3>{p.e(h)}</h3><p>{p.e(t)}</p></div>' for h, t in c['suits'])}</div>
""" + (f"  <h2>What stands behind it</h2>\n  <p>{p.e(c['behind'])}</p>\n" if c["behind"] else "") + f"""  <h2>Common questions</h2>
  <div class="aq-qa">{''.join(f'<h3>{p.e(q)}</h3><p>{p.e(a)}</p>' for q, a in c['asks'])}</div>
  <p class="doors"><a class="btn" href="../#calc">See what your cash could earn</a> <a class="btn btn-quiet" href="../#agent">Connect your agent</a></p>
  <h2>Sources</h2>
  <ul>{links}</ul>
  <p class="fine">Facts and arithmetic, not advice. Past results do not predict future results.</p>
"""
    page = (SLUG, QUESTION, c["lede"], "", [])
    out = p.legal_html(page, home_html)
    a, b = out.index('<main class="wrap legal">'), out.index("</main>")
    out = out[:a] + '<main class="wrap legal aq">\n' + body + out[b:]
    return out.replace("</style>", CSS + "\n</style>", 1)


def _md_table(head, rows) -> str:
    return "\n".join("| " + " | ".join(r) + " |" for r in [head, ["---"] * len(head), *rows])


def to_md(feed: dict, p) -> str | None:
    c = content(feed, p)
    if not c:
        return None
    parts = [f"# {QUESTION}", f"Updated {p.day(feed['date'])}. Page: {p.HOME}{SLUG}/", c["lede"],
             "## Results by the price you pay", _md_table(HEAD_BANDS, c["bands"]), c["bands_note"], c["cushion"],
             f"## How often it trades under ${LINE}", c["often"],
             *([f"## {WAIT_HEAD}", _md_table(HEAD_FALLS, c["falls"]), c["falls_note"], c["wait"]] if c["falls"] and c["wait"] else []),
             f"## What {p.usd(AMOUNT)} earns in three months", _md_table(HEAD_EARN, c["earn"]), c["earn_note"],
             "## How long to wait", _md_table(HEAD_HOLDS, c["holds"]), c["holds_note"]]
    parts += ["## Which cash it suits", "\n".join(f"- {h}: {t}" for h, t in c["suits"])]
    if c["behind"]:
        parts += ["## What stands behind it", c["behind"]]
    parts += ["## Common questions"] + [f"**{q}** {a}" for q, a in c["asks"]]
    parts += ["## Sources", "\n".join(f"- [{t}]({u})" for t, u in c["sources"] if u),
              "Facts and arithmetic, not advice. Past results do not predict future results."]
    return "\n\n".join(parts) + "\n"


def files(feed: dict, home_html: str, p) -> dict[str, str]:
    """The page and its twin by path under site/, or nothing when a figure it rests on is missing."""
    page, twin = to_html(feed, home_html, p), to_md(feed, p)
    return {f"{SLUG}/index.html": page, f"{SLUG}/index.md": twin} if page and twin else {}
