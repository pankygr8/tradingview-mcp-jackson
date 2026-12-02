"""
momentum.py — paper-tracked monthly momentum rotation on the Nifty 200.

Rule (backtest 2003-2026: +12-13 % a year over equal-weighting all 200, t ~ 3 in both halves):
  at the last close of each month, rank stocks above their 200-day average by the return from
  12 months ago to 1 month ago (skips the last month); hold the top 20, equal weight, bought at the
  next open and held until the next list is bought. Costs 0.26 % per round trip on names that change.

Forward-only: tracking starts with the list made at the latest month-end before the first run
(state/momentum.json). Every run recomputes the portfolio from that date from cached prices.

A list is "known" at the close of the last trading day of the month. If that day is the last
weekday of the month we know it that evening; if a holiday moved it earlier we only notice on the
next month's first close, and the entry is the open after that (no look-ahead either way).
"""

from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from . import config

STATE = os.path.join(config.STATE_DIR, "momentum.json")
HOLD = os.path.join(config.REPORT_DIR, "momentum_holdings.csv")
MONTHS = os.path.join(config.REPORT_DIR, "momentum_months.csv")
SUMMARY = os.path.join(config.REPORT_DIR, "momentum_summary.json")
TOP_N = 20
COST_RT = 0.0026


def _is_last_weekday(d: pd.Timestamp) -> bool:
    nxt = d + pd.offsets.BDay(1)
    return nxt.month != d.month


