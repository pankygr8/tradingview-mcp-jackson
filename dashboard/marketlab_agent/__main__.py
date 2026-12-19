"""
python -m marketlab_agent daily      refresh the NSE lists, update prices (Dhan, else Yahoo), backtest, scan, pages
python -m marketlab_agent live       last prices from Dhan for the buy list / forming / open trades, pages only
python -m marketlab_agent report     rebuild the pages from the saved results
python -m marketlab_agent backtest   backtest + scan + pages on the cached prices (no downloads)
  --seed FILE   start the price cache from an existing daily.csv.gz (e.g. the Nifty 200 cache) before updating
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

from . import config


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def _dump(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, default=str)


def analyse(frames, cfg):
    import pandas as pd
    from . import backtest as B, radar, universe
    nifty = frames.get("NIFTY")
    if nifty is None:
        raise SystemExit("no Nifty 50 history: cannot run the market filter")
    lists = universe.lists()
    stocks = {s: d for s, d in frames.items() if s != "NIFTY" and s in set(lists["all"])}
    log(f"backtest: {len(stocks)} stocks, 23 strategies x 7 exits ...")
    t0 = time.time()
    t = B.run_trades(stocks, nifty, cfg["cost_round_trip"], cfg["backtest_start"])
    log(f"backtest: {len(t):,} trades in {time.time() - t0:.0f}s")
    rad_all = None
    ind = universe.industries()
    for name in ("nifty500", "fno"):
        d = os.path.join(config.REPORT_DIR, name)
        os.makedirs(d, exist_ok=True)
        syms = set(lists[name]) & set(stocks)
        tu = t[t.sym.isin(syms)]
        sub = {s: stocks[s] for s in syms}
        _, C = B.panels(sub)
        ew = B.ew_index(C)
        full, best = B.leaderboard(tu, ew, cfg["oos_cut"])
        full.to_csv(os.path.join(d, "leaderboard_all_exits.csv"), index=False)
        best.to_csv(os.path.join(d, "leaderboard.csv"), index=False)
        sysd = B.system(tu, {**sub, "NIFTY": nifty}, nifty, cfg)
        _dump(os.path.join(d, "system.json"), sysd)
        _dump(os.path.join(d, "profile.json"), B.profile(tu, cfg, ind))
        cand = tu[(tu.strat == cfg["system_strategy"]) & (tu.exit == cfg["system_exit"])]
        cand.to_csv(os.path.join(d, "system_trades.csv"), index=False)
        working = [(r.strat, r.exit) for r in best.itertuples() if r.works]
        if rad_all is None:                      # scan once over every stock with every working strategy of either page
            rad_all = {"_work": set()}
        rad_all["_work"] |= set(working)
        _dump(os.path.join(d, "_working.json"), working)
        log(f"{name}: {len(syms)} stocks · system CAGR {sysd['metrics'].get('cagr')}% vs Nifty {sysd['nifty'].get('cagr')}% · "
            f"{int(best.works.sum())} of {len(best)} strategies beat the universe")
    from . import paper
    rad = radar.scan(stocks | {"NIFTY": nifty}, nifty, cfg, sorted(rad_all["_work"]))
    last = max(d.index[-1] for d in stocks.values())
    events = {}
    for name in ("nifty500", "fno"):
        d = os.path.join(config.REPORT_DIR, name)
        syms = set(lists[name]) & set(stocks)
        with open(os.path.join(d, "_working.json"), encoding="utf-8") as f:
            mine = {tuple(x) for x in json.load(f)}
        r = {**{k: v for k, v in rad.items() if k not in ("signals", "forming", "other")},
             "n_stocks": len(syms),
             "signals": [x for x in rad["signals"] if x["sym"] in syms],
             "forming": [x for x in rad["forming"] if x["sym"] in syms],
             "other": [x for x in rad["other"] if x["sym"] in syms and (x["strat"], x["exit"]) in mine]}
        _dump(os.path.join(d, "radar.json"), r)
        cand = pd.read_csv(os.path.join(d, "system_trades.csv"), parse_dates=["d_in", "d_out"])
        op, rc = radar.open_and_recent(cand, cfg, last)
        _dump(os.path.join(d, "trades_live.json"), {"open": op, "recent": rc})
        book, events[name] = paper.update(name, r, stocks, cfg)
        ps = paper.summary(book)
        log(f"{name}: {len(r['signals'])} signals, {len(r['forming'])} forming, {len(op)} open, {len(r['other'])} other signals · "
            f"paper since {ps['start']}: {ps['closed']} closed, {ps['open']} open, {ps['pending']} pending")
    paper.notify(events, log)


def live(cfg):
    from . import data
    syms = set()
    for name in ("nifty500", "fno"):
        d = os.path.join(config.REPORT_DIR, name)
        for f, key in (("radar.json", "signals"), ("radar.json", "forming"), ("trades_live.json", "open")):
            try:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    syms |= {x["sym"] for x in json.load(fh).get(key, [])}
            except Exception:
                pass
    px = data.ltp(sorted(syms), log)
    if px:
        _dump(os.path.join(config.REPORT_DIR, "ltp.json"), {"time": int(time.time()), "prices": px})
        log(f"live: {len(px)} prices from Dhan")
    else:
        log("live: no prices (Dhan not configured or refused)")


def report(cfg):
    from . import page
    for name in ("nifty500", "fno"):
        if os.path.isfile(os.path.join(config.REPORT_DIR, name, "radar.json")):
            log(f"page: {page.render(name, cfg)}")


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="marketlab_agent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["daily", "live", "report", "backtest"])
    ap.add_argument("--seed", help="existing daily.csv.gz to start the price cache from")
    a = ap.parse_args()
    cfg = config.load()
    from . import data, universe
    if a.seed and not os.path.isfile(data.CACHE):
        frames = data.load(a.seed)
        data.save(frames)
        log(f"seed: {len(frames)} symbols from {a.seed}")
    if a.cmd == "daily":
        universe.refresh(log)
        frames = data.update(universe.lists()["all"], cfg, log)
        analyse(frames, cfg)
        live(cfg)
    elif a.cmd == "backtest":
        analyse(data.load(), cfg)
    elif a.cmd == "live":
        live(cfg)
    report(cfg)


main()
