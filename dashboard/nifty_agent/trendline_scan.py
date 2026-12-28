"""
trendline_scan.py — runs the Invisible Trendlines RR2 port (trendlines.py) over the Nifty 200
on every 15-minute run of the Nifty 200 agent, and keeps a forward paper record.

Each run:
  * refreshes the 15-minute bars (state/data/m15.csv.gz; 60 days the first time, then 5 days);
  * re-simulates today's session (and the previous one, so a run missed after the close is
    caught up) for every stock, walk-forward, exactly as the script would have acted live;
  * keeps earlier sessions as recorded (closed trades are final);
  * writes the latest panel state of every stock (bias, action, support / resistance,
    coiled box, Gann square) for the screener table on the page.

Every trade also gets a "random twin": the same stock, side, stop distance and target distance
entered at a random 15-minute bar — the average of those is what the exits alone earn, so a
setup only "filters" well if its trades beat their twins over time.

Forward-only: the record starts at the first run (state/trendlines.json).
"""

from __future__ import annotations

import json
import os
import zlib

import numpy as np
import pandas as pd

from . import config, data, trendlines as TL

IST = "Asia/Kolkata"
STATE = os.path.join(config.STATE_DIR, "trendlines.json")
TRADES = os.path.join(config.REPORT_DIR, "tl_trades.csv")
SNAP = os.path.join(config.REPORT_DIR, "tl_snapshot.csv")
EVENTS = os.path.join(config.REPORT_DIR, "tl_events.csv")
STATUS = os.path.join(config.REPORT_DIR, "tl_status.json")
KEEP_BARS = 2200            # ~88 sessions of 15-min bars per stock are plenty for the 1500-bar script window


def _now():
    return pd.Timestamp.now(tz=IST)


def _start() -> pd.Timestamp:
    if os.path.isfile(STATE):
        with open(STATE) as f:
            return pd.Timestamp(json.load(f)["start"])
    t = _now().normalize()
    with open(STATE, "w") as f:
        json.dump({"start": t.isoformat()}, f)
    return t


def _in_session(now) -> bool:
    return now.weekday() < 5 and 9 * 60 + 15 <= now.hour * 60 + now.minute <= 16 * 60


# Nifty 50, Bank Nifty, WTI crude and natural gas futures: kept in the caches for index / commodity tests
INDICES = ["^NSEI", "^NSEBANK", "CL=F", "NG=F"]


def _index_hourly(now, fetch, log):
    """1-hour index bars: two years the first time, then the last 5 days on each fetching run."""
    cached = data._load("h1_index", intraday=True)
    missing = [s for s in INDICES if s not in cached]
    if missing:
        log(f"trendlines: fetching 2 years of 1-hour bars for {missing}")
        data.intraday(INDICES, "60m", "730d", "h1_index", keep_days=800, log=log)
    elif fetch:
        data.intraday(INDICES, "60m", "5d", "h1_index", keep_days=800, log=log)


def _bars(syms, now, force, log):
    try:
        _index_hourly(now, force or _in_session(now), log)
    except Exception as e:                     # index data must never stop the scan
        log(f"trendlines: index bars failed: {type(e).__name__}: {e}")
    syms = list(syms) + INDICES
    cached = data._load("m15", intraday=True)
    try:
        if any(i not in cached for i in INDICES):         # first time: 60 days of index 15-min bars
            log("trendlines: fetching 60 days of 15-minute index bars")
            fresh = data.download(INDICES, log=log, period="60d", interval="15m")
            for s_, d_ in fresh.items():
                d_ = d_.copy()
                d_.index = (d_.index.tz_localize("UTC") if d_.index.tz is None else d_.index).tz_convert(IST)
                cached[s_] = d_
            data._save("m15", cached)
    except Exception as e:
        log(f"trendlines: index 15-min backfill failed: {type(e).__name__}: {e}")
    last = max((d.index.max() for d in cached.values() if len(d)), default=None)
    if last is None or (now - last) > pd.Timedelta(days=5):
        log("trendlines: fetching 60 days of 15-minute bars")
        return data.intraday(syms, "15m", "60d", "m15", log=log)
    if force or _in_session(now):
        return data.intraday(syms, "15m", "5d", "m15", log=log)
    return cached


def _rng(sym, day):
    return np.random.default_rng(zlib.crc32(f"{sym}|{day}".encode()))


