"""Newsletter ingest. Fixtures copy the structure of InvestorPlace's pages (bucket heading, one table per bucket,
status tags inside the symbol cell, alert posts under /<service>/YYYY/MM/DD/) with made-up numbers."""
import io, json, os
from datetime import date
import pytest
from trader import newsletters as nl
from trader.db import connect

GROWTH_DAY1 = """
<main><h1>Portfolio</h1>
<h2>Conservative Stocks (60%)</h2>
<table><thead><tr><th>Symbol</th><th>Company Name</th><th>Industry</th><th>Total Grade</th><th>Buy Date</th>
<th>Buy Price</th><th>Gain w/ Divs</th><th>Recent Price</th><th>Buy Below</th></tr></thead><tbody>
<tr><td><a href="/x/aaa">AAA</a></td><td>Alpha Corp</td><td>Software</td><td>A</td><td>01/05/26</td><td>$10.00</td><td>20.00%</td><td>$12.00</td><td>$15.00</td></tr>
<tr><td><a href="/x/bbb">BBB</a><br><span class="tag">SELL</span></td><td>Beta Inc</td><td>Mining</td><td>C</td><td>02/05/25</td><td>$50.00</td><td>-10.00%</td><td>$45.00</td><td>$60.00</td></tr>
<tr><td><a>CCC</a><span>1/3 SELL</span></td><td>Gamma Ltd</td><td>Energy</td><td>B</td><td>03/05/24</td><td>$20.00</td><td>300.00%</td><td>$80.00</td><td>$90.00</td></tr>
<tr><td><a>DDD</a><span>TOP 5</span></td><td>Delta Co</td><td>Oil &amp; Gas</td><td>A</td><td>06/23/26</td><td>$1,200.00</td><td>5.00%</td><td>$1,260.50</td><td>$1,411.00</td></tr>
</tbody></table>
<h2>Aggressive, Powerful, Volatile Stocks (10%)</h2>
<table><thead><tr><th>Symbol</th><th>Company Name</th><th>Industry</th><th>Total Grade</th><th>Buy Date</th>
<th>Buy Price</th><th>Gain w/ Divs</th><th>Recent Price</th><th>Buy Below</th></tr></thead><tbody>
<tr><td>EEE</td><td>Epsilon</td><td>Chips</td><td>B</td><td>05/22/26</td><td>$40.00</td><td>0%</td><td>$38.00</td><td>$55.00</td></tr>
</tbody></table></main>"""

GROWTH_DAY2 = (GROWTH_DAY1
               .replace('<tr><td>EEE</td><td>Epsilon</td><td>Chips</td><td>B</td><td>05/22/26</td><td>$40.00</td><td>0%</td><td>$38.00</td><td>$55.00</td></tr>',
                        '<tr><td>EEE<span>SELL</span></td><td>Epsilon</td><td>Chips</td><td>B</td><td>05/22/26</td><td>$40.00</td><td>0%</td><td>$38.00</td><td>$50.00</td></tr>'
                        '<tr><td>FFF<span>NEW</span></td><td>Phi Corp</td><td>Chips</td><td>A</td><td>11/14/26</td><td>$30.00</td><td>0%</td><td>$29.00</td><td>$33.00</td></tr>')
               .replace('<tr><td><a>CCC</a><span>1/3 SELL</span></td><td>Gamma Ltd</td><td>Energy</td><td>B</td><td>03/05/24</td><td>$20.00</td><td>300.00%</td><td>$80.00</td><td>$90.00</td></tr>', ''))

