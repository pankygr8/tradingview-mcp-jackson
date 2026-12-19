"""
backtest.py — run Market Lab's swing tests on one universe and summarise them.

  run_trades   every strategy x exit on every stock (multiprocessing where the OS allows fork)
  leaderboard  per strategy: best exit, trades, win %, net % and R per trade after costs, excess over the
               equal-weight universe for the same days, in-sample vs out-of-sample, every year
  system       Market Lab's traded system (VCP break, 3R or 40 days, Nifty above its 200-day average, 10 slots of
               10%, strongest vs Nifty first) as a Rs 10 lakh portfolio, against Nifty 50 and the equal-weight universe
  profile      which kinds of stocks the system's trades worked best in (sector, liquidity, base width, strength)

Ported from heysanjeevv/market-lab lab/swing.py, swing_pf.py, swing_an.py, swing_live.py (MIT).
"""

from __future__ import annotations

import multiprocessing as mp

import numpy as np
import pandas as pd

from . import strategies as S

_W: dict = {}


def _work(sym):
    try:
        return S.run_symbol(sym, _W["frames"][sym], _W["nifty"], _W["cost"], _W["start"])
    except Exception as e:
        print(f"backtest: {sym} error {e}", flush=True)
        return []


def run_trades(frames: dict, nifty: pd.DataFrame, cost: float, start: str, procs: int | None = None) -> pd.DataFrame:
    _W.update(frames=frames, nifty=S.nifty_table(nifty), cost=cost, start=start)
    syms = sorted(frames)
    out = []
    if "fork" in mp.get_all_start_methods() and len(syms) > 20:
        with mp.get_context("fork").Pool(procs or max(1, mp.cpu_count())) as pool:
            for rows in pool.imap_unordered(_work, syms, chunksize=4):
                out.extend(rows)
    else:                                   # Windows: one process (slower, same result)
        for s in syms:
            out.extend(_work(s))
    t = pd.DataFrame(out, columns=S.COLS)
    t["d_in"] = pd.to_datetime(t.d_in)
    t["d_out"] = pd.to_datetime(t.d_out)
    return t


# ── equal-weight universe ────────────────────────────────────────────────────
def panels(frames: dict):
    O, C = {}, {}
    for s, d in frames.items():
        d = S.clean(d)
        O[s] = d.Open
        C[s] = d.Close
    return pd.DataFrame(O).sort_index(), pd.DataFrame(C).sort_index()


def ew_index(C: pd.DataFrame) -> pd.Series:
    r = C.pct_change(fill_method=None)
    r = r.where(r.abs() < 0.35)
    return (1 + r.mean(axis=1).fillna(0)).cumprod()


