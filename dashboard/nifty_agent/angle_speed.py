"""
angle_speed.py — which Gann angle is each Nifty 200 stock riding (daily bars)?

Same rules as gann_angle_speed.pine:
  * swings: ATR zigzag, a reversal of at least 3 × ATR(14) (confirmed swings only)
  * 1x1 speed S = range / bars of the biggest of the last 6 swings lasting >= 4 bars ("DNA swing")
  * from the last confirmed swing: 1x2 = S/2 per bar, 1x1 = S per bar, 2x1 = 2S per bar
  * speed = (close - swing) / (bars since the swing) / S, measured in the leg's direction
Zones: >= 2 on / above the 2x1 · 1..2 above the 1x1 · 0.5..1 between 1x2 and 1x1 · < 0.5 below the 1x2.
"1x1 break" = today's close went back through the 1x1 after yesterday's close was beyond it.

Backtest (28 Dec 2026, claude/gann-angle-speed-test.md): on Nifty 200 stocks daily the zones carried
almost no information (5-day move within 0.04 ATR of the average); on Nifty / Bank Nifty hourly the
1x1-2x1 zone was the best and the 2x1 zone tended to pull back next session.
"""

from __future__ import annotations

import os

import numpy as np
import pandas as pd

from . import config
from .trendlines import atr_rma, zigzag

OUT = os.path.join(config.REPORT_DIR, "angle_speed.csv")


def zone(speed: float) -> str:
    if not np.isfinite(speed):
        return "-"
    return ("on / above 2x1" if speed >= 2 else "above 1x1" if speed >= 1 else
            "1x2 to 1x1" if speed >= 0.5 else "below 1x2" if speed >= 0 else "against the leg")


def one(d: pd.DataFrame, mult: float = 3.0, n_dna: int = 6, min_t: int = 4, min_el: int = 2):
    h, l, c = (d[k].to_numpy(float) for k in ("High", "Low", "Close"))
    n = len(c)
    if n < 60:
        return None
    a = atr_rma(h, l, c)
    mI, mP, mT, mC = zigzag(h, l, a, mult)

    def at(i):
        k = int(np.searchsorted(mC, i, side="right"))
        if k < 3:
            return None
        best, S = 0.0, np.nan
        for j in range(max(1, k - n_dna), k):
            T, R = mI[j] - mI[j - 1], abs(mP[j] - mP[j - 1])
            if T >= min_t and R > best:
                best, S = R, R / T
        if not np.isfinite(S) or S <= 0:
            return None
        ai, ap = int(mI[k - 1]), float(mP[k - 1])
        dr = 1 if mT[k - 1] == -1 else -1
        el = i - ai
        sp = dr * (c[i] - ap) / (el * S) if el >= min_el else np.nan
        return dict(ai=ai, ap=ap, dir=dr, el=el, S=S, speed=sp)

    now, prev = at(n - 1), at(n - 2)
    if now is None:
        return None
    el, S, ap, dr = now["el"], now["S"], now["ap"], now["dir"]
    brk = (prev is not None and prev["ai"] == now["ai"] and np.isfinite(prev["speed"]) and prev["speed"] >= 1
           and np.isfinite(now["speed"]) and now["speed"] < 1)
    sp = now["speed"]
    return {
        "date": d.index[-1].date(), "close": c[-1], "leg": "up" if dr == 1 else "down",
        "swing_date": d.index[now["ai"]].date(), "swing": ap, "bars": el, "S": S,
        "a1x2": ap + dr * 0.5 * S * el, "a1x1": ap + dr * S * el, "a2x1": ap + dr * 2 * S * el,
        "speed": sp, "zone": zone(sp), "prev_speed": prev["speed"] if prev and prev["ai"] == now["ai"] else np.nan,
        "break_1x1": bool(brk), "atr": a[-1],
        "rule": ("buy ITM " + ("calls" if dr == 1 else "puts") if np.isfinite(sp) and sp >= 2 else
                 "riding above time - leg in force" if np.isfinite(sp) and sp >= 1 else
                 "too slow for options (decay)" if np.isfinite(sp) and sp >= 0.5 else
                 "weak leg - no option buying" if np.isfinite(sp) else "new leg - wait 2 bars"),
    }


def update(daily: dict, log=print) -> pd.DataFrame:
    rows = []
    for sym, d in daily.items():
        if sym.startswith("^") or d is None:
            continue
        try:
            r = one(d)
        except Exception:
            r = None
        if r:
            rows.append({"sym": sym, **r})
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    log(f"angle speed: {len(df)} stocks")
    return df