EARLY = """
<h2>AI Builders</h2>
<table><thead><tr><th>Ticker</th><th>Company Name</th><th>Buy Date</th><th>Buy Price</th><th>Recent Price</th>
<th>Gain w/ Divs</th><th>Buy Below</th><th>Notes</th></tr></thead><tbody>
<tr><td>GGG<br>HOLD</td><td>Gee Whiz</td><td>02/23/24</td><td>$13.74</td><td>$66.27</td><td>247.38%</td><td>$170.00</td><td>Stop Loss: $10.00 <a>Latest Update</a></td></tr>
<tr><td>HHH</td><td>Aitch</td><td>11/01/23</td><td>$50.52</td><td>$200.63</td><td>281.00%</td><td>$350.00</td><td>1/2 position. Latest Update</td></tr>
<tr><td>III</td><td>Eye Co</td><td>01/16/19</td><td>$35.40</td><td>$51.14</td><td>44.45%</td><td>N/A</td><td>Latest Update</td></tr>
</tbody></table>
<h2>Space Stocks</h2>
<table><thead><tr><th>Ticker</th><th>Company Name</th><th>Buy Date</th><th>Buy Price</th><th>Recent Price</th>
<th>Gain w/ Divs</th><th>Buy Below</th><th>Notes</th></tr></thead><tbody>
<tr><td>JJJ<br>TOP BUY</td><td>Jay Space</td><td>08/18/21</td><td>$8.54</td><td>$39.48</td><td>334.49%</td><td>$80.00</td><td>Buy on all dips. Latest Update</td></tr>
</tbody></table>
<h2>LEAPS</h2>
<table><thead><tr><th>Ticker</th><th>Company Name</th><th>Buy Date</th><th>Buy Price</th><th>Recent Price</th>
<th>Gain w/ Divs</th><th>Buy Below</th><th>Notes</th></tr></thead><tbody>
<tr><td>KTOS270115C00070000</td><td>KTOS 15 Jan 27 $70 Call</td><td>11/25/25</td><td>$24.40</td><td>$0.30</td><td>35.04%</td><td>$23.00</td><td></td></tr>
</tbody></table>
<h2>Core Portfolio</h2>
<table><tr><th>Ticker</th><th>Company Name</th><th>Buy Date</th><th>Buy Price</th><th>Recent Price</th><th>Gain w/ Divs</th><th>Buy Below</th><th>Notes</th></tr>
<tr><td>AAVE/USD</td><td>Aave</td><td>12/17/20</td><td>$84.60</td><td>$126.33</td><td>49.32%</td><td>$160.00</td><td></td></tr>
</table>"""

ALERTS = """
<div><span>ALERT Oct 6, 2026</span><a href="/growthinvestor/2026/10/06/20261006-sell-alert/">Sell Beta Inc (BBB)</a>
<a href="/growthinvestor/stock-report/bbb/">Read more about BBB</a>
<a href="https://investorplace.com/growthinvestor/2026/11/02/sell-third/">Sell 1/3 of Gamma Ltd (CCC)</a>
<a href="/growthinvestor/2026/11/10/buy-alert/">Buy Phi Corp (FFF)</a>
<a href="/growthinvestor/2026/10/29/20261029-podcast/">Why Google’s Pullback (GOOGL) Doesn’t Worry Me</a>
<a href="/earlystageinvestor/2026/11/03/sell-x/">Sell Gee Whiz (GGG)</a>
<a href="/growthinvestor/2026/10/06/20261006-sell-alert/">Sell Beta Inc (BBB)</a></div>"""


# ---------------------------------------------------------------- parsing

def test_portfolio_sections_tags_and_numbers():
    picks = {p["ticker"]: p for p in nl.parse_portfolio(GROWTH_DAY1, "growthinvestor")}
    assert set(picks) == {"AAA", "BBB", "CCC", "DDD", "EEE"}
    assert picks["AAA"]["section"] == "Conservative Stocks" and picks["EEE"]["section"] == "Aggressive, Powerful, Volatile Stocks"
    assert picks["AAA"]["tags"] == [] and picks["BBB"]["tags"] == ["sell"]
    assert picks["CCC"]["tags"] == ["sell_partial:1/3"] and picks["DDD"]["tags"] == ["top"]
    d = picks["DDD"]
    assert (d["buy_price"], d["recent_price"], d["buy_below"], d["grade"], d["buy_date"]) == (1200.0, 1260.5, 1411.0, "A", "2026-06-23")
    assert d["company"] == "Delta Co" and d["tradable"]


def test_notes_buy_below_na_and_untradable_rows():
    picks = {p["ticker"]: p for p in nl.parse_portfolio(EARLY, "earlystageinvestor")}
    assert picks["GGG"]["tags"] == ["hold"] and picks["GGG"]["extra"] == {"stop_loss": 10.0}
    assert picks["HHH"]["extra"] == {"position": "1/2"} and picks["HHH"]["notes"] == "1/2 position"
    assert picks["III"]["buy_below"] is None                       # N/A = no new buys
    assert picks["JJJ"]["tags"] == ["top"] and picks["JJJ"]["extra"] == {"buy_dips": True}
    assert not picks["KTOS270115C00070000"]["tradable"] and picks["KTOS270115C00070000"]["skip_reason"] == "option contract"
    assert not picks["AAVE/USD"]["tradable"]
    assert picks["AAVE/USD"]["section"] == "Core Portfolio"         # header row without <thead>