def update(cfg: dict, force: bool = False, log=print) -> None:
    if not cfg.get("trendlines_enabled", True):
        # the scan is off; keep collecting Nifty / Bank Nifty / crude / natural gas bars for tests
        now = _now()
        fetch = force or _in_session(now)
        try:
            _index_hourly(now, fetch, log)
            if fetch:
                cached = data._load("m15", intraday=True)
                stock_only = [s for s in cached if s not in INDICES]
                fresh = data.intraday(INDICES, "15m", "5d", "m15", log=log)
                if stock_only:
                    log(f"trendlines: dropped 15-min stock bars ({len(stock_only)} stocks) — scan is off")
        except Exception as e:
            log(f"trendlines: index bars failed: {type(e).__name__}: {e}")
        return
    now = _now()
    t0 = _start()
    syms = config.universe(cfg)
    m15 = _bars(syms, now, force, log)
    cost = cfg["intraday_cost_per_side"]
    rows, evs, snaps, done_days, done = [], [], [], set(), set()
    for sym in syms:
        bars = m15.get(sym)
        if bars is None or len(bars) < 500:
            continue
        bars = data.complete_bars(bars, 15, now).tail(KEEP_BARS)
        if len(bars) < 500:
            continue
        S = TL.Stock(sym, bars)
        sess = [k for k in range(len(S.sess)) if S.date[S.sess[k][0]] >= t0.date()][-2:]
        for k in sess:
            day = S.date[S.sess[k][0]]
            tr, ev, sn = TL.run_session(S, k, cost=cost, rng=_rng(sym, day))
            done_days.add(str(day))
            done.add((str(day), sym))
            for x in tr:
                x["date"] = str(day)
            rows += tr
            evs += ev
            if k == len(S.sess) - 1 and sn:
                snaps.append(sn)
    new = pd.DataFrame(rows)
    keep = ["date", "sym", "engine", "side", "signal_ts", "entry_ts", "fill", "stop", "target", "rr", "exit_ts", "exit",
            "outcome", "status", "R", "random_R", "risk_pct", "why"]
    if not new.empty:
        new = new[[c for c in keep if c in new.columns]]
    try:
        old = pd.read_csv(TRADES)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        old = pd.DataFrame(columns=keep)
    if not old.empty and done:
        key = list(zip(old["date"].astype(str), old["sym"]))
        old = old[[k not in done for k in key]]                     # those stock-sessions were just re-simulated
    allt = pd.concat([x for x in (old, new) if not x.empty], ignore_index=True) if (not old.empty or not new.empty) else pd.DataFrame(columns=keep)
    if not allt.empty:
        allt = allt.sort_values(["signal_ts", "sym", "engine"], kind="stable")
    allt.to_csv(TRADES, index=False)
    sn = pd.DataFrame(snaps)
    sn.to_csv(SNAP, index=False)
    ev = pd.DataFrame(evs)
    if not ev.empty:
        ev = ev[ev["ts"] >= (now.normalize() - pd.Timedelta(days=7))]
    try:
        oldev = pd.read_csv(EVENTS)
        oldev = oldev[~pd.to_datetime(oldev["ts"], utc=True).dt.tz_convert(IST).dt.date.astype(str).isin(done_days)]
    except (FileNotFoundError, pd.errors.EmptyDataError, KeyError):
        oldev = pd.DataFrame()
    ev = pd.concat([x for x in (oldev, ev) if not x.empty], ignore_index=True) if (not oldev.empty or not ev.empty) else pd.DataFrame()
    if not ev.empty:
        ev["ts"] = pd.to_datetime(ev["ts"], utc=True).dt.tz_convert(IST)
        ev = ev[ev["ts"] >= now - pd.Timedelta(days=10)].sort_values("ts")
    ev.to_csv(EVENTS, index=False)
    last_bar = max((pd.Timestamp(x) for x in sn["ts"]), default=None) if not sn.empty else None
    with open(STATUS, "w") as f:
        json.dump({"start": t0.isoformat(), "updated": now.isoformat(), "stocks": int(len(sn)),
                   "last_bar": None if last_bar is None else last_bar.isoformat(),
                   "sessions_done": sorted(done_days)}, f)
    log(f"trendlines: {len(sn)} stocks scanned, {len(new)} trades in {sorted(done_days)}, {len(allt)} on record")
