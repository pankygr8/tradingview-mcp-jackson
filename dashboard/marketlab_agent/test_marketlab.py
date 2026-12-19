"""
Offline tests for the Market Lab agent (no network): split adjustment, Dhan client parsing with simulated
answers, the Dhan -> cache update path, the universe fallback, the strategy engine on a synthetic breakout,
and that no signal uses a future bar.

    cd dashboard && MARKETLAB_STATE=/tmp/ml_test python -m pytest -q marketlab_agent/test_marketlab.py
"""

import json
import os
import tempfile

os.environ.setdefault("MARKETLAB_STATE", tempfile.mkdtemp(prefix="ml_test_"))

import numpy as np
import pandas as pd
import pytest

from marketlab_agent import data, dhan, strategies as S, universe


def _frame(close, start="2015-01-01", vol=1e6):
    idx = pd.bdate_range(start, periods=len(close))
    c = np.asarray(close, float)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": vol}, index=idx)


# ── split / bonus adjustment ─────────────────────────────────────────────────
def test_split_1_to_5_is_adjusted():
    c = list(np.linspace(1000, 1100, 50)) + list(np.linspace(220, 230, 50))   # 1:5 split overnight
    fr = _frame(c)
    fr.loc[fr.index[50]:, "Volume"] = 5e6                                         # five times the shares trade
    d, found = data.adjust_splits("X", fr)
    assert len(found) == 1 and found[0]["factor"] == 5.0
    assert abs(d.Close.iloc[49] / d.Close.iloc[50] - 1) < 0.05                    # continuous after adjustment
    assert d.Volume.iloc[0] == 5e6 and d.Volume.iloc[-1] == 5e6


def test_bonus_1_to_1_is_adjusted():
    c = list(np.linspace(800, 820, 30)) + list(np.linspace(411, 420, 30))
    fr = _frame(c)
    fr.loc[fr.index[30]:, "Volume"] = 2.1e6
    _, found = data.adjust_splits("X", fr)
    assert [f["factor"] for f in found] == [2.0]


def test_crash_near_a_split_ratio_is_not_adjusted():
    """-33% (looks like a 1:2 bonus by price) but the volume does not scale: a real move."""
    c = list(np.linspace(600, 615, 30)) + [410] + list(np.linspace(405, 400, 30))
    fr = _frame(c)
    fr.loc[fr.index[30], "Volume"] = 4e6                                          # one panic day, then normal
    _, found = data.adjust_splits("X", fr)
    assert found == []


def test_real_crash_is_not_adjusted():
    c = list(np.linspace(500, 520, 30)) + [360] + list(np.linspace(355, 340, 30))  # -31% day, not a split ratio
    _, found = data.adjust_splits("X", _frame(c))
    assert found == []