@pytest.mark.parametrize("cell,expected", [
    ("PWR\n1/3 SELL", ("PWR", ["sell_partial:1/3"])), ("ASTS TOP BUY", ("ASTS", ["top"])),
    ("SHEL NEW", ("SHEL", ["new"])), ("NVDA", ("NVDA", [])), ("", (None, [])),
])
def test_split_symbol(cell, expected):
    assert nl.split_symbol(cell) == expected


def test_alerts_classified_deduped_and_scoped_to_service():
    al = nl.parse_alerts(ALERTS, "growthinvestor")
    assert [(a["ticker"], a["action"], a["date"]) for a in al] == [
        ("BBB", "sell", "2026-10-06"), ("CCC", "sell_partial:1/3", "2026-11-02"), ("FFF", "buy", "2026-11-10")]
    assert al[0]["url"] == "https://investorplace.com/growthinvestor/2026/10/06/20261006-sell-alert/"
    assert [a["ticker"] for a in nl.parse_alerts(ALERTS, "earlystageinvestor")] == ["GGG"]


@pytest.mark.parametrize("title,expected", [
    ("Sell MasTec, Inc. (MTZ)", ("sell", ["MTZ"])), ("Sell Half of Quanta (PWR)", ("sell_partial:1/2", ["PWR"])),
    ("Take Some Profits in Micron (MU)", ("sell_partial", ["MU"])), ("Weekly Update: October 23, 2026", (None, [])),
    ("Raise Stop Loss on Vertiv (VRT)", ("stop_loss", ["VRT"])),
])
def test_classify_alert(title, expected):
    assert nl.classify_alert(title) == expected


# ---------------------------------------------------------------- store, diff, review

@pytest.fixture
def con(tmp_path):
    c = connect(str(tmp_path / "t.db"))
    c.executemany("INSERT INTO positions (account, ticker, shares, basis, band, style) VALUES (?,?,?,?,?,?)",
                  [("Randol IRA", "BBB", 100, 5000, 200, "system"), ("June IRA", "EEE", 120, 5000, 200, "system"),
                   ("Randol IRA", "GGG", 70, 5000, 200, "hold")])
    c.execute("INSERT INTO prices VALUES ('FFF', '2026-11-14', 31.5, 'yahoo')")
    c.commit()
    return c


def test_changes_between_snapshots(con):
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY1, "growthinvestor"), [], "2026-11-13")
    assert nl.changes(con, "growthinvestor") == []                  # one snapshot: nothing to compare
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY2, "growthinvestor"), [], "2026-11-14")
    got = {(c["kind"], c["ticker"]): c["detail"] for c in nl.changes(con, "growthinvestor")}
    assert got == {("added", "FFF"): "added to Aggressive, Powerful, Volatile Stocks",
                   ("dropped", "CCC"): "removed from Conservative Stocks",
                   ("sell", "EEE"): "now tagged SELL", ("buy_below", "EEE"): "Buy Below $55.00 → $50.00"}


def test_restoring_same_day_replaces_snapshot(con):
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY1, "growthinvestor"), [], "2026-11-14")
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY2, "growthinvestor"), [], "2026-11-14")
    assert con.execute("SELECT COUNT(*) FROM nl_picks WHERE ticker='CCC'").fetchone()[0] == 0


def test_review_cross_references_dads_positions(con):
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY1, "growthinvestor"), [], "2026-11-13")
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY2, "growthinvestor"),
             nl.parse_alerts(ALERTS, "growthinvestor"), "2026-11-14")
    nl.store(con, "earlystageinvestor", nl.parse_portfolio(EARLY, "earlystageinvestor"),
             nl.parse_alerts(ALERTS, "earlystageinvestor"), "2026-11-14")
    r = nl.review(con, today=date(2026, 11, 14), alert_days=45)
    sells = {s["ticker"]: s for s in r["sells"]}
    assert set(sells) == {"BBB", "EEE", "GGG"}                      # held + tagged/alerted SELL
    assert sells["EEE"]["held_in"] == ["June IRA"]
    assert any("alert 2026-10-06" in x for x in sells["BBB"]["reasons"])
    assert sells["GGG"]["held_in"] == ["Randol IRA (hold)"]
    new = {e["ticker"]: e for e in r["new_picks"]}
    assert "BBB" not in new and "AAA" not in new                    # held, or nothing new about it
    f = new["FFF"]
    assert f["under_buy_below"] and f["price"] == 31.5 and f["buy_below"] == 33.0
    assert any("NEW" in w for w in f["why"]) and any("alert" in w for w in f["why"])
    assert new["DDD"]["under_buy_below"] and new["JJJ"]["services"] == ["Early Stage Investor"]
    assert "AAVE/USD" not in new and "KTOS270115C00070000" not in new
    flags = [e["under_buy_below"] for e in r["new_picks"]]
    assert flags == sorted(flags, reverse=True)                     # buyable picks listed first
    assert "BBB" not in {a["ticker"] for a in nl.review(con, today=date(2026, 11, 14))["alerts"]}  # Oct 6: past 30 days
    assert r["stale"] is None and "Growth Investor" in r["changes"]


