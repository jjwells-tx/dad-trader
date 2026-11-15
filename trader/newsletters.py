"""InvestorPlace newsletter ingest: portfolio tables and alert posts -> signals for Dad's book.

Dad's picks come from four InvestorPlace services that share one login and one page layout:

    growthinvestor          Growth Investor (Navellier)          3 risk buckets, Total Grade column
    earlystageinvestor      Early Stage Investor (Lango)         themed baskets, Notes column, LEAPS table
    frysinvestmentreport    Fry's Investment Report (Fry)        one flat table
    innovationinvestor      Innovation Investor (Lango)          Core / Venture

Each service's /portfolio/ page is server-rendered HTML: one <table> per bucket, a header row of <th>, and one
row per pick. The symbol cell holds the ticker plus status tags (NEW, HOLD, SELL, 1/3 SELL, TOP 5, TOP BUY).
Alerts ("Sell MasTec, Inc. (MTZ)") are posts under /<service>/YYYY/MM/DD/<slug>/.

The pages need Dad's subscriber login. `fetch()` sends a saved Cookie header; when it has expired the site
redirects to /ipa-login/ and we raise LoginExpired, so the rung sheet can say the newsletter data is stale.
"""
import json, re, urllib.request
from datetime import date, datetime
from html.parser import HTMLParser

SERVICES = {
    "growthinvestor": "Growth Investor",
    "earlystageinvestor": "Early Stage Investor",
    "frysinvestmentreport": "Fry's Investment Report",
    "innovationinvestor": "Innovation Investor",
}
BASE = "https://investorplace.com"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"

# status tags, longest first so "1/3 SELL" wins over "SELL" and "TOP BUY" over "BUY"
TAGS = [(re.compile(r"\b(\d)/(\d)\s+SELL\b"), "sell_partial"), (re.compile(r"\bTOP\s+(?:5|BUY)\b"), "top"),
        (re.compile(r"\bSELL\b"), "sell"), (re.compile(r"\bHOLD\b"), "hold"), (re.compile(r"\bNEW\b"), "new")]
OPTION = re.compile(r"^[A-Z]{1,5}\d{6}[CP]\d{8}$")          # KTOS270115C00070000


class LoginExpired(Exception):
    pass


# ---------------------------------------------------------------- HTML -> tables

class _Tables(HTMLParser):
    """Collect every <table> as (heading, header cells, rows of cell text), heading = last h1-h4 before it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.heading, self._h = [], "", None
        self._t = self._row = self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4") and self._t is None:
            self._h = []
        elif tag == "table":
            self._t = dict(heading=self.heading, header=[], rows=[])
        elif tag == "tr" and self._t is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = [tag, []]
        elif tag in ("br", "p", "div") and self._cell is not None:
            self._cell[1].append("\n")
        elif self._cell is not None:
            self._cell[1].append(" ")          # <a>CRS</a><span>SELL</span> must not read as "CRSSELL"

    def handle_endtag(self, tag):
        if self._cell is not None and tag not in ("td", "th"):
            self._cell[1].append(" ")
        if tag in ("h1", "h2", "h3", "h4") and self._h is not None:
            self.heading = " ".join("".join(self._h).split())
            self._h = None
        elif tag in ("td", "th") and self._cell is not None:
            kind, parts = self._cell
            self._row.append((kind, "\n".join(" ".join(l.split()) for l in "".join(parts).splitlines() if l.strip())))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row and all(k == "th" for k, _ in self._row) and not self._t["header"]:
                self._t["header"] = [t.lower() for _, t in self._row]
            elif self._row:
                self._t["rows"].append([t for _, t in self._row])
            self._row = None
        elif tag == "table" and self._t is not None:
            self.tables.append(self._t)
            self._t = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell[1].append(data)
        elif self._h is not None:
            self._h.append(data)


def _num(s):
    s = (s or "").replace("$", "").replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _date(s):
    for fmt in ("%m/%d/%y", "%m/%d/%Y"):
        try:
            return datetime.strptime((s or "").strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _col(header, *names):
    for i, h in enumerate(header):
        if any(n in h for n in names):
            return i
    return None


def split_symbol(cell):
    """'PWR\\n1/3 SELL' -> ('PWR', ['sell_partial:1/3']).  'ASTS TOP BUY' -> ('ASTS', ['top'])."""
    parts = cell.split()
    if not parts:
        return None, []
    ticker, rest = parts[0].upper(), " ".join(parts[1:]).upper()
    tags = []
    for rx, name in TAGS:
        m = rx.search(rest)
        if m:
            tags.append(f"sell_partial:{m.group(1)}/{m.group(2)}" if name == "sell_partial" else name)
            rest = rx.sub(" ", rest)
    return ticker, tags


def notes_signals(notes):
    """Structured bits Dad's system cares about from the free-text Notes column."""
    out = {}
    m = re.search(r"stop loss:?\s*\$?([\d.,]+)", notes or "", re.I)
    if m:
        out["stop_loss"] = _num(m.group(1))
    m = re.search(r"\b(1/2|half|1/3|2/3|1/4|3/4)\s+position\b", notes or "", re.I)
    if m:
        out["position"] = "1/2" if m.group(1).lower() == "half" else m.group(1)
    if re.search(r"buy on all dips", notes or "", re.I):
        out["buy_dips"] = True
    return out


