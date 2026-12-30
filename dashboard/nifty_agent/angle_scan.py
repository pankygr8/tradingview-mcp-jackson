"""
angle_scan.py — end-of-day scan: price NEAR THE 50 % ANGLE of the last swing AND NEAR THE EMA 62 (RR3 rules).

Same rules as the TradingView indicator "Risk Reward Trendlines Gann RR3" and its scanner script, on DAILY bars:
  swings   ATR zigzag: a swing high / low counts once price has reversed from it by at least 2.5 x ATR(14)
  angle    the last completed swing, measured on a chart scale that is locked when the swing is confirmed
           (u = 2 x the high-low range of the last 150 bars / 150 = price per bar that makes 45 degrees).
           The 50 % angle is the line from the swing start at half the swing's angle: slope = u x tan(angle / 2)
  near     |close - 50 % angle| <= 0.75 x ATR(14)   and   |close - EMA 62| <= 1.0 x ATR(14)
  side     close above the 50 % angle = bullish, below = bearish

Universe: the Nifty 200 daily bars the agent already caches + the coins of crypto_agent (BTC, ETH; UTC daily bars).
This is a scan, not a trade signal: no entry, stop or target. Open the symbol in TradingView with RR3 to plan the trade.

Every run rewrites reports/angle_scan.csv (all symbols, latest bar) and appends new matches to
reports/angle_scan_log.csv (one row per symbol per day) so the scan can be reviewed after a few months.
"""

from __future__ import annotations

import json
import math
import os

import numpy as np
import pandas as pd

from . import config

RESULT = os.path.join(config.REPORT_DIR, "angle_scan.csv")
META = os.path.join(config.REPORT_DIR, "angle_scan.json")
LOG = os.path.join(config.REPORT_DIR, "angle_scan_log.csv")

DEFAULTS = {
    "enabled": True,
    "near_angle_atr": 0.75,      # price within N x ATR(14) of the 50 % angle
    "near_ema_atr": 1.0,         # price within N x ATR(14) of the EMA
    "ema": 62,
    "zigzag_atr": 2.5,           # swing = reversal of at least N x ATR(14)
    "scale_bars": 150,           # angle scale: bars "on screen"
    "atr_len": 14,
    "crypto": True,              # also scan the crypto_agent coins (BTC, ETH)
    "min_bars": 300,             # skip symbols with less history
    "max_bars": 900,             # bars used per symbol
}
SCALE_EXTRA = 1                  # RR3 measures the range over the last 150 bars plus the current one

COLS = ["market", "sym", "asof", "close", "atr", "ema", "angle", "angle_next", "d_ang_atr", "d_ang_pct", "d_ema_atr",
        "d_ema_pct", "side", "align", "near_angle", "near_ema", "match", "closeness", "swing_dir", "swing_start",
        "swing_start_px", "swing_end", "swing_end_px", "swing_deg"]


def settings(cfg: dict | None) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("angle_scan") or {})}


# ── indicators with TradingView's definitions ────────────────────────────────
def _atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int) -> np.ndarray:
    """Wilder ATR (ta.atr): first value = simple average of the first n true ranges, then RMA."""
    tr = np.empty(len(h))
    tr[0] = h[0] - l[0]
    pc = c[:-1]
    tr[1:] = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - pc), np.abs(l[1:] - pc)))
    out = np.full(len(h), np.nan)
    if len(h) >= n:
        out[n - 1] = tr[:n].mean()
        for i in range(n, len(h)):
            out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def _ema(c: np.ndarray, n: int) -> np.ndarray:
    """ta.ema: seeded with the simple average of the first n closes."""
    out = np.full(len(c), np.nan)
    if len(c) >= n:
        out[n - 1] = c[:n].mean()
        a = 2.0 / (n + 1.0)
        for i in range(n, len(c)):
            out[i] = a * c[i] + (1 - a) * out[i - 1]
    return out


