"""
paper.py — forward-only paper record of the swing system, one book per page (Nifty 500, F&O).

The clock starts at the first daily run. Every run after a close:
  1. updates the book's pending and open trades on the new daily bars, with exactly the backtest's rules:
     entry at the open after the signal, stop fixed at the signal, target 3 x risk, exit after 40 trading days at the
     latest, a gap through the stop fills at the open; delivery costs on every round trip;
  2. adds today's buy-list signals (market filter on) while fewer than 10 trades are pending or open, strongest vs
     Nifty first — the same slot rule as the backtest portfolio.
Nothing is ever recomputed from history, so after a few months the page shows what the rules did live, next to what
the 10-year backtest said they would do.

Telegram (optional): new paper buys and closed trades are sent once each, with the same bot secrets as the other
agents (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID).
"""

from __future__ import annotations

import json
import os
import urllib.request

import numpy as np
import pandas as pd

from . import config, strategies as S

PAGES = {"nifty500": "https://pankygr8.github.io/tradingview-mcp-jackson/nifty500/",
         "fno": "https://pankygr8.github.io/tradingview-mcp-jackson/fno/"}
SENT = os.path.join(config.REPORT_DIR, "alerts_sent.json")


def _path(name):
    return os.path.join(config.REPORT_DIR, name, "paper.json")


def load(name) -> dict:
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"start": None, "trades": [], "no_slot": 0}


def save(name, book):
    os.makedirs(os.path.dirname(_path(name)), exist_ok=True)
    with open(_path(name), "w", encoding="utf-8") as f:
        json.dump(book, f, indent=1, default=str)


def _walk(t: dict, d: pd.DataFrame, cost: float, maxd: int = 40) -> dict:
    """Bring one trade up to date on daily bars `d` (index = dates)."""
    after = d[d.index > pd.Timestamp(t["signal_date"])]
    if after.empty:
        return t                                                   # still waiting for the next open
    e = float(after.Open.iloc[0])
    stop = float(t["stop"])
    if e <= stop:                                                  # opened under the stop: the rule would not buy
        return {**t, "status": "skipped", "note": "opened under the stop", "entry_date": after.index[0].strftime("%Y-%m-%d"),
                "entry": round(e, 2)}
    r = e - stop
    f = {"o": after.Open.values, "h": after.High.values, "l": after.Low.values, "c": after.Close.values,
         "atr": np.zeros(len(after)), "n": len(after)}
    j, px = S.follow(f, 0, stop, "rr3_40")
    done = not (j == len(after) - 1 and j + 1 < maxd and abs(px - f["c"][j]) < 1e-9)
    g = px / e - 1
    out = {**t, "entry_date": after.index[0].strftime("%Y-%m-%d"), "entry": round(e, 2), "target": round(e + 3 * r, 2),
           "last_date": after.index[j].strftime("%Y-%m-%d"), "last": round(float(px), 2), "days": int(j + 1),
           "net": round((g - cost) * 100, 2), "R": round((g - cost) * e / r, 2)}
    if done:
        why = "target" if px >= e + 3 * r - 1e-9 else "stop" if px <= stop + 1e-9 or f["o"][j] <= stop else "40 days"
        out.update(status="closed", exit_reason=why, exit_date=after.index[j].strftime("%Y-%m-%d"))
    else:
        out["status"] = "open"
    return out