# ── Dhan client with simulated answers ───────────────────────────────────────
@pytest.fixture
def fake_dhan(monkeypatch):
    calls = []
    day = 86400

    def fake_req(url, body=None, headers=None, method=None, timeout=60):
        calls.append((url, body, headers))
        if url.startswith(dhan.AUTH):
            assert "dhanClientId=1100" in url and "pin=1234" in url and "totp=" in url
            return {"accessToken": "TOKEN"}
        assert headers["access-token"] == "TOKEN" and headers["client-id"] == "1100"
        if url.endswith("/charts/historical"):
            a = pd.Timestamp(body["fromDate"])
            z = min(pd.Timestamp(body["toDate"]), pd.Timestamp("2026-12-18"))
            ds = pd.bdate_range(a, z)
            ts = [int((d - pd.Timestamp("1970-01-01")).total_seconds()) - 19800 for d in ds]   # IST midnight
            base = 100.0 if body["exchangeSegment"] == "NSE_EQ" else 20000.0
            px = [base + (d - pd.Timestamp("2014-01-01")).days * 0.01 for d in ds]     # depends on the date only
            return {"open": px, "high": [p * 1.01 for p in px], "low": [p * 0.99 for p in px], "close": px,
                    "volume": [1000] * len(px), "timestamp": ts}
        if url.endswith("/marketfeed/ltp"):
            return {"data": {"NSE_EQ": {"2885": {"last_price": 1500.5}}, "IDX_I": {"13": {"last_price": 25700.1}}}, "status": "success"}
        raise AssertionError(url)

    monkeypatch.setattr(dhan, "_req", fake_req)
    monkeypatch.setattr(dhan.time, "sleep", lambda s: None)
    monkeypatch.setenv("DHAN_CLIENT_ID", "1100")
    monkeypatch.setenv("DHAN_PIN", "1234")
    monkeypatch.setenv("DHAN_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
    monkeypatch.setattr(dhan, "security_ids", lambda syms, log=print: {s: {"RELIANCE": 2885, "NIFTY": 13}[s] for s in syms if s in ("RELIANCE", "NIFTY")})
    return calls


def test_totp_is_six_digits():
    t = dhan.totp("JBSWY3DPEHPK3PXP")
    assert len(t) == 6 and t.isdigit()


def test_dhan_daily_and_ltp(fake_dhan):
    c = dhan.Client(log=lambda m: None)
    rows = c.daily(2885, "2014-01-01", "2026-12-18")
    assert rows[0][0] >= "2014-01-01" and rows[-1][0] == "2026-12-18"
    assert len(rows) == len({r[0] for r in rows})                                # no duplicate days across chunks
    hist = [b for u, b, _ in fake_dhan if u.endswith("/charts/historical")]
    assert all(b["exchangeSegment"] == "NSE_EQ" and b["instrument"] == "EQUITY" and b["dhanClientId"] == "1100" for b in hist)
    px = c.ltp({"RELIANCE": 2885, "NIFTY": 13})
    assert px == {"RELIANCE": 1500.5, "NIFTY": 25700.1}
    body = [b for u, b, _ in fake_dhan if u.endswith("/marketfeed/ltp")][0]
    assert body["NSE_EQ"] == [2885] and body["IDX_I"] == [13]


def test_update_uses_dhan_and_replaces_yahoo_seed(fake_dhan, monkeypatch):
    if os.path.isfile(data.CACHE):
        os.remove(data.CACHE)
    if os.path.isfile(data.ORIGIN):
        os.remove(data.ORIGIN)
    data.save({"RELIANCE": _frame(np.linspace(50, 60, 300), start="2014-01-01")})   # a Yahoo-style seed
    monkeypatch.setattr(data, "_yahoo", lambda syms, start, log=print: {})
    cfg = {"history_source": "auto", "history_start": "2014-01-01"}
    fr = data.update(["RELIANCE"], cfg, log=lambda m: None)
    assert set(fr) == {"RELIANCE", "NIFTY"}
    assert fr["RELIANCE"].Close.iloc[0] == pytest.approx(100.0, abs=0.05)                   # seed replaced by Dhan history
    assert data.source_info()["source"] == "dhan"
    n_before = len([1 for u, _, _ in fake_dhan if u.endswith("/charts/historical")])
    data.update(["RELIANCE"], cfg, log=lambda m: None)                             # second run: incremental only
    n_after = len([1 for u, _, _ in fake_dhan if u.endswith("/charts/historical")])
    assert n_after - n_before == 2                                                 # one short request per symbol


# ── universe fallback ────────────────────────────────────────────────────────
def test_universe_falls_back_to_snapshot(monkeypatch):
    monkeypatch.setattr(universe, "_get", lambda *a, **k: (_ for _ in ()).throw(OSError("blocked")))
    m = universe.refresh(log=lambda s: None)
    assert m["nifty500"]["source"] == "snapshot" and m["fno"]["source"] == "snapshot"
    L = universe.lists()
    assert len(L["nifty500"]) == 497 and len(L["fno"]) == 218                      # 500 minus 3 REITs


# ── strategy engine ──────────────────────────────────────────────────────────
def _nifty(n):
    return _frame(np.linspace(10000, 20000, n), start="2013-01-01")


def test_vcp_trade_on_synthetic_breakout():
    n = 700
    rng = np.random.default_rng(1)
    up = np.linspace(100, 300, 600) * (1 + rng.normal(0, 0.003, 600))
    base = 300 + rng.normal(0, 0.8, 40)                                             # tight 10-day bases near the high
    brk = np.linspace(310, 400, n - 640)
    c = np.concatenate([up, base, brk])
    d = _frame(c, start="2013-01-01")
    d.loc[d.index[640], "Volume"] = 5e6                                             # breakout day on volume
    nt = S.nifty_table(_nifty(n))
    rows = S.run_symbol("SYN", d, nt, 0.00341, "2014-01-01")
    t = pd.DataFrame(rows, columns=S.COLS)
    v = t[(t.strat == "VCP tightening break") & (t.exit == "rr3_40")]
    assert len(v) >= 1
    first = v.iloc[0]
    assert first.d_in == d.index[641]                                               # next day's open
    assert first.entry == pytest.approx(d.Open.iloc[641], abs=0.01)


def test_no_lookahead():
    """Signals and stops on day i must not change when later bars change."""
    rng = np.random.default_rng(7)
    c = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, 900)))
    d = _frame(c, start="2013-01-01")
    d["High"] = d.Close * (1 + rng.uniform(0, 0.02, 900))
    d["Low"] = d.Close * (1 - rng.uniform(0, 0.02, 900))
    d["Volume"] = rng.uniform(5e5, 3e6, 900)
    nt = S.nifty_table(_nifty(900))
    cut = 700
    f_full, f_cut = S.features(d, nt), S.features(d.iloc[:cut], nt)
    for name, (fn, _) in S.STRATS.items():
        s1, st1 = fn(f_full)
        s2, st2 = fn(f_cut)
        assert np.array_equal(np.asarray(s1)[:cut], np.asarray(s2)), name
        a, b = np.asarray(st1)[:cut], np.asarray(st2)
        m = np.isfinite(a) & np.isfinite(b)
        assert np.allclose(a[m], b[m]), name