def test_review_flags_stale_data(con):
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY1, "growthinvestor"), [], "2026-11-01")
    con.execute("UPDATE meta SET value='2026-11-01 08:30' WHERE key='newsletters_loaded'")
    assert nl.review(con, today=date(2026, 11, 14))["stale"] == "2026-11-01 08:30"


# ---------------------------------------------------------------- fetching

class _Resp(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body.encode()); self._url = url
    def geturl(self):
        return self._url
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def test_fetch_detects_expired_login(monkeypatch):
    sent = {}
    def fake(req, timeout):
        sent["cookie"] = req.get_header("Cookie")
        return _Resp("<form>Sign in</form>", "https://investorplace.com/growthinvestor/ipa-login/?ipa_from=x")
    monkeypatch.setattr(nl.urllib.request, "urlopen", fake)
    with pytest.raises(nl.LoginExpired):
        nl.fetch("https://investorplace.com/growthinvestor/portfolio/", "sess=abc")
    assert sent["cookie"] == "sess=abc"


def test_fetch_returns_signed_in_page(monkeypatch):
    page = '<a href="/ipa-login/?ipa_action=logout">Log out</a>' + GROWTH_DAY1
    monkeypatch.setattr(nl.urllib.request, "urlopen", lambda req, timeout: _Resp(page, req.full_url))
    assert "AAA" in nl.fetch("https://investorplace.com/growthinvestor/portfolio/", "sess=abc")


def test_read_cookie_accepts_copied_header(tmp_path):
    f = tmp_path / "c"
    f.write_text("# from Chrome devtools, Nov 15\nCookie: a=1; b=2\n")
    assert nl.read_cookie(str(f)) == "a=1; b=2"


def test_cli_reads_saved_pages(tmp_path, monkeypatch, capsys):
    from trader.cli import main
    d = tmp_path / "pages"; d.mkdir()
    (d / "growthinvestor-portfolio.html").write_text(GROWTH_DAY1)
    (d / "growthinvestor-alerts.html").write_text(ALERTS)
    (d / "earlystageinvestor-portfolio.html").write_text(EARLY)
    monkeypatch.chdir(tmp_path)
    main(["--db", str(tmp_path / "t.db"), "newsletters", "--dir", str(d)])
    out = capsys.readouterr().out
    assert "Growth Investor: 5 picks (0 not tradable), 3 alerts" in out
    assert "Early Stage Investor: 6 picks (2 not tradable), 0 alerts" in out


# ---------------------------------------------------------------- rung sheet + chat

def _loaded(con):
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY1, "growthinvestor"), [], "2026-11-13")
    nl.store(con, "growthinvestor", nl.parse_portfolio(GROWTH_DAY2, "growthinvestor"),
             nl.parse_alerts(ALERTS, "growthinvestor"), "2026-11-14")


def test_rung_sheet_shows_newsletter_section(con, tmp_path):
    from trader import report
    db = str(tmp_path / "t.db")
    assert report.newsletter_review(db) is None                     # nothing loaded: no section
    assert "Newsletters" not in report.render_html([], "2026-11-14")
    _loaded(con)
    page = report.render_html([], "2026-11-14", newsletters=report.newsletter_review(db))
    assert "Sell signals on stocks Dad holds" in page and "Under Buy Below" in page
    assert "EEE" in page and "FFF" in page and "What changed since the last refresh" in page


def test_rung_sheet_warns_when_cookie_expired(con, tmp_path):
    from trader import report
    _loaded(con)
    con.execute("INSERT OR REPLACE INTO meta VALUES ('newsletters_error', '2026-11-15: login expired')"); con.commit()
    page = report.render_html([], "2026-11-15", newsletters=report.newsletter_review(str(tmp_path / "t.db")))
    assert 'class="warn"' in page and "login expired" in page


def test_chat_context_includes_newsletters(con, tmp_path):
    from trader.chat import newsletter_context
    db = str(tmp_path / "t.db")
    _loaded(con)
    text = "\n".join(newsletter_context(db))
    assert "EEE (held in June IRA)" in text and "FFF Phi Corp" in text