def update(name: str, radar: dict, frames: dict, cfg: dict) -> tuple[dict, list[str]]:
    """Returns the book and the Telegram lines for events that happened in this run."""
    book = load(name)
    if not book.get("start"):
        book["start"] = radar.get("date")
    events = []
    cost = cfg["cost_round_trip"]
    trades = []
    for t in book["trades"]:
        if t["status"] in ("pending", "open") and t["sym"] in frames:
            new = _walk(t, S.clean(frames[t["sym"]]), cost)
            if t["status"] == "pending" and new["status"] in ("open", "closed"):
                events.append(f"📥 bought {t['sym']} at the open {new['entry_date']}: {new['entry']:,.2f} · stop {new['stop']:,.2f} · "
                              f"target {new['target']:,.2f}")
            if new["status"] == "closed":
                events.append(f"{'✅' if new['R'] > 0 else '❌'} closed {t['sym']} ({new['exit_reason']}) {new['entry']:,.2f} → "
                              f"{new['last']:,.2f} · {new['R']:+.2f}R · {new['net']:+.2f}%")
            if new["status"] == "skipped":
                events.append(f"⏭ {t['sym']} not bought: opened under the stop")
            t = new
        trades.append(t)
    have = {(t["sym"], t["signal_date"]) for t in trades}
    holding = {t["sym"] for t in trades if t["status"] in ("pending", "open")}   # one trade per stock, as in the backtest
    busy = len([t for t in trades if t["status"] in ("pending", "open")])
    if radar.get("mkt_up"):
        for s in radar.get("signals", []):                         # already sorted strongest vs Nifty first
            key = (s["sym"], radar["date"])
            if key in have or s["sym"] in holding:
                continue
            if busy >= cfg["system_slots"]:
                book["no_slot"] = book.get("no_slot", 0) + 1
                continue
            trades.append({"sym": s["sym"], "signal_date": radar["date"], "signal_close": s["close"], "stop": s["stop"],
                           "rs63": s["rs63"], "status": "pending"})
            busy += 1
            holding.add(s["sym"])
            r = s["close"] - s["stop"]
            events.append(f"🟢 BUY {s['sym']} at the next open (signal close {s['close']:,.2f}) · stop {s['stop']:,.2f} · "
                          f"target ≈{s['close'] + 3 * r:,.2f} · risk {s['risk_pct']:.1f}% · qty≈{int(cfg['risk_per_trade_inr'] // r) if r > 0 else 0}")
    book["trades"] = trades
    book["updated"] = radar.get("date")
    save(name, book)
    return book, events


def summary(book: dict, backtest_trades: pd.DataFrame | None = None) -> dict:
    closed = [t for t in book.get("trades", []) if t["status"] == "closed"]
    out = {"start": book.get("start"), "closed": len(closed), "open": sum(t["status"] == "open" for t in book.get("trades", [])),
           "pending": sum(t["status"] == "pending" for t in book.get("trades", [])), "no_slot": book.get("no_slot", 0)}
    if closed:
        R = np.array([t["R"] for t in closed])
        out.update(win=round(float((R > 0).mean() * 100), 1), avgR=round(float(R.mean()), 2), totR=round(float(R.sum()), 1),
                   avg_net=round(float(np.mean([t["net"] for t in closed])), 2))
    if backtest_trades is not None and len(backtest_trades):
        b = backtest_trades[backtest_trades.mkt_up & ~backtest_trades.open.astype(bool)]
        if len(b):
            out.update(bt_win=round(float((b.R > 0).mean() * 100), 1), bt_avgR=round(float(b.R.mean()), 2),
                       bt_avg_net=round(float(b.net.mean()), 2), bt_n=int(len(b)))
    return out


def notify(events_by_page: dict[str, list[str]], log=print) -> None:
    """One Telegram message per run with every new event; each event is sent once."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    try:
        with open(SENT, encoding="utf-8") as f:
            sent = set(json.load(f))
    except Exception:
        sent = set()
    parts, keys = [], []
    for name, evs in events_by_page.items():
        new = [e for e in evs if f"{name}|{e}" not in sent]
        if new:
            parts.append(("📈 Nifty 500 swing (paper)" if name == "nifty500" else "📈 F&O swing (paper)") + "\n" +
                         "\n".join(new[:20]) + (f"\n…and {len(new) - 20} more" if len(new) > 20 else "") + f"\n{PAGES[name]}")
            keys += [f"{name}|{e}" for e in new]
    if not parts:
        return
    if not token or not chat:
        log("alerts: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set — skipped")
        return
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=json.dumps({"chat_id": chat, "text": "\n\n".join(parts)[:4000],
                                                      "disable_web_page_preview": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()
        log(f"alerts: sent {len(keys)} event(s)")
    except Exception as e:
        log(f"alerts: send failed — {type(e).__name__}: {str(e)[:120]}")
        return                                                     # not marked as sent: retried next run
    with open(SENT, "w", encoding="utf-8") as f:
        json.dump(sorted(sent | set(keys))[-2000:], f)
