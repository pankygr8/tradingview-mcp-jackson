"""
radar.py — where every stock stands after the latest close.

  signals  the system's rule fired at the latest close: buy at the next open (entry shown at the close; the real
           fill is the next open), stop and 3R target fixed now
  forming  uptrend, within 8% of the 52-week high, 10-day range under 3.6 ATR: the trigger is the 10-day high
  other    today's signals from the other strategies that passed the leaderboard checks, each with its own stop

Ported from heysanjeevv/market-lab lab/swing_live.py (MIT).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import strategies as S


def setup_state(f) -> dict | None:
    i = f["n"] - 1
    h, l, c, atr = f["h"], f["l"], f["c"], f["atr"]
    hh10, ll10 = float(h[i - 9:i + 1].max()), float(l[i - 9:i + 1].min())
    tight = (hh10 - ll10) < 3.6 * atr[i]
    near = bool(c[i] >= 0.92 * f["hh252"][i]) if np.isfinite(f["hh252"][i]) else False
    if not (bool(f["uptrend"][i]) and near and tight):
        return None
    trig = hh10 + 0.05
    stop = ll10 - 0.3 * atr[i]
    r = trig - stop
    return {"close": round(float(c[i]), 2), "trigger": round(trig, 2), "stop": round(float(stop), 2),
            "target": round(float(trig + 3 * r), 2), "risk_pct": round(float(r / trig * 100), 2),
            "dist_pct": round(float((trig / c[i] - 1) * 100), 2), "from_high": round(float((c[i] / f["hh252"][i] - 1) * 100), 1),
            "rs63": round(float(f["rs63"][i]), 1) if np.isfinite(f["rs63"][i]) else None,
            "vol_need": int(1.3 * f["vavg"][i]) if np.isfinite(f["vavg"][i]) else None}


def scan(frames: dict, nifty: pd.DataFrame, cfg: dict, working: list[tuple[str, str]]) -> dict:
    nt = S.nifty_table(nifty)
    sys_fn = S.STRATS[cfg["system_strategy"]][0]
    sig, forming, other = [], [], []
    last_day = max(d.index[-1] for d in frames.values())
    for s, d in frames.items():
        if s == "NIFTY" or d is None or len(d) < 260:
            continue
        d = S.clean(d)
        if d.index[-1] < last_day - pd.Timedelta(days=5):      # suspended / stale
            continue
        f = S.features(d, nt)
        i = f["n"] - 1
        rs = round(float(f["rs63"][i]), 1) if np.isfinite(f["rs63"][i]) else None
        ok, stop = sys_fn(f)
        if bool(np.asarray(ok)[i]) and np.isfinite(stop[i]) and f["c"][i] > stop[i]:
            e, r = f["c"][i], f["c"][i] - stop[i]
            if r / e <= 0.25:
                sig.append({"sym": s, "close": round(float(e), 2), "stop": round(float(stop[i]), 2), "target": round(float(e + 3 * r), 2),
                            "risk_pct": round(float(r / e * 100), 2), "rs63": rs, "mkt_up": bool(f["mkt_up"][i])})
        st = setup_state(f)
        if st and not (sig and sig[-1]["sym"] == s):
            forming.append({"sym": s, **st})
        for name, ex in working:
            if name == cfg["system_strategy"]:
                continue
            ok2, stop2 = S.STRATS[name][0](f)
            if bool(np.asarray(ok2)[i]) and np.isfinite(stop2[i]) and 0 < f["c"][i] - stop2[i] <= 0.25 * f["c"][i]:
                e, r = f["c"][i], f["c"][i] - stop2[i]
                tgt = {"rr2_20": e + 2 * r, "rr3_40": e + 3 * r}.get(ex)
                other.append({"sym": s, "strat": name, "exit": ex, "close": round(float(e), 2), "stop": round(float(stop2[i]), 2),
                              "target": round(float(tgt), 2) if tgt else None, "risk_pct": round(float(r / e * 100), 2), "rs63": rs})
    n = nt.dropna()
    return {"date": last_day.strftime("%Y-%m-%d"), "nifty": round(float(n.c.iloc[-1]), 1), "nifty_200": round(float(n.sma200.iloc[-1]), 1),
            "mkt_up": bool(n.c.iloc[-1] > n.sma200.iloc[-1]),
            "signals": sorted(sig, key=lambda x: -(x["rs63"] if x["rs63"] is not None else -999)),
            "forming": sorted(forming, key=lambda x: x["dist_pct"]),
            "other": sorted(other, key=lambda x: (x["strat"], -(x["rs63"] if x["rs63"] is not None else -999)))}


def open_and_recent(t: pd.DataFrame, cfg: dict, last_day: pd.Timestamp) -> tuple[list, list]:
    sysm = t[(t.strat == cfg["system_strategy"]) & (t.exit == cfg["system_exit"]) & t.mkt_up]
    op = sysm[sysm.open].sort_values("d_in", ascending=False)
    rc = sysm[~sysm.open & (sysm.d_out >= last_day - pd.Timedelta(days=cfg["recent_days"]))].sort_values("d_out", ascending=False)
    row = lambda r: {"sym": r.sym, "d_in": r.d_in.strftime("%Y-%m-%d"), "d_out": r.d_out.strftime("%Y-%m-%d"), "days": int(r.days),
                     "net": round(float(r.net), 2), "R": round(float(r.R), 2), "risk": round(float(r.risk), 2),
                     "entry": float(r.entry), "stop": float(r.stop), "last": float(r.exit_px),
                     "target": round(float(r.entry + 3 * (r.entry - r.stop)), 2)}
    return [row(r) for r in op.itertuples()], [row(r) for r in rc.itertuples()]