def _swing(h: np.ndarray, l: np.ndarray, atr: np.ndarray, zz: float, bars: int):
    """ATR zigzag over the whole series. Returns the last completed swing and the angle scale locked when it was
    confirmed: (sA, sAi, sB, sBi, u) or None."""
    zD = 0
    zHp = zLp = None
    zHi = zLi = -1
    pvP = None
    pvI = -1
    pvK = 0
    sA = sB = u = None
    sAi = sBi = -1
    for i in range(len(h)):
        if math.isnan(atr[i]):
            continue
        rev = zz * atr[i]
        newK = 0
        newP = None
        newI = -1
        if zD == 0:
            if zHp is None or h[i] > zHp:
                zHp, zHi = h[i], i
            if zLp is None or l[i] < zLp:
                zLp, zLi = l[i], i
            if zHp - l[i] >= rev and zHi < i:
                newK, newP, newI = 1, zHp, zHi
                zD, zLp, zLi = -1, l[i], i
            elif h[i] - zLp >= rev and zLi < i:
                newK, newP, newI = -1, zLp, zLi
                zD, zHp, zHi = 1, h[i], i
        elif zD == 1:
            if h[i] > zHp:
                zHp, zHi = h[i], i
            elif zHp - l[i] >= rev:
                newK, newP, newI = 1, zHp, zHi
                zD, zLp, zLi = -1, l[i], i
        else:
            if l[i] < zLp:
                zLp, zLi = l[i], i
            elif h[i] - zLp >= rev:
                newK, newP, newI = -1, zLp, zLi
                zD, zHp, zHi = 1, h[i], i
        if newK != 0:
            if pvK == -newK and pvP is not None:
                sA, sAi, sB, sBi = pvP, pvI, newP, newI
                lo = i - bars - SCALE_EXTRA + 1
                u = 2.0 * (h[lo:i + 1].max() - l[lo:i + 1].min()) / bars if lo >= 0 else None
            pvP, pvI, pvK = newP, newI, newK
    if sA is None or u is None or u <= 0 or sBi <= sAi:
        return None
    return sA, sAi, sB, sBi, u


def scan_frame(d: pd.DataFrame, st: dict) -> dict | None:
    """Latest-bar reading of one symbol's daily bars (columns High, Low, Close; oldest first)."""
    d = d.dropna(subset=["High", "Low", "Close"])
    if len(d) < st["min_bars"]:
        return None
    d = d.tail(st["max_bars"])
    h, l, c = (d[k].to_numpy(float) for k in ("High", "Low", "Close"))
    atr = _atr(h, l, c, st["atr_len"])
    ema = _ema(c, st["ema"])
    sw = _swing(h, l, atr, st["zigzag_atr"], st["scale_bars"])
    n = len(c) - 1
    if sw is None or math.isnan(atr[n]) or atr[n] <= 0 or math.isnan(ema[n]):
        return None
    sA, sAi, sB, sBi, u = sw
    slope = (sB - sA) / (sBi - sAi)
    th = math.atan(abs(slope) / u)
    s50 = (1.0 if slope >= 0 else -1.0) * u * math.tan(th / 2)
    line = sA + s50 * (n - sAi)
    d_ang = (c[n] - line) / atr[n]
    d_ema = (c[n] - ema[n]) / atr[n]
    near_a = abs(d_ang) <= st["near_angle_atr"]
    near_e = abs(d_ema) <= st["near_ema_atr"]
    side = 1 if c[n] > line else -1
    e_side = 1 if c[n] > ema[n] else -1
    return {
        "asof": d.index[-1].strftime("%Y-%m-%d"), "close": c[n], "atr": atr[n], "ema": ema[n],
        "angle": line, "angle_next": sA + s50 * (n + 1 - sAi),
        "d_ang_atr": d_ang, "d_ang_pct": (c[n] / line - 1) * 100 if line else np.nan,
        "d_ema_atr": d_ema, "d_ema_pct": (c[n] / ema[n] - 1) * 100,
        "side": side, "align": side if side == e_side else 0,
        "near_angle": near_a, "near_ema": near_e, "match": near_a and near_e,
        "closeness": abs(d_ang) / st["near_angle_atr"] + abs(d_ema) / st["near_ema_atr"],
        "swing_dir": 1 if sB > sA else -1,
        "swing_start": d.index[sAi].strftime("%Y-%m-%d"), "swing_start_px": sA,
        "swing_end": d.index[sBi].strftime("%Y-%m-%d"), "swing_end_px": sB,
        "swing_deg": math.degrees(th),
    }