# ── paper record ─────────────────────────────────────────────────────────────
def _cfg():
    return {"cost_round_trip": 0.00341, "system_slots": 2, "risk_per_trade_inr": 1000}


def _radar(date, sigs, up=True):
    return {"date": date, "mkt_up": up, "signals": [{"sym": s, "close": c, "stop": st, "risk_pct": 5.0, "rs63": 10.0} for s, c, st in sigs]}


def test_paper_target_one_trade_per_stock_and_slots():
    from marketlab_agent import paper
    p = paper._path("t1")
    if os.path.isfile(p):
        os.remove(p)
    idx = pd.bdate_range("2026-01-01", periods=6)
    a = pd.DataFrame({"Open": [100, 101, 104, 108, 120, 125], "High": [101, 103, 106, 112, 136, 126],
                      "Low": [99, 100, 103, 107, 118, 124], "Close": [100, 102, 105, 110, 125, 125], "Volume": 1e6}, index=idx)
    frames = {"A": a, "B": a.copy(), "C": a.copy()}
    d0 = idx[0].strftime("%Y-%m-%d")
    book, ev = paper.update("t1", _radar(d0, [("A", 100, 90), ("B", 100, 90), ("C", 100, 90)]), {k: v.iloc[:1] for k, v in frames.items()}, _cfg())
    assert [t["sym"] for t in book["trades"]] == ["A", "B"] and book["no_slot"] == 1      # 2 slots
    d1 = idx[1].strftime("%Y-%m-%d")
    book, ev = paper.update("t1", _radar(d1, [("A", 102, 95)]), {k: v.iloc[:2] for k, v in frames.items()}, _cfg())
    assert sum(t["sym"] == "A" for t in book["trades"]) == 1                              # no second A while holding A
    book, ev = paper.update("t1", _radar(idx[5].strftime("%Y-%m-%d"), []), frames, _cfg())
    t = [x for x in book["trades"] if x["sym"] == "A"][0]
    assert t["entry"] == 101 and t["target"] == 101 + 3 * 11 and t["status"] == "closed" and t["exit_reason"] == "target"
    assert t["last"] == pytest.approx(134) and t["exit_date"] == idx[4].strftime("%Y-%m-%d")   # 3R hit on the high of 136
    assert t["R"] == pytest.approx(3 - 0.00341 * 101 / 11, abs=0.01)                       # 3R minus costs


def test_paper_gap_under_stop_is_skipped_and_market_filter_blocks():
    from marketlab_agent import paper
    idx = pd.bdate_range("2026-02-02", periods=3)
    a = pd.DataFrame({"Open": [100, 85, 86], "High": [101, 87, 88], "Low": [99, 84, 85], "Close": [100, 86, 87], "Volume": 1e6}, index=idx)
    book, _ = paper.update("t2", _radar(idx[0].strftime("%Y-%m-%d"), [("A", 100, 90)]), {"A": a.iloc[:1]}, _cfg())
    book, ev = paper.update("t2", _radar(idx[2].strftime("%Y-%m-%d"), [("B", 87, 80)], up=False), {"A": a}, _cfg())
    assert book["trades"][0]["status"] == "skipped"                                       # opened at 85, under the 90 stop
    assert [t["sym"] for t in book["trades"]] == ["A"]                                     # market filter off: B not taken