def tradable(ticker):
    """Stocks and ETFs only: Dad trades whole shares at WellsTrade, not options or crypto."""
    if "/" in ticker:
        return False, "crypto pair"
    if OPTION.match(ticker):
        return False, "option contract"
    return True, None


def parse_portfolio(html_text, service):
    """One row per pick: ticker, section, buy_below, tags... from a /<service>/portfolio/ page."""
    p = _Tables()
    p.feed(html_text)
    picks = []
    for t in p.tables:
        h = t["header"]
        ci = _col(h, "symbol", "ticker")
        if ci is None:
            continue
        section = re.sub(r"\s*\(\d+%\)\s*$", "", t["heading"]).strip() or "Portfolio"
        idx = dict(company=_col(h, "company"), grade=_col(h, "grade"), buy_date=_col(h, "buy date"),
                   buy_price=_col(h, "buy price"), recent=_col(h, "recent"), buy_below=_col(h, "buy below"),
                   gain=_col(h, "gain"), notes=_col(h, "notes"))
        cell = lambda r, k: r[idx[k]] if idx[k] is not None and idx[k] < len(r) else ""
        for r in t["rows"]:
            if len(r) <= ci:
                continue
            ticker, tags = split_symbol(r[ci])
            if not ticker or not re.match(r"^[A-Z0-9][A-Z0-9./-]*$", ticker):
                continue
            ok, why = tradable(ticker)
            notes = cell(r, "notes").replace("Latest Update", "").strip(" .")
            picks.append(dict(service=service, section=section, ticker=ticker,
                              company=cell(r, "company").split("\n")[0], grade=cell(r, "grade") or None,
                              buy_date=_date(cell(r, "buy_date")), buy_price=_num(cell(r, "buy_price")),
                              recent_price=_num(cell(r, "recent")), buy_below=_num(cell(r, "buy_below")),
                              gain_pct=_num(cell(r, "gain")), tags=tags, notes=notes or None,
                              extra=notes_signals(notes), tradable=ok, skip_reason=why))
    return picks


# ---------------------------------------------------------------- alerts

ALERT_URL = re.compile(r"/(\w+)/(\d{4})/(\d{2})/(\d{2})/[^/?#]+/?$")
ACTIONS = [(re.compile(r"^\s*(?:sell|take)\s+(?:(\d)/(\d)|half|some)\b", re.I), "sell_partial"),
           (re.compile(r"^\s*(?:sell|close)\b", re.I), "sell"),
           (re.compile(r"^\s*(?:buy|add)\b", re.I), "buy"),
           (re.compile(r"\bstop[- ]loss\b", re.I), "stop_loss")]


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._a = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._a = [dict(attrs).get("href") or "", []]

    def handle_endtag(self, tag):
        if tag == "a" and self._a:
            self.links.append((self._a[0], " ".join("".join(self._a[1]).split())))
            self._a = None

    def handle_data(self, data):
        if self._a is not None:
            self._a[1].append(data)


def classify_alert(title):
    """'Sell MasTec, Inc. (MTZ)' -> ('sell', ['MTZ']).  Commentary and podcasts -> (None, [...])."""
    tickers = re.findall(r"\(([A-Z]{1,5}(?:\.[A-Z])?)\)", title)
    for rx, action in ACTIONS:
        m = rx.search(title)
        if m:
            if action == "sell_partial" and m.lastindex == 2:
                action = f"sell_partial:{m.group(1)}/{m.group(2)}"
            elif action == "sell_partial" and re.match(r"\s*\w+\s+half", title, re.I):
                action = "sell_partial:1/2"
            return action, tickers
    return None, tickers


def parse_alerts(html_text, service):
    """Alert posts linked from a page (the service home or its alert category): action, ticker, date, url."""
    p = _Links()
    p.feed(html_text)
    seen, out = set(), []
    for href, text in p.links:
        url = href if href.startswith("http") else BASE + href
        m = ALERT_URL.search(url.split("?")[0])
        if not m or m.group(1) != service or not text or url in seen:
            continue
        action, tickers = classify_alert(text)
        if not action or not tickers:
            continue
        seen.add(url)
        out.append(dict(service=service, url=url, date=f"{m.group(2)}-{m.group(3)}-{m.group(4)}",
                        title=text, action=action, ticker=tickers[0]))
    return out