def leaderboard(t: pd.DataFrame, ew: pd.Series, oos_cut: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per (strategy, exit) over CLOSED trades, then the best exit per strategy by excess return."""
    t = t[~t.open].copy()
    e = pd.Series(ew.values, index=pd.to_datetime(ew.index))
    t["bench"] = (e.reindex(t.d_out, method="ffill").values /
                  e.reindex(t.d_in - pd.Timedelta(days=1), method="ffill").values - 1) * 100
    t["excess"] = t.gross - t.bench
    t["yr"] = t.d_in.dt.year
    c = pd.Timestamp(oos_cut)
    g = t.groupby(["strat", "exit"])
    out = pd.DataFrame({"n": g.size(), "win": g.net.apply(lambda x: (x > 0).mean() * 100), "net": g.net.mean(),
                        "R": g.R.mean(), "days": g.days.mean(), "excess": g.excess.mean(),
                        "IS": t[t.d_in < c].groupby(["strat", "exit"]).net.mean(),
                        "OOS": t[t.d_in >= c].groupby(["strat", "exit"]).net.mean(),
                        "OOS_exc": t[t.d_in >= c].groupby(["strat", "exit"]).excess.mean(),
                        "OOS_n": t[t.d_in >= c].groupby(["strat", "exit"]).size()})
    se = g.net.std() / np.sqrt(g.size())
    out["t"] = out.net / se
    yrs = t.groupby(["strat", "exit", "yr"]).net.mean().unstack()
    out["yrs_pos"] = (yrs > 0).sum(axis=1)
    out["yrs_n"] = yrs.notna().sum(axis=1)
    out = out.join(yrs.rename(columns=lambda y: f"y{y}")).reset_index()
    out = out[out.n >= 30]
    best = out.sort_values("excess", ascending=False).groupby("strat", as_index=False).head(1)
    best["works"] = (best.excess >= 0.25) & (best.OOS_exc > 0) & (best.net > 0)
    return out, best.sort_values(["works", "excess"], ascending=[False, False])


# ── the traded system as a portfolio ─────────────────────────────────────────
def simulate(trades, O, C, cost, k=10, capital=1_000_000, start=None):
    """Signals taken in order of relative strength when a slot is free; marked to market on closes; costs on
    every round trip. Trades still running on the last day stay in the portfolio at the last close."""
    t = trades.sort_values(["d_in", "rs63"], ascending=[True, False])
    if start is not None:
        t = t[t.d_in >= pd.Timestamp(start)]
    by_day = {d: g for d, g in t.groupby("d_in")}
    dates = [d for d in C.index if start is None or d >= pd.Timestamp(start)]
    cash, pos, eq, log = capital, {}, [], []
    for d in dates:
        for sym in [s for s, p in pos.items() if p["d_out"] <= d and not p["open"]]:
            p = pos.pop(sym)
            px = p["entry"] * (1 + p["gross"] / 100)
            cash += p["sh"] * px - p["sh"] * p["entry"] * cost
            log.append({**p, "pnl": p["sh"] * (px - p["entry"]) - p["sh"] * p["entry"] * cost})
        if d in by_day:
            value = cash + sum(p["sh"] * (C.at[d, s] if np.isfinite(C.at[d, s]) else p["entry"]) for s, p in pos.items())
            for _, r in by_day[d].iterrows():
                if len(pos) >= k or r.sym in pos:
                    continue
                e = O.at[d, r.sym] if r.sym in O.columns else np.nan
                if not np.isfinite(e) or e <= 0:
                    continue
                sh = int(min(value / k, cash) // e)
                if sh <= 0:
                    continue
                cash -= sh * e
                pos[r.sym] = {"sym": r.sym, "sh": sh, "entry": e, "d_in": d, "d_out": r.d_out, "gross": r.gross,
                              "open": bool(r.open), "rs63": r.rs63}
        eq.append((d, cash + sum(p["sh"] * (C.at[d, s] if np.isfinite(C.at[d, s]) else p["entry"]) for s, p in pos.items())))
    return pd.Series(dict(eq)), pd.DataFrame(log), pos


def metrics(e: pd.Series) -> dict:
    e = e.dropna()
    if len(e) < 30:
        return {}
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    r = e.pct_change().dropna()
    by_year = e.groupby(e.index.year).agg(["first", "last"])
    prev = None
    years = {}
    for y, v in by_year.iterrows():                      # each year from the previous year's last close
        base = prev if prev is not None else v["first"]
        years[int(y)] = round((v["last"] / base - 1) * 100, 1)
        prev = v["last"]
    return {"cagr": round(((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, 1), "maxdd": round((e / e.cummax() - 1).min() * 100, 1),
            "sharpe": round(r.mean() / r.std() * np.sqrt(252), 2) if r.std() else 0.0,
            "total": round((e.iloc[-1] / e.iloc[0] - 1) * 100, 1), "years": years}


def system(t: pd.DataFrame, frames: dict, nifty: pd.DataFrame, cfg: dict) -> dict:
    O, C = panels({s: d for s, d in frames.items() if s != "NIFTY"})
    start = cfg["backtest_start"]
    cand = t[(t.strat == cfg["system_strategy"]) & (t.exit == cfg["system_exit"])]
    e, log, pos = simulate(cand[cand.mkt_up], O, C, cfg["cost_round_trip"], cfg["system_slots"], cfg["system_capital"], start)
    e_nf, log_nf, _ = simulate(cand, O, C, cfg["cost_round_trip"], cfg["system_slots"], cfg["system_capital"], start)
    n = nifty.Close[nifty.index >= pd.Timestamp(start)]
    ew = ew_index(C)
    ew = ew[ew.index >= pd.Timestamp(start)]
    curve = lambda x: [[d.strftime("%Y-%m-%d"), round(float(v / x.iloc[0] * 100), 2)] for d, v in x.dropna().items()]
    closed = log[~log.get("open", pd.Series(False, index=log.index)).astype(bool)] if len(log) else log
    return {"metrics": metrics(e), "nifty": metrics(n), "ew": metrics(ew), "nofilter": metrics(e_nf),
            "curve": curve(e), "curve_nifty": curve(n), "curve_ew": curve(ew),
            "trades": int(len(closed)), "win": round(float((closed.pnl > 0).mean() * 100), 1) if len(closed) else None,
            "holding": [{"sym": p["sym"], "entry": round(float(p["entry"]), 2), "d_in": p["d_in"].strftime("%Y-%m-%d"),
                         "sh": int(p["sh"])} for p in pos.values()]}


def profile(t: pd.DataFrame, cfg: dict, industries: dict) -> dict:
    v = t[(t.strat == cfg["system_strategy"]) & (t.exit == cfg["system_exit"]) & t.mkt_up & ~t.open].copy()
    if v.empty:
        return {}
    v["sector"] = v.sym.map(lambda x: industries.get(x) or "Other")
    v["liq"] = pd.cut(v.val_cr, [0, 10, 30, 100, 1e9], labels=["Turnover < ₹10 cr/day", "₹10–30 cr/day", "₹30–100 cr/day", "₹100 cr+/day"])
    v["base"] = pd.cut(v.risk, [0, 6, 9, 13, 100], labels=["Tight base (risk < 6%)", "Risk 6–9%", "Risk 9–13%", "Wide base (risk > 13%)"])
    v["rsb"] = pd.cut(v.rs63, [-999, 0, 15, 30, 999], labels=["Weaker than Nifty", "RS 0–15", "RS 15–30", "RS 30+ (leaders)"])
    out = {}
    for col, title, mn in (("sector", "Sector", 20), ("liq", "Liquidity", 30), ("base", "Base width", 30), ("rsb", "Strength vs Nifty (3 months)", 30)):
        g = v.groupby(col, observed=True).agg(n=("net", "size"), avg=("net", "mean"), win=("net", lambda x: (x > 0).mean() * 100))
        g = g[(g.n >= mn) & (g.index.astype(str) != "Other")].sort_values("avg", ascending=False)
        out[title] = [{"k": str(k), "n": int(r.n), "avg": round(float(r.avg), 2), "win": round(float(r.win), 1)} for k, r in g.iterrows()]
    s = v.groupby("sym").agg(n=("net", "size"), avg=("net", "mean"), tot=("net", "sum"), win=("net", lambda x: (x > 0).mean() * 100))
    s = s[s.n >= 4].sort_values("avg", ascending=False).head(25)
    out["best"] = [{"sym": k, "n": int(r.n), "avg": round(float(r.avg), 2), "tot": round(float(r.tot), 1),
                    "win": round(float(r.win), 1), "sector": industries.get(k, "")} for k, r in s.iterrows()]
    return out