def _frames(daily: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    syms = [s for s in daily if not s.startswith("^")]
    C = pd.DataFrame({s: daily[s]["Close"] for s in syms}).sort_index()
    O = pd.DataFrame({s: daily[s]["Open"] for s in syms}).reindex(C.index)
    return C, O


def _rank(C: pd.DataFrame, m: pd.Timestamp) -> pd.DataFrame:
    """Top-N table at month-end m using only closes up to m."""
    rows = []
    for s in C.columns:
        c = C[s].loc[:m].dropna()
        if len(c) < 253 or c.index[-1] != m:
            continue
        sma200 = c.iloc[-200:].mean()
        if c.iloc[-1] <= sma200:
            continue
        mom = c.iloc[-22] / c.iloc[-253] - 1
        rows.append({"sym": s, "mom_12_1": mom, "close": c.iloc[-1], "above_200dma_pct": (c.iloc[-1] / sma200 - 1) * 100})
    t = pd.DataFrame(rows)
    if t.empty:
        return t
    t = t.sort_values("mom_12_1", ascending=False).head(TOP_N).reset_index(drop=True)
    t.insert(0, "rank", np.arange(1, len(t) + 1))
    return t


def _month_ends(idx: pd.DatetimeIndex) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """(month-end date, date the list is known) for every complete month in the data."""
    s = pd.Series(idx, index=idx)
    last = s.groupby(idx.to_period("M")).max()
    out = []
    for m in last:
        if m == idx[-1]:
            if _is_last_weekday(m):
                out.append((m, m))            # tonight's close is the month-end
            continue
        known = m if _is_last_weekday(m) else idx[idx.get_loc(m) + 1]
        out.append((m, known))
    return out


def update(daily: dict, cfg: dict, log=print) -> dict:
    bench = daily.get(cfg.get("benchmark", "^NSEI"))
    C, O = _frames(daily)
    if C.empty:
        return {}
    idx = C.index
    ends = _month_ends(idx)
    st = {}
    if os.path.isfile(STATE):
        with open(STATE) as f:
            st = json.load(f)
    if "start" not in st:
        if not ends:
            return {}
        st["start"] = str(ends[-1][0].date())          # latest month-end before the first run
        st.setdefault("sent", [])
        with open(STATE, "w") as f:
            json.dump(st, f)
    start = pd.Timestamp(st["start"])
    ends = [(m, k) for m, k in ends if m >= start]

    lists, months, prev = [], [], None
    for i, (m, known) in enumerate(ends):
        k = idx.get_loc(known)
        entry_d = idx[k + 1] if k + 1 < len(idx) else None   # None = buy at the next open (pending)
        tab = _rank(C, m)
        if tab.empty:
            continue
        names = list(tab.sym)
        new = [s for s in names if prev is None or s not in prev]
        out = [s for s in (prev or []) if s not in names]
        lists.append({"month_end": m, "known": known, "entry": entry_d, "table": tab, "new": new, "out": out})
        prev = names
    # monthly returns: from each list's entry open to the next list's entry open (or the last close)
    for i, L in enumerate(lists):
        if L["entry"] is None:
            continue
        nxt = lists[i + 1]["entry"] if i + 1 < len(lists) else None
        names = list(L["table"].sym)
        if nxt is not None:
            r = O.loc[nxt, names] / O.loc[L["entry"], names] - 1
            ew = (O.loc[nxt] / O.loc[L["entry"]] - 1).dropna()
            bm = (bench["Open"].reindex([L["entry"], nxt]).pct_change().iloc[-1]) if bench is not None else np.nan
            end_d, status = nxt, "closed"
        else:
            r = C.loc[idx[-1], names] / O.loc[L["entry"], names] - 1
            ew = (C.loc[idx[-1]] / O.loc[L["entry"]] - 1).dropna()
            bm = (bench["Close"].iloc[-1] / bench["Open"].reindex([L["entry"]]).iloc[0] - 1) if bench is not None else np.nan
            end_d, status = idx[-1], "open"
        turn = len(L["new"]) / max(len(names), 1)
        months.append({"list_made": L["month_end"].date(), "entry": L["entry"].date(), "until": end_d.date(),
                       "status": status, "portfolio_pct": (r.mean() - COST_RT * turn) * 100,
                       "equal_weight_pct": ew.mean() * 100, "nifty_pct": bm * 100, "changed": len(L["new"])})
    mt = pd.DataFrame(months)
    mt.to_csv(MONTHS, index=False)

    cur = lists[-1] if lists else None
    hold = pd.DataFrame()
    if cur is not None:
        hold = cur["table"].copy()
        hold["mom_12_1"] = (hold["mom_12_1"] * 100).round(1)
        hold["new"] = hold.sym.isin(cur["new"])
        if cur["entry"] is not None:
            hold["entry_px"] = [O.loc[cur["entry"], s] for s in hold.sym]
            hold["last"] = [C[s].dropna().iloc[-1] for s in hold.sym]
            hold["ret_pct"] = (hold["last"] / hold["entry_px"] - 1) * 100
        hold.to_csv(HOLD, index=False)
    summ = {"start": st["start"], "updated": str(idx[-1].date()), "months": len(mt),
            "list_made": str(cur["month_end"].date()) if cur else None,
            "entry": str(cur["entry"].date()) if cur and cur["entry"] is not None else "next open",
            "dropped": cur["out"] if cur else []}
    if not mt.empty:
        for k in ("portfolio_pct", "equal_weight_pct", "nifty_pct"):
            summ[k + "_total"] = float(((1 + mt[k].fillna(0) / 100).prod() - 1) * 100)
    with open(SUMMARY, "w") as f:
        json.dump(summ, f)

    # Telegram: one message per new list
    if cur is not None and str(cur["month_end"].date()) not in st.get("sent", []):
        try:
            from .notify import send, PAGE
            when = "bought at the open on " + cur["entry"].strftime("%d %b") if cur["entry"] is not None else "buy at tomorrow's open"
            lines = [f"📈 Momentum top {TOP_N} — list made {cur['month_end']:%d %b %Y} close ({when}, equal weight, hold to next month-end)"]
            for r in cur["table"].itertuples():
                tag = " 🆕" if r.sym in cur["new"] and len(lists) > 1 else ""
                lines.append(f"{r.rank:>2}. {r.sym.replace('.NS', '')}  12-1m {r.mom_12_1 * 100:+.0f}%{tag}")
            if cur["out"]:
                lines.append("Sell (dropped out): " + ", ".join(s.replace(".NS", "") for s in cur["out"]))
            lines.append(PAGE + "#momentum")
            if send("\n".join(lines), log=log):
                st.setdefault("sent", []).append(str(cur["month_end"].date()))
                with open(STATE, "w") as f:
                    json.dump(st, f)
        except Exception as e:
            log(f"momentum alert failed: {type(e).__name__}: {e}")
    log(f"momentum: list {summ.get('list_made')} ({len(hold)} stocks), {len(mt)} month(s) tracked")
    return summ
