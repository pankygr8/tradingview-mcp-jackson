"""
data.py — daily OHLCV for the Nifty 500 + F&O stocks and the Nifty 50 index, cached in state/data/daily.csv.gz
(long format: sym, ts, Open, High, Low, Close, Volume; symbols without ".NS"; the index is "NIFTY").

Sources
  dhan   — your Dhan Data APIs plan (see dhan.py). First run downloads the full history, later runs only the
           last few days. Dhan's candles are not adjusted for splits and bonuses, so adjust_splits() finds those
           jumps and rescales the older bars; every adjustment is listed on the page.
  yahoo  — split/dividend-adjusted history from Yahoo Finance (what the Nifty 200 page uses); used when no Dhan
           login is configured, and for any symbol Dhan does not return.

The cache stays in the GitHub Actions cache and is NOT published with the pages (broker / Yahoo data terms).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time

import numpy as np
import pandas as pd

from . import config, dhan

COLS = ["Open", "High", "Low", "Close", "Volume"]
CACHE = os.path.join(config.DATA_DIR, "daily.csv.gz")
ADJ_LOG = os.path.join(config.REPORT_DIR, "split_adjustments.json")
SOURCE = os.path.join(config.REPORT_DIR, "data_source.json")
ORIGIN = os.path.join(config.DATA_DIR, "origin.json")            # symbol -> dhan | yahoo | seed
INDEX = "NIFTY"
YAHOO_INDEX = "^NSEI"
# share-count changes that show up as a one-day price jump: splits 1:2 … 1:10, bonuses 1:1, 1:2, 2:1, 3:1, 4:1 …
# (1:4 and 1:3 bonuses — ratios 1.25 and 1.33 — are left out: a -20% day is NSE's lower circuit and would match)
SPLIT_FACTORS = [1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 20.0]


# ── cache ────────────────────────────────────────────────────────────────────
def load(path: str = CACHE) -> dict[str, pd.DataFrame]:
    if not os.path.isfile(path):
        return {}
    d = pd.read_csv(path)
    d["sym"] = d["sym"].astype(str).str.replace(".NS", "", regex=False).replace({YAHOO_INDEX: INDEX})
    d["ts"] = pd.to_datetime(d["ts"].astype(str).str[:10])
    out = {}
    for s, g in d.groupby("sym", sort=False):
        g = g.set_index("ts")[COLS].sort_index()
        out[s] = g[~g.index.duplicated(keep="last")].astype(float)
    return out


def save(frames: dict[str, pd.DataFrame], path: str = CACHE):
    parts = []
    for s, d in frames.items():
        x = d[COLS].copy()
        x[["Open", "High", "Low", "Close"]] = x[["Open", "High", "Low", "Close"]].round(2)
        x["Volume"] = x["Volume"].fillna(0).round().astype("int64")
        x.insert(0, "sym", s)
        x.index.name = "ts"
        parts.append(x.reset_index())
    if parts:
        out = pd.concat(parts, ignore_index=True)
        out["ts"] = out["ts"].dt.strftime("%Y-%m-%d")
        out.to_csv(path, index=False, compression="gzip")


# ── split / bonus adjustment for unadjusted (Dhan) candles ───────────────────
def adjust_splits(sym: str, d: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Find overnight jumps that look like a split or bonus and divide every earlier price by the ratio (volume
    multiplied). Three checks, so a genuine crash is not mistaken for one:
      * the open is within 3% of the previous close divided by a split/bonus ratio;
      * the close is within 8% of it too;
      * the share count really changed: median volume over the next 20 days is at least 0.7 x the ratio x the
        median of the previous 20 (skipped only when the event is in the last 5 bars)."""
    if len(d) < 3:
        return d, []
    d = d.copy()
    found = []
    c, o, v = d.Close.values, d.Open.values, d.Volume.values
    for i in range(1, len(d)):
        r_open, r_close = c[i - 1] / o[i] if o[i] > 0 else 0, c[i - 1] / c[i] if c[i] > 0 else 0
        if r_open < 1.22 and r_open > 1 / 1.22:
            continue
        for f in SPLIT_FACTORS + [1 / x for x in SPLIT_FACTORS if x >= 2]:
            if abs(r_open / f - 1) < 0.03 and abs(r_close / f - 1) < 0.08:
                before, after = v[max(0, i - 20):i], v[i:i + 20]
                if len(after) >= 5 and len(before) >= 5:
                    vb, va = float(np.median(before)), float(np.median(after))
                    if vb > 0 and va < 0.7 * f * vb:
                        break                                   # volume did not scale: a real move, not a split
                found.append({"sym": sym, "date": d.index[i].strftime("%Y-%m-%d"), "factor": round(f, 4),
                              "prev_close": round(float(c[i - 1]), 2), "open": round(float(o[i]), 2)})
                break
    for a in found:
        cut = pd.Timestamp(a["date"])
        m = d.index < cut
        d.loc[m, ["Open", "High", "Low", "Close"]] /= a["factor"]
        d.loc[m, "Volume"] *= a["factor"]
    return d, found