# ---------------------------------------------------------------- fetching

def read_cookie(path):
    """A Cookie header copied from the browser ('a=1; b=2'), optionally prefixed 'Cookie:'; # lines ignored."""
    with open(path) as f:
        lines = [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    c = " ".join(lines)
    return re.sub(r"^cookie:\s*", "", c, flags=re.I).strip()


def fetch(url, cookie, timeout=30):
    req = urllib.request.Request(url, headers={"Cookie": cookie, "User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        final, body = r.geturl(), r.read().decode("utf-8", "replace")
    if "ipa-login" in final or 'ipa_action=logout' not in body:
        raise LoginExpired(f"InvestorPlace sent the login page for {url} — the saved cookie has expired")
    return body


def fetch_all(cookie, fetcher=fetch):
    """{service: (portfolio_html, alerts_html)} for all four services. Raises LoginExpired on the first failure."""
    out = {}
    for svc in SERVICES:
        port = fetcher(f"{BASE}/{svc}/portfolio/", cookie)
        alerts = fetcher(f"{BASE}/{svc}/category/issues-alerts/alert/", cookie)
        out[svc] = (port, alerts)
    return out


# ---------------------------------------------------------------- store + diff

def store(con, service, picks, alerts, snapshot_date=None):
    """Save today's snapshot for one service (replacing any earlier one today) and new alerts."""
    d = snapshot_date or date.today().isoformat()
    con.execute("DELETE FROM nl_picks WHERE snapshot=? AND service=?", (d, service))
    for p in picks:
        con.execute("""INSERT OR REPLACE INTO nl_picks (snapshot, service, section, ticker, company, grade, buy_date,
                       buy_price, recent_price, buy_below, gain_pct, tags, notes, extra, tradable)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (d, service, p["section"], p["ticker"], p["company"], p["grade"], p["buy_date"], p["buy_price"],
                     p["recent_price"], p["buy_below"], p["gain_pct"], json.dumps(p["tags"]), p["notes"],
                     json.dumps(p["extra"]), int(p["tradable"])))
    for a in alerts:
        con.execute("INSERT OR IGNORE INTO nl_alerts (url, service, date, ticker, action, title, first_seen) VALUES (?,?,?,?,?,?,?)",
                    (a["url"], service, a["date"], a["ticker"], a["action"], a["title"], d))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('newsletters_loaded', ?)", (datetime.now().strftime("%Y-%m-%d %H:%M"),))
    con.commit()


def _snapshot(con, service, d):
    return {r["ticker"]: dict(r, tags=json.loads(r["tags"]), extra=json.loads(r["extra"] or "{}"))
            for r in con.execute("SELECT * FROM nl_picks WHERE service=? AND snapshot=? AND tradable=1", (service, d))}


def changes(con, service):
    """What changed between this service's two most recent snapshots: [{kind, ticker, detail}]."""
    snaps = [r[0] for r in con.execute("SELECT DISTINCT snapshot FROM nl_picks WHERE service=? ORDER BY snapshot DESC LIMIT 2", (service,))]
    if len(snaps) < 2:
        return []
    cur, prev = _snapshot(con, service, snaps[0]), _snapshot(con, service, snaps[1])
    out = []
    for t in cur.keys() - prev.keys():
        out.append(dict(kind="added", ticker=t, detail=f"added to {cur[t]['section']}", since=snaps[1]))
    for t in prev.keys() - cur.keys():
        out.append(dict(kind="dropped", ticker=t, detail=f"removed from {prev[t]['section']}", since=snaps[1]))
    for t in cur.keys() & prev.keys():
        new_tags = set(cur[t]["tags"]) - set(prev[t]["tags"])
        for tag in sorted(new_tags):
            out.append(dict(kind=tag.split(":")[0], ticker=t, detail=f"now tagged {_tag_label(tag)}", since=snaps[1]))
        a, b = prev[t]["buy_below"], cur[t]["buy_below"]
        if a != b and a is not None and b is not None:
            out.append(dict(kind="buy_below", ticker=t, detail=f"Buy Below {_usd(a)} → {_usd(b)}", since=snaps[1]))
    return sorted(out, key=lambda c: (c["kind"], c["ticker"]))


def _usd(x):
    return f"${x:,.2f}"


def _tag_label(tag):
    return {"sell": "SELL", "hold": "HOLD", "new": "NEW", "top": "TOP"}.get(tag) or tag.replace("sell_partial:", "") + " SELL"


def latest_picks(con):
    """Each service's most recent snapshot, tradable picks only: {ticker: [pick, ...]} across services."""
    out = {}
    for svc, d in con.execute("SELECT service, MAX(snapshot) FROM nl_picks GROUP BY service"):
        for p in _snapshot(con, svc, d).values():
            out.setdefault(p["ticker"], []).append(p)
    return out


def review(con, alert_days=30, today=None):
    """Cross-reference the newsletters against Dad's positions. Returns the rung sheet's newsletter section:

      sells      — stocks Dad holds that a newsletter now says to sell (tag, alert, or dropped from the portfolio)
      new_picks  — picks Dad doesn't hold that are new (tag, alert or newly added), and whether they're under Buy Below
      changes    — everything that changed since the previous snapshot, per service
      stale      — when the newsletter data was last refreshed, if it's more than 3 days old
    """
    today = today or date.today()
    held = {}
    for r in con.execute("SELECT account, ticker, style FROM positions"):
        held.setdefault(r["ticker"], []).append(f'{r["account"]}{" (hold)" if r["style"] == "hold" else ""}')
    picks = latest_picks(con)
    px = {r["ticker"]: r["close"] for r in con.execute(
        "SELECT p.ticker, p.close FROM prices p JOIN (SELECT ticker, MAX(date) d FROM prices GROUP BY ticker) m "
        "ON m.ticker = p.ticker AND m.d = p.date")}
    cutoff = date.fromordinal(today.toordinal() - alert_days).isoformat()
    alerts = [dict(r) for r in con.execute("SELECT * FROM nl_alerts WHERE date >= ? ORDER BY date DESC", (cutoff,))]
    chg = {svc: changes(con, svc) for svc in SERVICES}

    sells, new_picks = {}, {}
    for t, ps in picks.items():
        for p in ps:
            sell_tags = [x for x in p["tags"] if x.startswith("sell")]
            if sell_tags and t in held:
                sells.setdefault(t, []).append(f'{SERVICES[p["service"]]}: {_tag_label(sell_tags[0])}')
    for a in alerts:
        if a["action"].startswith("sell") and a["ticker"] in held:
            sells.setdefault(a["ticker"], []).append(f'{SERVICES[a["service"]]} alert {a["date"]}: “{a["title"]}”')
    for svc, cs in chg.items():
        for c in cs:
            if c["kind"] == "dropped" and c["ticker"] in held:
                sells.setdefault(c["ticker"], []).append(f'{SERVICES[svc]}: {c["detail"]} since {c["since"]}')

    def add_new(t, why):
        if t in held or t not in picks:
            return
        bb = [p["buy_below"] for p in picks[t] if p["buy_below"]]
        price = px.get(t) or next((p["recent_price"] for p in picks[t] if p["recent_price"]), None)
        entry = new_picks.setdefault(t, dict(ticker=t, company=picks[t][0]["company"], why=[], price=price,
                                             buy_below=min(bb) if bb else None,
                                             services=sorted({SERVICES[p["service"]] for p in picks[t]})))
        if why not in entry["why"]:
            entry["why"].append(why)

    for t, ps in picks.items():
        for p in ps:
            if "new" in p["tags"]:
                add_new(t, f'{SERVICES[p["service"]]}: NEW')
            if "top" in p["tags"]:
                add_new(t, f'{SERVICES[p["service"]]}: TOP')
    for svc, cs in chg.items():
        for c in cs:
            if c["kind"] == "added":
                add_new(c["ticker"], f'{SERVICES[svc]}: {c["detail"]}')
    for a in alerts:
        if a["action"] == "buy":
            add_new(a["ticker"], f'{SERVICES[a["service"]]} alert {a["date"]}')
    for e in new_picks.values():
        e["under_buy_below"] = e["price"] is not None and e["buy_below"] is not None and e["price"] <= e["buy_below"]

    loaded = con.execute("SELECT value FROM meta WHERE key='newsletters_loaded'").fetchone()
    loaded = loaded[0] if loaded else None
    stale = None
    if loaded and (today - date.fromisoformat(loaded[:10])).days > 3:
        stale = loaded
    err = con.execute("SELECT value FROM meta WHERE key='newsletters_error'").fetchone()
    return dict(loaded=loaded, stale=stale, error=err[0] if err else None,
                sells=[dict(ticker=t, held_in=held[t], reasons=r) for t, r in sorted(sells.items())],
                new_picks=sorted(new_picks.values(), key=lambda e: (not e["under_buy_below"], e["ticker"])),
                changes={SERVICES[s]: c for s, c in chg.items() if c},
                alerts=alerts)


def read_dir(path):
    """Saved pages, for testing or manual runs: <service>-portfolio*.html and <service>-alert*.html."""
    import glob, os
    out = {}
    for svc in SERVICES:
        def first(kind):
            files = sorted(glob.glob(os.path.join(path, f"{svc}-{kind}*.html")))
            return open(files[0], encoding="utf-8").read() if files else None
        port, alerts = first("portfolio"), first("alert")
        if port or alerts:
            out[svc] = (port, alerts)
    return out