# ── crypto daily bars (UTC days, closed days only) ───────────────────────────
def crypto_daily(coin: str, log=print) -> pd.DataFrame | None:
    """Hyperliquid 1-day candles (the venue crypto_agent trades), Binance public klines as a fallback."""
    df = None
    try:
        from crypto_agent import data as cdata
        df = cdata.hyperliquid(coin, days=900, interval="1d")
        df = df.rename(columns=str.title) if df is not None and not df.empty else None
        if df is not None:
            df.index = df.index.tz_convert("UTC").tz_localize(None).normalize()
    except Exception as e:
        log(f"angle scan: Hyperliquid {coin} daily failed ({type(e).__name__}: {e})")
        df = None
    if df is None or len(df) < 320:
        try:
            import requests
            sym = config_binance_symbol(coin)
            r = requests.get("https://data-api.binance.vision/api/v3/klines",
                             params={"symbol": sym, "interval": "1d", "limit": 1000}, timeout=30)
            r.raise_for_status()
            rows = r.json()
            df = pd.DataFrame(rows).iloc[:, :6]
            df.columns = ["ts", "Open", "High", "Low", "Close", "Volume"]
            df["ts"] = pd.to_datetime(df["ts"], unit="ms").dt.normalize()
            df = df.set_index("ts").astype(float)
        except Exception as e:
            log(f"angle scan: Binance {coin} daily failed ({type(e).__name__}: {e})")
            return None
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    return df[df.index < today]                         # the UTC day still in progress is not a closed bar


def config_binance_symbol(coin: str) -> str:
    try:
        from crypto_agent import config as cc
        return cc.load()["binance_symbol"][coin]
    except Exception:
        return f"{coin}USDT"


def _crypto_coins() -> list[str]:
    try:
        from crypto_agent import config as cc
        return list(cc.load()["coins"])
    except Exception:
        return ["BTC", "ETH"]


# ── run ──────────────────────────────────────────────────────────────────────
def _read(p):
    return pd.read_csv(p) if os.path.isfile(p) and os.path.getsize(p) > 5 else pd.DataFrame()


def update(daily: dict, cfg: dict, log=print, crypto_frames: dict | None = None) -> dict:
    st = settings(cfg)
    if not st["enabled"]:
        return {}
    rows = []
    for sym, d in daily.items():
        if sym.startswith("^"):
            continue
        r = scan_frame(d, st)
        if r:
            rows.append({"market": "NSE", "sym": sym, **r})
    nse_ok = len(rows)
    crypto_ok = []
    if st["crypto"]:
        for coin in _crypto_coins():
            d = (crypto_frames or {}).get(coin) if crypto_frames is not None else crypto_daily(coin, log=log)
            r = scan_frame(d, st) if d is not None and not d.empty else None
            if r:
                rows.append({"market": "Crypto", "sym": coin, **r})
                crypto_ok.append(coin)
    new = pd.DataFrame(rows, columns=COLS) if rows else pd.DataFrame(columns=COLS)
    # a market that could not be refreshed keeps its previous rows (shown with their own date)
    old = _read(RESULT)
    if not old.empty:
        stale = (["NSE"] if nse_ok == 0 else []) + (["Crypto"] if st["crypto"] and not crypto_ok else [])
        keep = old[old.market.isin(stale)]
        if not keep.empty:
            new = pd.concat([new, keep[COLS]], ignore_index=True)
    new["match"] = new["match"].astype(bool)
    new = new.sort_values(["market", "closeness"]).reset_index(drop=True)
    new.to_csv(RESULT, index=False)

    # log of matches, one row per symbol per day
    m = new[new.match]
    lg = _read(LOG)
    seen = set(zip(lg["asof"].astype(str), lg["sym"])) if not lg.empty else set()
    add = m[[(a, s) not in seen for a, s in zip(m["asof"].astype(str), m["sym"])]][["asof", "market", "sym", "close", "side", "align", "d_ang_atr", "d_ema_atr"]]
    if not add.empty:
        pd.concat([lg, add], ignore_index=True).to_csv(LOG, index=False)
    meta = {"updated": pd.Timestamp.now(tz="Asia/Kolkata").isoformat(), "settings": st,
            "asof": {mk: str(g["asof"].max()) for mk, g in new.groupby("market")},
            "scanned": {mk: int(len(g)) for mk, g in new.groupby("market")},
            "matches": {mk: int(g.match.sum()) for mk, g in new.groupby("market")},
            "log_rows": int(len(lg) + len(add))}
    with open(META, "w") as f:
        json.dump(meta, f)
    log(f"angle scan: NSE {meta['matches'].get('NSE', 0)}/{meta['scanned'].get('NSE', 0)} match, "
        f"crypto {meta['matches'].get('Crypto', 0)}/{meta['scanned'].get('Crypto', 0)}")
    return meta
