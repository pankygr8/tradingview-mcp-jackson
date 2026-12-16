"""
momentum_live.py — forward paper record of the RR7 script's momentum engine ("BUY ⚡mom" /
"SELL ⚡mom" and trap reversals) on BTC and ETH, shown on the Crypto page. No alerts.

Script defaults for crypto: structure timeframe 1 h, confirmation candles 15 min.
  * coil  = the last 4 hours (16 closed 15-min candles) fit inside 1.5 × the 1-hour ATR
  * break = a 15-min candle closes beyond that box + 10 % of the 1-hour ATR, its range is at least
            1.5 × the 15-min ATR and it closes in the outer 35 % of its range
  * stop  = box middle (∓ the buffer), target = box edge + 2 × box height; skipped if R:R < 1.5 or the
            candle closed more than one box height past the edge; one momentum trade at a time
  * trap  = a momentum trade stopped out within 6 candles -> trade the other way (stop beyond the
            false-break extreme, target the other box edge + 2 × box height)
Paper fills at the next 15-min open; stop and target on touch (a gap fills at the open); 7-day cap;
Hyperliquid fees + slippage from config. Each trade gets a random-entry twin (same stop/target distance).

Backtest (Oct 2023 – Dec 2026): BUY mom −0.17R (BTC) / −0.10R (ETH) a trade after costs, ~10 a month
per coin — no edge; this record checks it forward.
"""

from __future__ import annotations

import json
import os
import zlib

import numpy as np
import pandas as pd

from . import config

TRADES = os.path.join(config.REPORT_DIR, "mom_live_trades.csv")
STATE = os.path.join(config.STATE_DIR, "mom_live.json")
MAX_HOLD = 7 * 96
BACKTEST = {"BTC": {"long": -0.169, "short": -0.325}, "ETH": {"long": -0.101, "short": 0.018}}


def _atr(h, l, c, n=14):
    pc = np.r_[np.nan, c[:-1]]
    tr = np.where(np.isnan(pc), h - l, np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))))
    out = np.full(len(c), np.nan)
    if len(c) >= n:
        out[n - 1] = tr[:n].mean()
        for i in range(n, len(c)):
            out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def _frames(df5: pd.DataFrame, now: pd.Timestamp):
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    q = df5.resample("15min").agg(agg).dropna()
    q = q[q.index + pd.Timedelta(minutes=15) <= now]                       # closed candles only
    h1 = df5.resample("60min").agg(agg).dropna()
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= now]
    a1 = _atr(*(h1[k].to_numpy(float) for k in ("High", "Low", "Close"))) / h1["Close"].to_numpy() * 100
    s = pd.Series(a1, index=h1.index + pd.Timedelta(hours=1))             # known when the hour closes
    ap = s.reindex(q.index + pd.Timedelta(minutes=15), method="ffill").to_numpy()
    return q, ap