# ── downloads ────────────────────────────────────────────────────────────────
def _yahoo(symbols: list[str], start: str, log=print) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    tick = {(YAHOO_INDEX if s == INDEX else f"{s}.NS"): s for s in symbols}
    out, names = {}, list(tick)
    for i in range(0, len(names), 50):
        part = names[i:i + 50]
        for attempt in range(3):
            try:
                df = yf.download(part, start=start, group_by="ticker", auto_adjust=True, progress=False, threads=True)
                break
            except Exception as e:
                log(f"yahoo: download error ({e}) — retry {attempt + 1}")
                time.sleep(5 * (attempt + 1))
        else:
            continue
        for t in part:
            try:
                x = df[t] if isinstance(df.columns, pd.MultiIndex) else df
            except KeyError:
                continue
            if not all(k in x.columns for k in COLS):
                continue
            x = x[COLS].dropna(subset=["Open", "High", "Low", "Close"])
            x = x[(x[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
            if len(x):
                x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
                out[tick[t]] = x.astype(float)
    return out


def _dhan(client: "dhan.Client", symbols: list[str], have: dict, start: str, origin: dict, log=print):
    ids = dhan.security_ids(symbols, log)
    today = dt.date.today().isoformat()
    out, adjs = {}, []
    for k, s in enumerate(symbols):
        if s not in ids:
            continue
        old = have.get(s)
        # history that did not come from Dhan (Yahoo / seed) is replaced in full, never mixed with Dhan candles
        full = (old is None or origin.get(s) != "dhan" or len(old) < 50
                or old.index[0] > pd.Timestamp(start) + pd.Timedelta(days=40))
        a = start if full else (old.index[-1] - pd.Timedelta(days=10)).date().isoformat()
        try:
            rows = client.daily(ids[s], a, today, index=s in dhan.INDEX_IDS)
        except Exception as e:
            log(f"dhan: {s} failed ({e})")
            continue
        if not rows:
            continue
        new = pd.DataFrame(rows, columns=["ts"] + COLS).set_index("ts")
        new.index = pd.to_datetime(new.index)
        new = new[(new[["Open", "High", "Low", "Close"]] > 0).all(axis=1)].astype(float)
        if full:
            merged = new
        else:
            # a split inside the new days: the overlap would no longer line up, so take the full history again
            ov = old.index.intersection(new.index)
            if len(ov) and abs(new.loc[ov, "Close"].values / old.loc[ov, "Close"].values - 1).max() > 0.005:
                rows = client.daily(ids[s], start, today, index=s in dhan.INDEX_IDS)
                merged = pd.DataFrame(rows, columns=["ts"] + COLS).set_index("ts")
                merged.index = pd.to_datetime(merged.index)
                full = True
            else:
                merged = pd.concat([old[old.index < new.index[0]], new])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        if s not in dhan.INDEX_IDS:
            merged, found = adjust_splits(s, merged)
            adjs += found
        out[s] = merged
        if (k + 1) % 100 == 0:
            log(f"dhan: {k + 1}/{len(symbols)} symbols ({client.calls} requests)")
    return out, adjs


def update(symbols: list[str], cfg: dict, log=print) -> dict[str, pd.DataFrame]:
    """Bring the cache up to date for `symbols` + NIFTY and return {symbol: frame}."""
    want = list(dict.fromkeys(symbols + [INDEX]))
    have = load()
    try:
        with open(ORIGIN, encoding="utf-8") as f:
            origin = json.load(f)
    except Exception:
        origin = {}
    src = cfg.get("history_source", "auto")
    use_dhan = src == "dhan" or (src == "auto" and dhan.enabled())
    got, adjs, used = {}, [], "yahoo"
    if use_dhan:
        try:
            client = dhan.Client(log)
            got, adjs = _dhan(client, want, have, cfg["history_start"], origin, log)
            origin.update({s: "dhan" for s in got})
            used = "dhan"
            log(f"dhan: {len(got)} symbols updated in {client.calls} requests, {len(adjs)} split/bonus adjustments")
        except Exception as e:
            log(f"dhan: {e} — falling back to Yahoo")
    miss = [s for s in want if s not in got]
    if miss:
        y = _yahoo(miss, cfg["history_start"], log)
        log(f"yahoo: {len(y)} of {len(miss)} symbols")
        for s in list(y):                     # Yahoo is adjusted, but now and then misses a bonus: same check
            if s != INDEX:
                y[s], found = adjust_splits(s, y[s])
                adjs += found
        got.update(y)
        origin.update({s: "yahoo" for s in y})
    if used == "dhan" and miss:
        used = f"dhan ({len(want) - len(miss)}) + yahoo ({len(miss)})"
    frames = {**have, **got}
    frames = {s: d for s, d in frames.items() if s in want}
    save(frames)
    with open(ORIGIN, "w", encoding="utf-8") as f:
        json.dump({s: origin.get(s, "seed") for s in frames}, f)
    if adjs or not os.path.isfile(ADJ_LOG):          # keep the list from the run that found them
        old = []
        try:
            with open(ADJ_LOG, encoding="utf-8") as f:
                old = json.load(f)
        except Exception:
            pass
        seen = {(a["sym"], a["date"]) for a in adjs}
        with open(ADJ_LOG, "w", encoding="utf-8") as f:
            json.dump(adjs + [a for a in old if (a["sym"], a["date"]) not in seen], f)
    with open(SOURCE, "w", encoding="utf-8") as f:
        json.dump({"source": used, "time": int(time.time()), "symbols": len(frames),
                   "first": min((d.index[0] for d in frames.values()), default=pd.Timestamp("2000-01-01")).strftime("%Y-%m-%d"),
                   "last": max((d.index[-1] for d in frames.values()), default=pd.Timestamp("2000-01-01")).strftime("%Y-%m-%d")}, f)
    return frames


def source_info() -> dict:
    try:
        with open(SOURCE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def ltp(symbols: list[str], log=print) -> dict[str, float]:
    """Last traded prices from Dhan (empty dict when Dhan is not configured or refuses)."""
    if not dhan.enabled():
        return {}
    try:
        c = dhan.Client(log)
        return c.ltp(dhan.security_ids(list(dict.fromkeys(symbols + [INDEX])), log))
    except Exception as e:
        log(f"dhan ltp: {e}")
        return {}
