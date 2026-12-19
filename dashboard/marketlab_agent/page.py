"""
page.py — the Nifty 500 and F&O swing pages (nifty500/index.html and fno/index.html on the data branch),
in the same style as the Nifty 200 page.
"""

from __future__ import annotations

import html
import json
import os
import time

import pandas as pd

from . import config, data, paper, universe
from .strategies import EXIT_NAMES

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#14171c;--mute:#5b6472;--line:#e3e6eb;--pos:#127a4a;--neg:#b42318;--acc:#2754c5;--chip:#eef2fb;--warn:#8a5a00}
@media (prefers-color-scheme:dark){:root{--bg:#0f1216;--card:#171b21;--ink:#e7eaee;--mute:#98a2b3;--line:#262c35;--pos:#47c38a;--neg:#f27c70;--acc:#7da2ff;--chip:#1e2633;--warn:#e0b04a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1280px;margin:0 auto;padding:24px 16px 64px}h1{font-size:22px;margin:0 0 4px}h2{font-size:18px;margin:34px 0 6px;padding-top:10px;border-top:2px solid var(--line)}
h3{font-size:14px;margin:20px 0 6px}.sub,.note{color:var(--mute)}.note{font-size:12.5px;max-width:940px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{font-size:12px;color:var(--mute);font-weight:600}td.l,th.l{text-align:left}tr:last-child td{border-bottom:0}
.pos{color:var(--pos)}.neg{color:var(--neg)}.warn{color:var(--warn)}.chip{display:inline-block;padding:1px 8px;border-radius:99px;background:var(--chip);font-size:12px}
.rec{background:var(--pos);color:#fff}.bad{background:var(--neg);color:#fff}nav a{color:var(--acc);text-decoration:none;margin-right:14px;font-weight:600}
.jump a{color:var(--acc);margin-right:12px}details summary{cursor:pointer;color:var(--acc);margin:8px 0}
.kpis{display:flex;flex-wrap:wrap;gap:10px;margin:10px 0}.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:150px}
.kpi b{display:block;font-size:20px}.kpi span{color:var(--mute);font-size:12px}svg text{fill:var(--mute);font-size:11px}
"""
NAV = ('<nav><a href="../index.html">Leaderboard</a><a href="../daily.html">Daily results</a>'
       '<a href="../nifty200/index.html">Nifty 200</a><a href="../nifty500/index.html">Nifty 500</a>'
       '<a href="../fno/index.html">F&amp;O</a><a href="../gannsquare/index.html">Gann Square</a>'
       '<a href="../crypto/index.html">Crypto</a></nav>')
TITLES = {"nifty500": "Nifty 500 · Market Lab swing system", "fno": "F&O stocks · Market Lab swing system"}


def _f(v, nd=2, signed=False):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "–"
    if pd.isna(v):
        return "–"
    return f"{v:+,.{nd}f}" if signed else f"{v:,.{nd}f}"


def _c(v):
    try:
        return "pos" if float(v) > 0 else "neg" if float(v) < 0 else ""
    except (TypeError, ValueError):
        return ""


def _table(head, rows, left=(0,)):
    h = "".join(f"<th class='{'l' if i in left else ''}'>{x}</th>" for i, x in enumerate(head))
    if not rows:
        rows = [f"<tr><td class='l' colspan='{len(head)}'>none</td></tr>"]
    return f"<div class='card'><table><tr>{h}</tr>{''.join(rows)}</table></div>"


def _e(s):
    return html.escape(str(s))


def _read(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _qty(close, stop, risk_inr):
    r = float(close) - float(stop)
    return int(risk_inr // r) if r > 0 else 0


def _svg(series: list[tuple[str, list, str]], w=1180, h=300) -> str:
    """Equity curves (each starts at 100) on a log scale."""
    import math
    pts = [p for _, s, _ in series for p in s]
    if not pts:
        return ""
    dates = sorted({p[0] for p in pts})
    di = {d: i for i, d in enumerate(dates)}
    lo, hi = min(p[1] for p in pts), max(p[1] for p in pts)
    lo, hi = math.log(max(lo, 1e-6)), math.log(max(hi, 1e-6))
    pad, top = 44, 12
    x = lambda d: pad + (w - pad - 8) * di[d] / max(1, len(dates) - 1)
    y = lambda v: top + (h - top - 26) * (1 - (math.log(max(v, 1e-6)) - lo) / max(1e-9, hi - lo))
    out = [f"<svg viewBox='0 0 {w} {h}' width='100%' role='img' aria-label='Equity curves'>"]
    for v in (50, 100, 200, 400, 800, 1600):
        if lo <= math.log(v) <= hi:
            out.append(f"<line x1='{pad}' x2='{w - 8}' y1='{y(v):.1f}' y2='{y(v):.1f}' stroke='currentColor' stroke-opacity='.12'/>"
                       f"<text x='4' y='{y(v) + 4:.1f}'>{v}</text>")
    for yr in sorted({d[:4] for d in dates}):
        d0 = next(d for d in dates if d.startswith(yr))
        out.append(f"<text x='{x(d0):.1f}' y='{h - 6}'>{yr}</text>")
    for name, s, col in series:
        step = max(1, len(s) // 600)
        path = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in s[::step] + [s[-1]])
        out.append(f"<polyline fill='none' stroke='{col}' stroke-width='{2 if name == 'System' else 1.4}' points='{path}'/>")
    legend = " ".join(f"<span style='color:{c}'>■</span> {_e(n)}" for n, _, c in series)
    return "".join(out) + f"</svg><div class='note'>{legend} · log scale, each starts at 100</div>"


def _signals(rad, ind, cfg, ltp):
    rows = []
    for s in rad.get("signals", []):
        lp = ltp.get(s["sym"])
        rows.append(f"<tr><td class='l'><b>{_e(s['sym'])}</b></td><td class='l'>{_e(ind.get(s['sym'], ''))}</td>"
                    f"<td>{_f(s['close'])}</td><td>{_f(lp) if lp else '–'}</td><td>{_f(s['stop'])}</td><td>{_f(s['target'])}</td>"
                    f"<td>{_f(s['risk_pct'], 1)}%</td><td class='{_c(s['rs63'])}'>{_f(s['rs63'], 1, True)}</td>"
                    f"<td>{_qty(s['close'], s['stop'], cfg['risk_per_trade_inr'])}</td></tr>")
    return _table(["Stock", "Sector", "Close", "Live", "Stop", "Target 3R", "Risk", "RS vs Nifty (3m)", "Qty*"], rows, (0, 1))


def _forming(rad, ind, ltp, n=40):
    rows = []
    for s in rad.get("forming", [])[:n]:
        lp = ltp.get(s["sym"])
        gap = (s["trigger"] / lp - 1) * 100 if lp else None
        rows.append(f"<tr><td class='l'><b>{_e(s['sym'])}</b></td><td class='l'>{_e(ind.get(s['sym'], ''))}</td>"
                    f"<td>{_f(s['close'])}</td><td>{_f(lp) if lp else '–'}</td><td><b>{_f(s['trigger'])}</b></td>"
                    f"<td>{_f(gap if gap is not None else s['dist_pct'], 2)}%</td><td>{_f(s['stop'])}</td><td>{_f(s['target'])}</td>"
                    f"<td>{_f(s['risk_pct'], 1)}%</td><td>{_f(s['vol_need'], 0)}</td><td>{_f(s['from_high'], 1)}%</td>"
                    f"<td class='{_c(s['rs63'])}'>{_f(s['rs63'], 1, True)}</td></tr>")
    return _table(["Stock", "Sector", "Close", "Live", "Trigger", "To trigger", "Stop", "Target 3R", "Risk", "Volume needed",
                   "From 52w high", "RS (3m)"], rows, (0, 1))


def _metrics_table(sysd):
    rows = []
    for k, name in (("metrics", "<b>System</b> (market filter on)"), ("nofilter", "Same rule, no market filter"),
                    ("nifty", "Nifty 50"), ("ew", "Equal-weight universe")):
        m = sysd.get(k) or {}
        rows.append(f"<tr><td class='l'>{name}</td><td class='{_c(m.get('cagr'))}'>{_f(m.get('cagr'), 1, True)}%</td>"
                    f"<td class='neg'>{_f(m.get('maxdd'), 1)}%</td><td>{_f(m.get('sharpe'), 2)}</td>"
                    f"<td class='{_c(m.get('total'))}'>{_f(m.get('total'), 0, True)}%</td></tr>")
    t1 = _table(["", "CAGR", "Worst drawdown", "Sharpe", "Total"], rows)
    yrs = sorted({y for k in ("metrics", "nifty", "ew") for y in (sysd.get(k) or {}).get("years", {})})
    rows = []
    for k, name in (("metrics", "System"), ("nifty", "Nifty 50"), ("ew", "Equal-weight")):
        yv = (sysd.get(k) or {}).get("years", {})
        rows.append(f"<tr><td class='l'>{name}</td>" + "".join(
            f"<td class='{_c(yv.get(str(y), yv.get(y)))}'>{_f(yv.get(str(y), yv.get(y)), 1, True)}</td>" for y in yrs) + "</tr>")
    t2 = _table([""] + [str(y) for y in yrs], rows)
    return t1, t2


def _leaderboard(best: pd.DataFrame):
    rows = []
    ycols = sorted(c for c in best.columns if c.startswith("y") and c[1:].isdigit())
    for r in best.itertuples():
        chip = "<span class='chip rec'>beats universe</span>" if r.works else "<span class='chip'>no edge</span>"
        rows.append(f"<tr><td class='l'><b>{_e(r.strat)}</b></td><td class='l'>{_e(EXIT_NAMES.get(r.exit, r.exit))}</td>"
                    f"<td>{int(r.n):,}</td><td>{_f(r.win, 1)}</td><td class='{_c(r.net)}'>{_f(r.net, 2, True)}</td>"
                    f"<td class='{_c(r.R)}'>{_f(r.R, 2, True)}</td><td>{_f(r.days, 1)}</td>"
                    f"<td class='{_c(r.excess)}'>{_f(r.excess, 2, True)}</td><td class='{_c(r.IS)}'>{_f(r.IS, 2, True)}</td>"
                    f"<td class='{_c(r.OOS)}'>{_f(r.OOS, 2, True)} <span class='sub'>({int(r.OOS_n) if pd.notna(r.OOS_n) else 0})</span></td>"
                    f"<td>{_f(r.t, 1)}</td><td>{int(r.yrs_pos)}/{int(r.yrs_n)}</td><td class='l'>{chip}</td></tr>")
    t = _table(["Strategy", "Best exit", "Trades", "Win %", "Net %/trade", "R/trade", "Days", "Excess %", "Before cut",
                "After cut (n)", "t-stat", "Years +", "Verdict"], rows, (0, 1, 12))
    yrows = [f"<tr><td class='l'>{_e(r.strat)}</td>" + "".join(
        f"<td class='{_c(getattr(r, c))}'>{_f(getattr(r, c), 2, True)}</td>" for c in ycols) + "</tr>" for r in best.itertuples()]
    return t, _table(["Net % per trade by entry year"] + [c[1:] for c in ycols], yrows)


def _profile(prof):
    parts = []
    for title, rows in prof.items():
        if title == "best":
            continue
        rr = [f"<tr><td class='l'>{_e(x['k'])}</td><td>{x['n']}</td><td>{_f(x['win'], 1)}</td>"
              f"<td class='{_c(x['avg'])}'>{_f(x['avg'], 2, True)}</td></tr>" for x in rows]
        parts.append(f"<h3>{_e(title)}</h3>" + _table(["", "Trades", "Win %", "Net %/trade"], rr))
    best = prof.get("best") or []
    rr = [f"<tr><td class='l'><b>{_e(x['sym'])}</b></td><td class='l'>{_e(x['sector'])}</td><td>{x['n']}</td>"
          f"<td>{_f(x['win'], 0)}</td><td class='{_c(x['avg'])}'>{_f(x['avg'], 2, True)}</td><td class='{_c(x['tot'])}'>{_f(x['tot'], 1, True)}</td></tr>"
          for x in best]
    parts.append("<h3>Stocks where it worked best (4+ trades — a watchlist, not a promise)</h3>"
                 + _table(["Stock", "Sector", "Trades", "Win %", "Avg net %", "Total net %"], rr, (0, 1)))
    return "".join(parts)


def _paper(name, d):
    book = paper.load(name)
    bt = None
    p = os.path.join(d, "system_trades.csv")
    if os.path.isfile(p):
        bt = pd.read_csv(p)
        bt["open"] = bt["open"].astype(str).str.lower().eq("true")
        bt["mkt_up"] = bt["mkt_up"].astype(str).str.lower().eq("true")
    s = paper.summary(book, bt)
    if not s.get("start"):
        return ""
    kp = (f"<div class='kpis'><div class='kpi'><b>{s['closed']}</b><span>closed since {_e(s['start'])}</span></div>"
          f"<div class='kpi'><b>{s['open']} + {s['pending']}</b><span>open + buy at next open</span></div>"
          f"<div class='kpi'><b class='{_c(s.get('avgR'))}'>{_f(s.get('avgR'), 2, True)}R</b><span>avg per closed trade "
          f"(backtest {_f(s.get('bt_avgR'), 2, True)}R)</span></div>"
          f"<div class='kpi'><b>{_f(s.get('win'), 0)}%</b><span>win rate (backtest {_f(s.get('bt_win'), 0)}%)</span></div>"
          f"<div class='kpi'><b class='{_c(s.get('totR'))}'>{_f(s.get('totR'), 1, True)}R</b><span>total</span></div></div>")
    rows = []
    order = {"pending": 0, "open": 1, "closed": 2, "skipped": 3}
    for t in sorted(book["trades"], key=lambda x: (order.get(x["status"], 9), x.get("signal_date", "")), reverse=False)[:200]:
        st = {"pending": "<span class='chip'>buy at next open</span>", "open": "<span class='chip rec'>open</span>",
              "skipped": f"<span class='chip'>{_e(t.get('note', 'skipped'))}</span>"}.get(t["status"], _e(t.get("exit_reason", "closed")))
        rows.append(f"<tr><td class='l'><b>{_e(t['sym'])}</b></td><td>{_e(t['signal_date'])}</td><td>{_e(t.get('entry_date', '–'))}</td>"
                    f"<td>{_f(t.get('entry'))}</td><td>{_f(t['stop'])}</td><td>{_f(t.get('target'))}</td>"
                    f"<td>{_f(t.get('last'))}</td><td>{t.get('days', '–')}</td><td class='{_c(t.get('net'))}'>{_f(t.get('net'), 2, True)}</td>"
                    f"<td class='{_c(t.get('R'))}'>{_f(t.get('R'), 2, True)}</td><td class='l'>{st}</td></tr>")
    return (f"<h2 id='paper'>Paper record — live since {_e(s['start'])}</h2>"
            f"<p class='note'>Forward-only: every buy-list signal (market filter on) is logged on the day it fires and followed on the "
            f"real daily bars with the backtest's rules — buy at the next open, stop fixed, target 3R, out after 40 days, at most 10 "
            f"open at once (signals skipped for lack of a slot: {s['no_slot']}). Nothing here is recomputed later. "
            f"Compare it with the backtest ({s.get('bt_n', 0):,} trades, {_f(s.get('bt_avg_net'), 2, True)}% per trade) after a few months; "
            f"a few dozen trades are still mostly luck.</p>"
            + kp + _table(["Stock", "Signal", "Bought", "Entry", "Stop", "Target", "Last / exit", "Days", "Net %", "R", "Status"], rows))


def render(name: str, cfg: dict | None = None) -> str:
    cfg = cfg or config.load()
    d = os.path.join(config.REPORT_DIR, name)
    rad = _read(os.path.join(d, "radar.json"), {})
    sysd = _read(os.path.join(d, "system.json"), {})
    prof = _read(os.path.join(d, "profile.json"), {})
    trades = _read(os.path.join(d, "trades_live.json"), {"open": [], "recent": []})
    ltp_all = _read(os.path.join(config.REPORT_DIR, "ltp.json"), {})
    ltp = ltp_all.get("prices", {})
    best = pd.read_csv(os.path.join(d, "leaderboard.csv")) if os.path.isfile(os.path.join(d, "leaderboard.csv")) else pd.DataFrame()
    ind = universe.industries()
    um, src = universe.meta(), data.source_info()
    adjs = _read(data.ADJ_LOG, [])
    n_stocks = rad.get("n_stocks", 0)
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    up = rad.get("mkt_up")
    regime = (f"<span class='chip rec'>Nifty {_f(rad.get('nifty'), 0)} above its 200-day average {_f(rad.get('nifty_200'), 0)}: the system may buy</span>"
              if up else f"<span class='chip bad'>Nifty {_f(rad.get('nifty'), 0)} below its 200-day average {_f(rad.get('nifty_200'), 0)}: "
                         f"the system takes no new trades</span>") if up is not None else ""
    ulist = um.get(name if name == "fno" else "nifty500", {})
    ltp_note = (f"Live prices from Dhan at {pd.Timestamp(ltp_all['time'], unit='s', tz='UTC').tz_convert('Asia/Kolkata'):%d %b %H:%M} IST."
                if ltp_all.get("time") else "Live prices appear here when a Dhan login is configured.")
    sm = sysd.get("metrics") or {}
    kpis = "".join(f"<div class='kpi'><b class='{c}'>{v}</b><span>{k}</span></div>" for k, v, c in (
        ("System CAGR since " + cfg["backtest_start"][:4], f"{_f(sm.get('cagr'), 1, True)}%", _c(sm.get("cagr"))),
        ("Nifty 50 CAGR", f"{_f((sysd.get('nifty') or {}).get('cagr'), 1, True)}%", ""),
        ("Worst drawdown", f"{_f(sm.get('maxdd'), 1)}%", "neg"),
        ("System trades · win %", f"{sysd.get('trades', 0):,} · {_f(sysd.get('win'), 0)}%", ""),
        ("Signals today", str(len(rad.get("signals", []))), ""), ("Forming", str(len(rad.get("forming", []))), "")))
    t_metrics, t_years = _metrics_table(sysd)
    t_lead, t_lead_years = _leaderboard(best) if len(best) else ("<p class='note'>Run the backtest.</p>", "")
    curves = _svg([("System", sysd.get("curve", []), "#2754c5"), ("Nifty 50", sysd.get("curve_nifty", []), "#c05621"),
                   ("Equal-weight universe", sysd.get("curve_ew", []), "#8a94a6")]) if sysd.get("curve") else ""
    open_rows = [f"<tr><td class='l'><b>{_e(t['sym'])}</b></td><td>{t['d_in']}</td><td>{t['days']}</td><td>{_f(t['entry'])}</td>"
                 f"<td>{_f(t['stop'])}</td><td>{_f(t['target'])}</td><td>{_f(ltp.get(t['sym']) or t['last'])}</td>"
                 f"<td class='{_c(t['net'])}'>{_f(t['net'], 2, True)}</td><td class='{_c(t['R'])}'>{_f(t['R'], 2, True)}</td></tr>"
                 for t in trades["open"]]
    rec_rows = [f"<tr><td class='l'>{_e(t['sym'])}</td><td>{t['d_in']}</td><td>{t['d_out']}</td><td>{t['days']}</td>"
                f"<td>{_f(t['entry'])}</td><td>{_f(t['last'])}</td><td class='{_c(t['net'])}'>{_f(t['net'], 2, True)}</td>"
                f"<td class='{_c(t['R'])}'>{_f(t['R'], 2, True)}</td></tr>" for t in trades["recent"]]
    other_rows = [f"<tr><td class='l'><b>{_e(s['sym'])}</b></td><td class='l'>{_e(s['strat'])}</td><td class='l'>{_e(EXIT_NAMES.get(s['exit'], s['exit']))}</td>"
                  f"<td>{_f(s['close'])}</td><td>{_f(s['stop'])}</td><td>{_f(s['target']) if s.get('target') else '–'}</td>"
                  f"<td>{_f(s['risk_pct'], 1)}%</td><td class='{_c(s['rs63'])}'>{_f(s['rs63'], 1, True)}</td>"
                  f"<td>{_qty(s['close'], s['stop'], cfg['risk_per_trade_inr'])}</td></tr>" for s in rad.get("other", [])]
    other_names = sorted({s["strat"] for s in rad.get("other", [])})
    paper_html = _paper(name, d)
    upd = f"{pd.Timestamp(src['time'], unit='s', tz='UTC').tz_convert('Asia/Kolkata'):%d %b %Y %H:%M} IST" if src.get("time") else "–"
    title = TITLES[name]
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)}</title><style>{CSS}</style></head><body><main>
{NAV}
<h1>{_e(title)}</h1>
<div class="sub">{n_stocks} stocks ({'F&amp;O list' if name == 'fno' else 'Nifty 500'} from NSE: {_e(ulist.get('source', 'snapshot'))}) ·
daily bars to {_e(rad.get('date', '–'))} · prices: {_e(src.get('source', 'cached prices'))} · updated {upd}</div>
<p>{regime}</p>
<div class="kpis">{kpis}</div>
<div class="jump"><a href="#paper">Paper record</a><a href="#today">Buy list</a><a href="#forming">Forming</a><a href="#other">Other signals</a><a href="#open">Open trades</a>
<a href="#system">System backtest</a><a href="#leader">23 strategies</a><a href="#where">Where it works</a><a href="#rules">Rules &amp; notes</a></div>

{paper_html}

<h2 id="today">Buy list — the system fired at the latest close</h2>
<p class="note">Buy at the next session's open (delivery). Stop and 3R target are fixed now; sell at the target, the stop, or after 40
trading days. Up to 10 positions of 10% each; when more trigger than there are free slots, take the strongest vs Nifty first.
{'' if up or up is None else '<b class=warn>Market filter is off today: the backtested system would not buy these.</b>'}
*Qty = shares for ₹{cfg['risk_per_trade_inr']:,} risk at the close; recompute at your actual fill. {_e(ltp_note)}</p>
{_signals(rad, ind, cfg, ltp)}

<h2 id="forming">Forming — tight near the 52-week high, waiting for the trigger</h2>
<p class="note">Becomes a signal on a daily <b>close above the trigger</b> on at least the volume shown (1.3× the 50-day average).
Sorted by distance to the trigger; the nearest {min(40, len(rad.get('forming', [])))} of {len(rad.get('forming', []))}.</p>
{_forming(rad, ind, ltp)}

<h2 id="other">Other strategies that passed the checks — signals at the latest close</h2>
<p class="note">Only strategies marked "beats universe" in the table below ({_e(', '.join(other_names)) or 'none fired today'}).
Each uses its own best exit. These are not part of the traded system.</p>
{_table(["Stock", "Strategy", "Exit", "Close", "Stop", "Target", "Risk", "RS (3m)", "Qty*"], other_rows, (0, 1, 2))}

<h2 id="open">System trades still open</h2>
<p class="note">Trades the rules took (market filter on) that have not hit their stop, target or 40-day limit by the latest close.</p>
{_table(["Stock", "Entered", "Days", "Entry", "Stop", "Target", "Last", "Net %", "R"], open_rows)}
<details><summary>Closed in the last {cfg['recent_days']} days ({len(rec_rows)}) ▸</summary>
{_table(["Stock", "Entered", "Exited", "Days", "Entry", "Exit", "Net %", "R"], rec_rows)}</details>

<h2 id="system">System backtest — ₹10 lakh, 10 slots, since {cfg['backtest_start'][:4]}</h2>
<p class="note">VCP tightening break · Nifty above its 200-day average · 3R or 40 days. Every trade pays {cfg['cost_round_trip'] * 100:.3f}%
round-trip delivery costs (STT, stamp, exchange, SEBI, DP, GST, slippage). Marked to market on daily closes.</p>
{t_metrics}
{curves}
<h3>Calendar-year returns, %</h3>
{t_years}

<h2 id="leader">All 23 Market Lab strategies — best exit each</h2>
<p class="note">Closed trades only, net of costs, one trade at a time per stock. <b>Excess</b> = return over the equal-weight universe for the
same days. <b>Before / after cut</b> = net % per trade before and after {cfg['oos_cut']} (nothing on this page was tuned on the later period).
"Beats universe" = excess ≥ 0.25% per trade, still positive after the cut, and net positive (Market Lab's test).</p>
{t_lead}
<details><summary>By entry year ▸</summary>{t_lead_years}</details>

<h2 id="where">Where the system worked best</h2>
<p class="note">The system's own closed trades (market filter on), grouped. Small groups are noisy.</p>
{_profile(prof)}

<h2 id="rules">Rules and notes</h2>
<ul class="note">
<li><b>Entry</b>: stock in an uptrend (close &gt; 200 SMA, 50 SMA &gt; 200 SMA, 20 EMA &gt; 50 SMA), within 8% of its 52-week high,
last 10 days' range under 3.6 ATR; close above the 10-day high on volume ≥ 1.3× the 50-day average. Buy next open.</li>
<li><b>Exit</b>: stop under the 10-day low (−0.3 ATR); target 3 × risk; at the latest after 40 trading days. A gap through the stop fills at the open.</li>
<li><b>Survivorship bias</b>: the test uses today's {'F&amp;O list' if name == 'fno' else 'Nifty 500'}. Stocks that left the index or were
delisted over 10 years are missing, which flatters every result here, including the equal-weight benchmark.</li>
<li><b>Data</b>: {_e(src.get('source', 'cached prices'))}, daily bars {_e(src.get('first', ''))} to {_e(src.get('last', ''))}.
{len(adjs)} split/bonus adjustments applied to unadjusted candles{': ' + _e(', '.join(f"{a['sym']} {a['date']} ÷{a['factor']}" for a in adjs[:30])) if adjs else ''}.
Trades within a few days of any one-day move over 35% are skipped.</li>
<li><b>New listings</b>: the buy list and the paper record need 260 days of history (52-week high), the backtest 400, as in
Market Lab. Stocks listed 1–1.5 years ago can therefore signal without being in the backtest.</li>
<li><b>Universe</b>: Nifty 500 from NSE Indices' constituent file, F&amp;O stocks from NSE's list of underlyings, refreshed every run
(snapshot of 19 Dec 2026 used when NSE blocks the download).</li>
<li>Rules from <a href="https://github.com/heysanjeevv/market-lab">heysanjeevv/market-lab</a> (MIT licence), ported to this site.</li>
<li><b>Educational, not investment advice.</b> Backtests are not promises; past results do not predict future returns.</li>
</ul>
<p class="note">Generated {now:%d %b %Y %H:%M} IST.</p>
</main></body></html>"""
    out = os.path.join(d, "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(body)
    return out