def simulate(q: pd.DataFrame, ap: np.ndarray, cost: float, sq=16, sqMax=1.5, momRng=1.5, buf=0.10, tgtX=2.0,
             maxExt=1.0, minRR=1.5, trapBars=6):
    o, h, l, c = (q[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    t, n = q.index, len(q)
    a15 = _atr(h, l, c)
    bh1 = pd.Series(h).rolling(sq).max().to_numpy(); bl1 = pd.Series(l).rolling(sq).min().to_numpy()
    bh2, bl2 = np.r_[np.nan, bh1[:-1]], np.r_[np.nan, bl1[:-1]]
    out, tr = [], None

    def close(tr, i, px, how):
        d, fill = tr["d"], tr["fill"]
        risk = d * (fill - tr["stop"])
        rec = dict(engine=tr["eng"], side="long" if d == 1 else "short", signal_ts=t[tr["sig"]] + pd.Timedelta(minutes=15),
                   entry_ts=t[tr["sig"] + 1], fill=fill, stop=tr["stop"], target=tr["tgt"], rr=round(tr["rr"], 2),
                   box=f"{tr['bl']:.2f}-{tr['bh']:.2f}", outcome=how, exit_ts=t[i] + pd.Timedelta(minutes=15), exit=px)
        if risk <= 0:
            rec.update(outcome="skipped: opened past the stop", R=np.nan, risk_pct=np.nan, status="closed")
        else:
            rec.update(R=(d * (px - fill) / fill - 2 * cost) / (risk / fill), risk_pct=risk / fill * 100,
                       status="open" if how == "open" else "closed")
        return rec

    for i in range(sq + 15, n):
        av = ap[i] / 100 * c[i] if np.isfinite(ap[i]) else np.nan
        trapDir, trapTaken = 0, False
        if tr is not None and i > tr["sig"]:
            if i == tr["sig"] + 1:
                tr["fill"] = o[i]
            tr["cnt"] += 1
            d = tr["d"]
            tr["ext"] = max(tr["ext"], h[i]) if d == 1 else min(tr["ext"], l[i])
            sh = l[i] <= tr["stop"] if d == 1 else h[i] >= tr["stop"]
            th = h[i] >= tr["tgt"] if d == 1 else l[i] <= tr["tgt"]
            if sh or th or i - tr["sig"] >= MAX_HOLD:
                if sh:
                    px = (min(o[i], tr["stop"]) if d == 1 else max(o[i], tr["stop"])) if i > tr["sig"] + 1 else tr["stop"]
                else:
                    px = tr["tgt"] if th else c[i]
                out.append(close(tr, i, px, "stop" if sh else "target" if th else "time"))
                if sh and tr["eng"] == "momentum" and tr["cnt"] <= trapBars:
                    trapDir = -d
                bh, bl, ext = tr["bh"], tr["bl"], tr["ext"]
                tr = None
        if not np.isfinite(av) or av <= 0:
            continue
        mb = buf * av
        ht2 = bh2[i] - bl2[i]
        if trapDir:
            tHt = bh - bl
            tSt = ext - mb if trapDir == 1 else ext + mb
            tTg = bh + tgtX * tHt if trapDir == 1 else bl - tgtX * tHt
            rr = (tTg - c[i]) / max(c[i] - tSt, 1e-9) if trapDir == 1 else (c[i] - tTg) / max(tSt - c[i], 1e-9)
            if ((tSt < c[i] < tTg) if trapDir == 1 else (tTg < c[i] < tSt)) and rr >= minRR:
                trapTaken = True
                tr = dict(eng="trap", d=trapDir, sig=i, fill=np.nan, stop=tSt, tgt=tTg, rr=rr, cnt=0,
                          ext=h[i] if trapDir == 1 else l[i], bh=bh, bl=bl)
        coil = np.isfinite(ht2) and 0 < ht2 <= sqMax * av
        rng = h[i] - l[i]
        rok = np.isfinite(a15[i]) and rng >= momRng * a15[i]
        up = coil and c[i] > bh2[i] + mb and rok and c[i] >= h[i] - 0.35 * rng
        dn = coil and c[i] < bl2[i] - mb and rok and c[i] <= l[i] + 0.35 * rng
        if (up or dn) and not trapTaken and tr is None:
            d = 1 if up else -1
            edge = bh2[i] if up else bl2[i]
            st = (bh2[i] + bl2[i]) / 2 - d * mb
            tg = edge + d * tgtX * ht2
            rr = (tg - c[i]) / max(c[i] - st, 1e-9) if d == 1 else (c[i] - tg) / max(st - c[i], 1e-9)
            if (c[i] - edge if d == 1 else edge - c[i]) <= maxExt * ht2 and rr >= minRR:
                tr = dict(eng="momentum", d=d, sig=i, fill=np.nan, stop=st, tgt=tg, rr=rr, cnt=0,
                          ext=h[i] if d == 1 else l[i], bh=bh2[i], bl=bl2[i])
    if tr is not None:
        if tr["sig"] + 1 < n:
            if not np.isfinite(tr["fill"]):
                tr["fill"] = o[tr["sig"] + 1]
            out.append(close(tr, n - 1, c[n - 1], "open"))
        else:
            out.append(dict(engine=tr["eng"], side="long" if tr["d"] == 1 else "short",
                            signal_ts=t[tr["sig"]] + pd.Timedelta(minutes=15), entry_ts=pd.NaT, fill=np.nan,
                            stop=tr["stop"], target=tr["tgt"], rr=round(tr["rr"], 2), box=f"{tr['bl']:.2f}-{tr['bh']:.2f}",
                            outcome="pending: fills at the next 15-min open", exit_ts=pd.NaT, exit=np.nan, R=np.nan,
                            risk_pct=np.nan, status="pending"))
    return pd.DataFrame(out)


def _twin(q, row, cost, rng, draws=3):
    if not np.isfinite(row["R"]):
        return np.nan
    o, h, l, c = (q[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    n = len(c)
    d = 1 if row["side"] == "long" else -1
    sp, tp = row["risk_pct"] / 100, abs(row["target"] / row["fill"] - 1)
    rs = []
    for _ in range(draws):
        e = int(rng.integers(50, max(51, n - 1)))
        f = o[e]
        st, tg, px = f * (1 - d * sp), f * (1 + d * tp), None
        for j in range(e, min(n, e + MAX_HOLD)):
            if (l[j] <= st) if d == 1 else (h[j] >= st):
                px = (min(o[j], st) if d == 1 else max(o[j], st)) if j > e else st
                break
            if (h[j] >= tg) if d == 1 else (l[j] <= tg):
                px = tg
                break
        if px is None:
            px = c[min(n - 1, e + MAX_HOLD - 1)]
        rs.append((d * (px - f) / f - 2 * cost) / sp)
    return float(np.mean(rs))


def update(frames: dict, cfg: dict, log=print) -> None:
    now = pd.Timestamp.now(tz="UTC")
    if os.path.isfile(STATE):
        with open(STATE) as f:
            start = pd.Timestamp(json.load(f)["start"])
    else:
        start = now.floor("15min")
        with open(STATE, "w") as f:
            json.dump({"start": start.isoformat()}, f)
    cost = cfg["fee_per_side"] + cfg["slippage_per_side"]
    rows = []
    for coin, df in frames.items():
        if df is None or df.empty:
            continue
        df = df[df.index >= max(start - pd.Timedelta(days=30), df.index[0])]   # warm-up for ATR / boxes
        q, ap = _frames(df, now)
        if len(q) < 200:
            continue
        tr = simulate(q, ap, cost)
        if tr.empty:
            continue
        tr = tr[tr["signal_ts"] >= start].copy()
        tr["coin"] = coin
        tr["random_R"] = [_twin(q, r, cost, np.random.default_rng(zlib.crc32(f"{coin}|{r['signal_ts']}".encode())))
                          for _, r in tr.iterrows()]
        rows.append(tr)
    out = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    out.to_csv(TRADES, index=False)
    log(f"momentum paper: {len(out)} trades since {start:%d %b %Y %H:%M} UTC")


def section() -> str:
    import html
    IST = "Asia/Kolkata"
    start = None
    if os.path.isfile(STATE):
        with open(STATE) as f:
            start = pd.Timestamp(json.load(f)["start"])
    try:
        t = pd.read_csv(TRADES)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        t = pd.DataFrame()
    fmt = lambda v, nd=2, s=False: "–" if v is None or (isinstance(v, float) and not np.isfinite(v)) else (f"{v:+,.{nd}f}" if s else f"{v:,.{nd}f}")
    cls = lambda v: "pos" if isinstance(v, (int, float)) and np.isfinite(v) and v > 0 else "neg" if isinstance(v, (int, float)) and np.isfinite(v) and v < 0 else ""
    ts = lambda v: "–" if pd.isna(v) else pd.Timestamp(v).tz_convert(IST).strftime("%d %b %H:%M")
    parts = ["<h2>RR7 momentum box — BUY / SELL ⚡mom paper trades (no alerts)</h2>",
             "<p class='note'>The momentum engine of <i>invisible_trendlines_gann_RR7.pine</i> with its crypto defaults: a 4-hour box of "
             "15-min candles no taller than 1.5 × the 1-hour ATR, then a wide 15-min candle closing beyond it. Stop = box middle, target = "
             "box edge + 2 × box height, trap reversal if stopped within 6 candles. Paper fill at the next 15-min open, 7-day cap, "
             "Hyperliquid costs. <b>Backtest Oct 2023 – Dec 2026: BUY mom −0.17R (BTC) / −0.10R (ETH) a trade, ~10 a month per coin, "
             "34 % wins — no edge.</b> Random twin = same stop/target distance at a random time.</p>"]
    if start is not None:
        parts.append(f"<p class='sub'>Tracking since {start.tz_convert(IST):%d %b %Y %H:%M} IST</p>")
    if t.empty:
        parts.append("<p class='note'>No momentum signal yet.</p>")
        return "\n".join(parts)
    cl = t[(t.status == "closed") & t.R.notna()]
    rows = []
    for (coin, eng, side), g in cl.groupby(["coin", "engine", "side"]):
        R, tw = g.R.clip(-3, 6), g.random_R.clip(-3, 6)
        rows.append(f"<tr><td class='l'>{coin}</td><td class='l'>{eng}</td><td class='l'>{side}</td><td>{len(g)}</td>"
                    f"<td>{(g.R > 0).mean() * 100:.0f}%</td><td class='{cls(R.mean())}'>{fmt(R.mean(), 2, True)}</td>"
                    f"<td>{fmt(tw.mean(), 2, True)}</td><td class='{cls(R.sum())}'>{fmt(R.sum(), 1, True)}</td>"
                    f"<td>{fmt(BACKTEST.get(coin, {}).get(side) if eng == 'momentum' else None, 2, True)}</td></tr>")
    if rows:
        parts.append("<div class='card'><table><tr><th class='l'>Coin</th><th class='l'>Engine</th><th class='l'>Side</th><th>Closed</th>"
                     "<th>Win %</th><th>Avg R</th><th>Twin R</th><th>Total R</th><th>Backtest R</th></tr>" + "".join(rows) + "</table></div>")
    body = []
    for _, x in t.sort_values("signal_ts", ascending=False).head(40).iterrows():
        body.append(f"<tr><td>{ts(x.signal_ts)}</td><td class='l'>{x.coin}</td><td class='l'>{html.escape(str(x.engine))}</td>"
                    f"<td class='l {'pos' if x.side == 'long' else 'neg'}'>{x.side}</td><td>{fmt(x.fill)}</td><td>{fmt(x.stop)}</td>"
                    f"<td>{fmt(x.target)}</td><td>{fmt(x.rr, 1)}</td><td class='l'>{html.escape(str(x.outcome))}</td>"
                    f"<td>{ts(x.exit_ts)}</td><td class='{cls(x.R)}'>{fmt(x.R, 2, True)}</td><td>{fmt(x.random_R, 2, True)}</td></tr>")
    parts.append("<h3 style='font-size:14px;margin:14px 0 6px'>Signals (latest 40, IST)</h3><div class='card'><table><tr><th>Signal</th>"
                 "<th class='l'>Coin</th><th class='l'>Engine</th><th class='l'>Side</th><th>Fill</th><th>Stop</th><th>Target</th><th>R:R</th>"
                 "<th class='l'>Result</th><th>Exit</th><th>R</th><th>Twin R</th></tr>" + "".join(body) + "</table></div>")
    return "\n".join(parts)
