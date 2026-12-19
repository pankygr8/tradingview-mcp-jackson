"""page.py — the Nifty 200 page (nifty200/index.html on the dashboard): intraday + swing."""

from __future__ import annotations

import html
import json
import os

import numpy as np
import pandas as pd

from . import config, intraday, live, swing

IST = "Asia/Kolkata"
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
.rec{background:var(--pos);color:#fff}nav a{color:var(--acc);text-decoration:none;margin-right:14px;font-weight:600}
.jump a{color:var(--acc);margin-right:12px}details summary{cursor:pointer;color:var(--acc);margin:8px 0}
"""
NAV = ('<nav><a href="../index.html">Leaderboard</a><a href="../daily.html">Daily results</a>'
       '<a href="index.html">Nifty 200</a><a href="../nifty500/index.html">Nifty 500</a><a href="../fno/index.html">F&amp;O</a><a href="../gannsquare/index.html">Gann Square</a><a href="../crypto/index.html">Crypto</a></nav>')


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


def _t(ts, fmt="%d %b %H:%M"):
    if ts is None or (isinstance(ts, float) and pd.isna(ts)) or str(ts) in ("", "nan", "NaT", "None"):
        return "–"
    t = pd.Timestamp(ts)
    return (t.tz_convert(IST) if t.tzinfo else t).strftime(fmt)


def _table(head, rows, left=()):
    if not rows:
        return "<p class='note' style='padding:10px'>Nothing yet.</p>"
    h = "".join(f"<th class='{'l' if i in left else ''}'>{x}</th>" for i, x in enumerate(head))
    return f"<div class='card'><table><tr>{h}</tr>{''.join(rows)}</table></div>"


def _read(p):
    return pd.read_csv(p) if os.path.isfile(p) and os.path.getsize(p) > 5 else pd.DataFrame()


def _sym(s):
    return html.escape(str(s).replace(".NS", ""))


def _status(t):
    if t.status == "pending":
        return "<span class='chip'>signal — enter next bar</span>"
    if t.status == "open":
        return "<span class='chip rec'>open</span>"
    return html.escape(str(t.outcome))


def _verdict_chip(v):
    return f"<span class='chip {'rec' if v == 'robust edge' else ''}'>{html.escape(str(v))}</span>"


# ── intraday section ─────────────────────────────────────────────────────────
def _intraday(sel, now) -> str:
    if not sel.get("intraday"):
        return ("<h2 id='intraday'>Intraday setups — switched off</h2>"
                "<p class='note'><b>No intraday setup made money after costs</b> (opening-range breakouts, stocks in play, "
                "yesterday's high/low breaks, gap-and-go, gap fade — long and short, 1R / 2R / hold to close). "
                "Live tracking and alerts are off; the backtest is kept below for reference.</p>" + _backtest_intraday())
    tr = _read(live.INTRA_TR)
    picked = "".join(
        f"<li><b>{html.escape(intraday.LABEL.get(c['strategy'], c['strategy']))}</b> · {c['side']} · target {c['target']}"
        f" — backtest {_f(c['backtest_R_1h'], 2, True)}R/trade (1-hour bars), {_f(c.get('backtest_R_15m'), 2, True)}R (60 days, 15-min)"
        f"{' · <span class=warn>experimental: no setup passed the checks</span>' if c['experimental'] else ''}</li>"
        for c in sel.get("intraday", []))
    out = ["<h2 id='intraday'>Intraday setups — 15-minute bars</h2>",
           "<p class='note'>Signals use CLOSED 15-minute bars; paper entry at the next bar's open; stop and target as listed; "
           "everything is squared off at 15:15. At most 5 signals per setup per day (earliest first). "
           "Prices from Yahoo (may lag a few minutes) — treat an alert as a prompt to check the chart, not an order.</p>",
           f"<h3>Setups being tracked</h3><ul class='note'>{picked or '<li>none yet — run the backtest</li>'}</ul>"]
    if not tr.empty:
        tr["signal_ts"] = pd.to_datetime(tr["signal_ts"], utc=True)
        today = tr[tr.signal_ts.dt.tz_convert(IST).dt.date == now.date()].sort_values("signal_ts", ascending=False)
        rows = [f"<tr><td>{_t(t.signal_ts, '%H:%M')}</td><td class='l'><b>{_sym(t.sym)}</b></td>"
                f"<td class='l'>{html.escape(t.strategy)} · {t.target}</td><td class='l {'pos' if t.side == 'long' else 'neg'}'>{t.side}</td>"
                f"<td>{_f(t.entry)}</td><td>{_f(t.stop)}</td><td>{_f(t.target_px) if t.target != 'eod' else '15:15'}</td>"
                f"<td>{_f(t['last'])}</td><td class='l'>{_status(t)}</td><td class='{_c(t.R)}'>{_f(t.R, 2, True)}</td><td>{int(t.qty)}</td></tr>"
                for _, t in today.iterrows()]
        out.append(f"<h3>Today ({now:%d %b})</h3>")
        out.append(_table(["Signal", "Stock", "Setup", "Side", "Entry", "Stop", "Target", "Last", "Status", "R", "Qty*"], rows, (1, 2, 3, 8)))
        closed = tr[tr.status == "closed"]
        if not closed.empty:
            g = closed.groupby(["strategy", "target"]).agg(trades=("R", "size"), win=("R", lambda r: (r > 0).mean() * 100),
                                                           avg=("R", "mean"), total=("R", "sum")).reset_index()
            rows = [f"<tr><td class='l'>{html.escape(r.strategy)} · {r.target}</td><td>{r.trades}</td><td>{r.win:.0f}%</td>"
                    f"<td class='{_c(r.avg)}'>{_f(r.avg, 2, True)}</td><td class='{_c(r.total)}'>{_f(r.total, 1, True)}</td></tr>"
                    for _, r in g.iterrows()]
            out.append("<h3>Paper record since live start</h3>" + _table(["Setup", "Trades", "Win %", "Avg R", "Total R"], rows, (0,)))
            last = closed.sort_values("signal_ts", ascending=False).head(60)
            rows = [f"<tr><td>{_t(t.signal_ts)}</td><td class='l'>{_sym(t.sym)}</td><td class='l'>{html.escape(t.strategy)} · {t.target}</td>"
                    f"<td class='l'>{t.side}</td><td>{_f(t.entry)}</td><td>{_f(t.exit)}</td><td>{_t(t.exit_ts, '%H:%M')}</td>"
                    f"<td class='l'>{t.outcome}</td><td class='{_c(t.R)}'>{_f(t.R, 2, True)}</td></tr>" for _, t in last.iterrows()]
            out.append("<details><summary>Closed intraday trades (latest 60) ▸</summary>"
                       + _table(["Signal", "Stock", "Setup", "Side", "Entry", "Exit", "Exit time", "Result", "R"], rows, (1, 2, 3, 7)) + "</details>")
    out.append(_backtest_intraday())
    return "\n".join(out)


def _backtest_intraday() -> str:
    res = _read(os.path.join(config.REPORT_DIR, "intraday_backtest.csv"))
    if res.empty:
        return ""
    res = res[res.side != "both"]
    parts = []
    for tf, label in (("1h", "1-hour bars (opening range = first hour)"), ("15m", "last 60 days, 15-minute bars")):
        r = res[res.tf == tf].sort_values("exp_R", ascending=False).head(15)
        if r.empty:
            continue
        rows = [f"<tr><td class='l'>{html.escape(intraday.LABEL.get(x.strategy, x.strategy))}</td><td>{x.target}</td><td class='l'>{x.side}</td>"
                f"<td>{int(x.trades)}</td><td>{_f(x.per_day, 1)}</td><td>{_f(x['success%'], 1)}</td><td class='{_c(x.exp_R)}'>{_f(x.exp_R, 3, True)}</td>"
                f"<td class='{_c(x.exp_R_h1)}'>{_f(x.exp_R_h1, 3, True)}</td><td class='{_c(x.exp_R_h2)}'>{_f(x.exp_R_h2, 3, True)}</td>"
                f"<td>{_f(x.t_stat, 2)}</td><td>{_f(x.random_R, 3, True)}</td><td class='l'>{_verdict_chip(x.verdict)}</td></tr>"
                for _, x in r.iterrows()]
        parts.append(f"<h3>Backtest — {label} · {html.escape(str(r['span'].iloc[0]))}</h3>"
                     + _table(["Setup", "Target", "Side", "Trades", "Per day", "Success %", "Exp R", "1st half", "2nd half", "t", "Random R", "Verdict"], rows, (0, 2, 11)))
    return "\n".join(parts)


# ── swing section ────────────────────────────────────────────────────────────
def _swing(sel) -> str:
    tr = _read(live.SWING_TR)
    picked = "".join(
        f"<li><b>{html.escape(swing.LABEL.get(c['strategy'], c['strategy']))}</b> · exit {html.escape(c['exit'])}"
        f"{' · only when Nifty is above its 200-day average' if c['market_filter'] else ''}"
        f" — backtest {_f(c['backtest_R'], 2, True)}R/trade ({html.escape(c['verdict'])})"
        f"{' · <span class=warn>experimental</span>' if c['experimental'] else ''}</li>" for c in sel.get("swing", []))
    out = ["<h2 id='swing'>Swing setups — daily bars, long only</h2>",
           "<p class='note'>Signal on the daily close (checked after 16:00 IST); paper entry at the next day's open; stop and "
           "target in multiples of the 14-day ATR; exit after 20 sessions at the latest. Delivery costs (STT etc.) included.</p>",
           f"<h3>Setups being tracked</h3><ul class='note'>{picked or '<li>none yet — run the backtest</li>'}</ul>"]
    if not tr.empty:
        act = tr[tr.status.isin(["pending", "open"])].sort_values("signal_ts", ascending=False)
        rows = [f"<tr><td>{_t(t.signal_ts, '%d %b')}</td><td class='l'><b>{_sym(t.sym)}</b></td><td class='l'>{html.escape(t.strategy)}</td>"
                f"<td>{_t(t.entry_ts, '%d %b')}</td><td>{_f(t.entry)}</td><td>{_f(t.stop)}</td><td>{_f(t.target_px)}</td><td>{_f(t['last'])}</td>"
                f"<td class='l'>{'<span class=chip>buy at next open</span>' if t.status == 'pending' else '<span class=\"chip rec\">open</span>'}</td>"
                f"<td class='{_c(t.R)}'>{_f(t.R, 2, True)}</td><td>{int(t.qty)}</td></tr>" for _, t in act.iterrows()]
        out.append("<h3>New signals and open positions</h3>"
                   + _table(["Signal", "Stock", "Setup", "Entry date", "Entry", "Stop", "Target", "Last close", "Status", "R", "Qty*"], rows, (1, 2, 8)))
        closed = tr[tr.status == "closed"].sort_values("exit_ts", ascending=False)
        if not closed.empty:
            g = closed.groupby("strategy").agg(trades=("R", "size"), win=("R", lambda r: (r > 0).mean() * 100),
                                               avg=("R", "mean"), total=("R", "sum")).reset_index()
            rows = [f"<tr><td class='l'>{html.escape(r.strategy)}</td><td>{r.trades}</td><td>{r.win:.0f}%</td>"
                    f"<td class='{_c(r.avg)}'>{_f(r.avg, 2, True)}</td><td class='{_c(r.total)}'>{_f(r.total, 1, True)}</td></tr>" for _, r in g.iterrows()]
            out.append("<h3>Paper record since live start</h3>" + _table(["Setup", "Trades", "Win %", "Avg R", "Total R"], rows, (0,)))
            rows = [f"<tr><td class='l'>{_sym(t.sym)}</td><td class='l'>{html.escape(t.strategy)}</td><td>{_t(t.entry_ts, '%d %b')}</td><td>{_f(t.entry)}</td>"
                    f"<td>{_t(t.exit_ts, '%d %b')}</td><td>{_f(t.exit)}</td><td class='l'>{t.outcome}</td><td class='{_c(t.R)}'>{_f(t.R, 2, True)}</td></tr>"
                    for _, t in closed.head(60).iterrows()]
            out.append("<details><summary>Closed swing trades ▸</summary>"
                       + _table(["Stock", "Setup", "Entry", "Price", "Exit", "Price", "Result", "R"], rows, (0, 1, 6)) + "</details>")
    w = _read(live.WATCH)
    if not w.empty:
        w = w.sort_values("gap%").head(40)
        rows = [f"<tr><td class='l'>{_sym(x.sym)}</td><td class='l'>{html.escape(swing.LABEL.get(x.strategy, x.strategy))}</td>"
                f"<td>{_f(x.close)}</td><td>{_f(x.trigger)}</td><td>{_f(x['gap%'], 2)}%</td></tr>" for _, x in w.iterrows()]
        out.append("<h3>Watchlist — within 2 % of a trigger (a close above it fires the setup)</h3>"
                   + _table(["Stock", "Setup", "Close", "Trigger", "Distance"], rows, (0, 1)))
    out.append(_backtest_swing())
    return "\n".join(out)


def _backtest_swing() -> str:
    res = _read(os.path.join(config.REPORT_DIR, "swing_backtest.csv"))
    if res.empty:
        return ""
    r = res.sort_values("exp_R", ascending=False).head(20)
    rows = [f"<tr><td class='l'>{html.escape(swing.LABEL.get(x.strategy, x.strategy))}</td><td>{'yes' if x.market_filter else '–'}</td>"
            f"<td>{html.escape(x.exit_rule)}</td><td>{int(x.trades)}</td><td>{_f(x.per_month, 1)}</td><td>{_f(x['success%'], 1)}</td>"
            f"<td class='{_c(x.exp_R)}'>{_f(x.exp_R, 3, True)}</td><td class='{_c(x.exp_R_h1)}'>{_f(x.exp_R_h1, 3, True)}</td>"
            f"<td class='{_c(x.exp_R_h2)}'>{_f(x.exp_R_h2, 3, True)}</td><td>{html.escape(str(x.years_positive))}</td><td>{_f(x.t_stat, 2)}</td>"
            f"<td>{_f(x.random_R, 3, True)}</td><td>{_f(x.avg_hold_d, 1)}</td><td class='l'>{_verdict_chip(x.verdict)}</td></tr>" for _, x in r.iterrows()]
    return (f"<h3>Backtest — 10 years, daily bars · {html.escape(str(r['span'].iloc[0]))}</h3>"
            + _table(["Setup", "Nifty filter", "Exit (stop/target)", "Trades", "Per month", "Success %", "Exp R", "1st half", "2nd half",
                      "Years +", "t", "Random R", "Avg hold (d)", "Verdict"], rows, (0, 13)))


def _momentum() -> str:
    from . import momentum as M
    if not os.path.isfile(M.SUMMARY):
        return ("<h2 id='momentum'>Momentum top 20 — monthly rotation (paper)</h2>"
                "<p class='note'>Starts with the next run that has daily prices.</p>")
    with open(M.SUMMARY) as f:
        s = json.load(f)
    hold, mt = _read(M.HOLD), _read(M.MONTHS)
    out = ["<h2 id='momentum'>Momentum top 20 — monthly rotation (paper)</h2>",
           "<p class='note'><b>Rule.</b> At the last close of each month, take Nifty 200 stocks above their 200-day average and rank them by "
           "the return from 12 months ago to 1 month ago. Hold the top 20, equal weight, bought at the next open, until the next list. "
           "Backtest 2003–2026: +12–13 % a year over equal-weighting all 200 stocks in both halves (t ≈ 3); it beat them in ~60 % of months "
           "and still had drawdowns of 30–36 %. Costs 0.26 % per round trip on names that change.</p>",
           f"<p class='sub'>Tracking since the list of {html.escape(str(s['start']))} · current list made {html.escape(str(s.get('list_made')))} "
           f"close, {'bought at the open on ' + html.escape(str(s.get('entry'))) if s.get('entry') != 'next open' else 'buy at the next open'}</p>"]
    if "portfolio_pct_total" in s:
        out.append(_table(["Since start", "Top 20", "All 200, equal weight", "Nifty 50"],
                          [f"<tr><td class='l'>{s['months']} month(s)</td><td class='{_c(s['portfolio_pct_total'])}'>{_f(s['portfolio_pct_total'], 1, True)}%</td>"
                           f"<td class='{_c(s['equal_weight_pct_total'])}'>{_f(s['equal_weight_pct_total'], 1, True)}%</td>"
                           f"<td class='{_c(s['nifty_pct_total'])}'>{_f(s['nifty_pct_total'], 1, True)}%</td></tr>"], left=(0,)))
    if not hold.empty:
        rows = []
        for r in hold.itertuples():
            ret = getattr(r, "ret_pct", np.nan)
            chip = " <span class='chip rec'>new</span>" if bool(getattr(r, "new", False)) else ""
            rows.append(f"<tr><td>{int(r.rank)}</td><td class='l'><b>{_sym(r.sym)}</b>{chip}</td>"
                        f"<td>{_f(r.mom_12_1, 1, True)}%</td><td>{_f(r.above_200dma_pct, 1, True)}%</td>"
                        f"<td>{_f(getattr(r, 'entry_px', np.nan))}</td><td>{_f(getattr(r, 'last', r.close))}</td>"
                        f"<td class='{_c(ret)}'>{_f(ret, 1, True)}%</td></tr>")
        out.append("<h3>Current list</h3>" + _table(["#", "Stock", "12-1 month return", "Above 200-DMA", "Entry", "Last", "Since entry"], rows, left=(1,)))
        if s.get("dropped"):
            out.append(f"<p class='note'>Dropped out at this rebalance (sell): {', '.join(_sym(x) for x in s['dropped'])}</p>")
    if not mt.empty:
        rows = [f"<tr><td class='l'>{html.escape(str(r.list_made))}</td><td>{html.escape(str(r.entry))} → {html.escape(str(r.until))}"
                f"{' (open)' if r.status == 'open' else ''}</td><td class='{_c(r.portfolio_pct)}'>{_f(r.portfolio_pct, 1, True)}%</td>"
                f"<td class='{_c(r.equal_weight_pct)}'>{_f(r.equal_weight_pct, 1, True)}%</td><td class='{_c(r.nifty_pct)}'>{_f(r.nifty_pct, 1, True)}%</td>"
                f"<td>{int(r.changed)}</td></tr>" for r in mt.iloc[::-1].itertuples()]
        out.append("<h3>Month by month</h3>" + _table(["List made", "Held", "Top 20", "All 200", "Nifty 50", "Names changed"], rows, left=(0, 1)))
    return "\n".join(out)


def _trendlines() -> str:
    from . import trendline_scan as T
    head = "<h2 id='trendlines'>Invisible Trendlines RR2 — 15-minute scan (paper)</h2>"
    if not os.path.isfile(T.STATUS):
        return head + "<p class='note'>Starts with the next run during market hours.</p>"
    with open(T.STATUS) as f:
        st = json.load(f)
    tr, sn = _read(T.TRADES), _read(T.SNAP)
    out = [head,
           "<p class='note'><b>What runs.</b> A Python port of <i>risk-reward_trendlines_gann_RR2.pine</i> with its default NSE settings "
           "(15-min structure and confirmation candles, 1-hour bias, timing lines, swing-trendline channel, swing angles, momentum box + trap, "
           "Gann time &amp; price). The plan is built when the 09:15 bar closes, then every closed 15-min candle is checked as the script does live. "
           "<b>Paper rules:</b> fill at the next bar's open, the script's stop and target, entries 09:30–15:00, everything squared off at 15:15, "
           "costs 0.10 % round trip. R is capped at −3 / +6 in averages. <b>Random twin</b> = the same stock, side, stop and target distance "
           "entered at a random 15-min bar; a setup filters well only if it beats its twins over 100+ trades.<br>"
           "<b>History check (60 sessions, 27 Jul – 21 Oct 2026, all 200 stocks):</b> bounce signals −0.32R/trade (2,469 trades, twins −0.31R), "
           "counter-trend bounces −0.32R (331, twins −0.35R), channel breaks −0.17R (1,719, twins −0.21R); about 0R before costs. "
           "The momentum box almost never forms on stocks (a 4-hour range is a median 4.3 × the 15-min ATR; the rule needs ≤ 1.5).</p>",
           f"<p class='sub'>Tracking since {_t(st['start'], '%d %b %Y')} · last candle {_t(st.get('last_bar'), '%d %b %H:%M')} · "
           f"{st.get('stocks', 0)} stocks scanned · updated {_t(st.get('updated'), '%d %b %H:%M')} IST</p>"]
    if not tr.empty:
        tr["signal_ts"] = pd.to_datetime(tr["signal_ts"], utc=True).dt.tz_convert(IST)
        cl = tr[(tr["status"] == "closed") & tr["R"].notna()].copy()
        if not cl.empty:
            cl["Rw"], cl["rw"] = cl["R"].clip(-3, 6), cl["random_R"].clip(-3, 6)
            wk = cl[cl["signal_ts"] >= live.now_ist() - pd.Timedelta(days=7)]
            rows = []
            for name, g in [("All", cl)] + list(cl.groupby("engine")):
                w = wk if name == "All" else wk[wk["engine"] == name]
                edge = g["Rw"].mean() - g["rw"].mean()
                rows.append(f"<tr><td class='l'>{html.escape(str(name))}</td><td>{len(g)}</td><td>{(g['R'] > 0).mean() * 100:.0f}%</td>"
                            f"<td class='{_c(g['Rw'].mean())}'>{_f(g['Rw'].mean(), 2, True)}</td><td>{_f(g['rw'].mean(), 2, True)}</td>"
                            f"<td class='{_c(edge)}'>{_f(edge, 2, True)}</td><td class='{_c(g['Rw'].sum())}'>{_f(g['Rw'].sum(), 1, True)}</td>"
                            f"<td>{len(w)}</td><td class='{_c(w['Rw'].mean())}'>{_f(w['Rw'].mean() if len(w) else np.nan, 2, True)}</td></tr>")
            out.append("<h3>Paper record since start</h3>" + _table(
                ["Engine", "Trades", "Win %", "Avg R", "Random twin R", "Edge", "Total R", "Last 7 days", "Avg R (7 d)"], rows, (0,)))
        today = tr[tr["signal_ts"].dt.date == live.now_ist().date()]
        if today.empty and not tr.empty:
            today = tr[tr["signal_ts"].dt.date == tr["signal_ts"].dt.date.max()]
        if not today.empty:
            day = today["signal_ts"].dt.date.max()
            rows = [f"<tr><td>{_t(x.signal_ts, '%H:%M')}</td><td class='l'><b>{_sym(x.sym)}</b></td><td class='l'>{html.escape(str(x.engine))}</td>"
                    f"<td class='l {'pos' if x.side == 'long' else 'neg'}'>{x.side}</td><td>{_f(x.fill)}</td><td>{_f(x.stop)}</td><td>{_f(x.target)}</td>"
                    f"<td>{_f(x.rr, 1)}</td><td class='l'>{html.escape(str(x.outcome))}</td><td class='{_c(x.R)}'>{_f(x.R, 2, True)}</td>"
                    f"<td class='l' style='white-space:normal;min-width:260px'>{html.escape(str(x.why))}</td></tr>"
                    for x in today.sort_values("signal_ts", ascending=False).itertuples()]
            out.append(f"<details open><summary>Signals on {day:%d %b} ({len(today)}) ▸</summary>"
                       + _table(["Signal", "Stock", "Engine", "Side", "Fill", "Stop", "Target", "R:R", "Result", "R", "Why"], rows, (1, 2, 3, 8, 10)) + "</details>")
    if not sn.empty:
        sn = sn.copy()
        bias = {1: "BUY ON DIP", -1: "SELL ON RISE", 0: "RANGE"}
        aligned = ((sn["action"] == "BUY ZONE") & (sn["bias"] >= 0)) | ((sn["action"] == "SELL ZONE") & (sn["bias"] <= 0))
        sig = sn["signal"].notna() & (sn["signal"].astype(str) != "") if "signal" in sn else False
        pick = sn[aligned | sn["coiled"].astype(bool) | sig].copy()
        pick["o"] = np.where(sig[pick.index] if not isinstance(sig, bool) else False, 0, np.where(aligned.loc[pick.index], 1, 2))
        def row(x):
            oco = f"sell &lt; {_f(x.oco_sell)} / buy &gt; {_f(x.oco_buy)}" if bool(x.coiled) else ""
            return (f"<tr><td class='l'><b>{_sym(x.sym)}</b></td><td class='l'>{bias.get(int(x.bias), '–')}</td><td class='l'>{html.escape(str(x.trend))}</td>"
                    f"<td class='l'><b>{html.escape(str(x.action))}</b></td><td>{_f(x.close)}</td><td>{_f(x.support)}</td><td>{_f(x.resistance)}</td>"
                    f"<td class='l'>{oco}</td><td class='l' style='white-space:normal;min-width:240px'>{html.escape(str(x.gann))}</td></tr>")
        head_ = ["Stock", "1h bias", "Trend", "Action", "Close", "Support", "Resistance", "Coiled box (OCO)", "Gann time"]
        out.append(f"<h3>Potential stocks at {_t(st.get('last_bar'), '%d %b %H:%M')} — signal on the last candle, in a buy / sell zone that agrees with the 1h bias, or coiled ({len(pick)})</h3>"
                   + _table(head_, [row(x) for x in pick.sort_values(["o", "sym"]).itertuples()], (0, 1, 2, 3, 7, 8)))
        cnt = sn["action"].value_counts()
        out.append("<p class='note'>All stocks by panel action: " + " · ".join(f"{html.escape(k)} {v}" for k, v in cnt.items())
                   + f". Gann square now (information only, the script uses it for an alert): {int(sn['gann_square'].astype(bool).sum())} stocks.</p>")
        out.append("<details><summary>Full scan, all stocks ▸</summary>"
                   + _table(head_, [row(x) for x in sn.sort_values("sym").itertuples()], (0, 1, 2, 3, 7, 8)) + "</details>")
    if not tr.empty:
        cl = tr[tr["status"] == "closed"].sort_values("signal_ts", ascending=False).head(100)
        rows = [f"<tr><td>{_t(x.signal_ts, '%d %b %H:%M')}</td><td class='l'>{_sym(x.sym)}</td><td class='l'>{html.escape(str(x.engine))}</td>"
                f"<td class='l'>{x.side}</td><td>{_f(x.fill)}</td><td>{_f(x.exit)}</td><td class='l'>{html.escape(str(x.outcome))}</td>"
                f"<td class='{_c(x.R)}'>{_f(x.R, 2, True)}</td><td>{_f(x.random_R, 2, True)}</td></tr>" for x in cl.itertuples()]
        out.append("<details><summary>Closed paper trades (latest 100) ▸</summary>"
                   + _table(["Signal", "Stock", "Engine", "Side", "Fill", "Exit", "Result", "R", "Random twin R"], rows, (1, 2, 3, 6)) + "</details>")
    return "\n".join(out)


def render(cfg: dict | None = None, log=print) -> str:
    sel = live.load_selection(cfg)
    now = live.now_ist()
    st = {}
    if os.path.isfile(live.STATUS):
        with open(live.STATUS) as f:
            st = json.load(f)
    since = f" · paper trading since {_t(st['start'], '%d %b %Y %H:%M')} IST" if st.get("start") else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="300"><title>Nifty 200 Screener</title><style>{CSS}</style></head><body><main>
{NAV}
<h1>Nifty 200 screener — intraday and swing</h1>
<p class="sub">Updated {now:%d %b %Y %H:%M} IST{since} · signals and paper trades only, no orders are sent</p>
<p class="jump"><a href="#trendlines">Trendlines scan ↓</a><a href="#momentum">Momentum top 20 ↓</a><a href="#intraday">Intraday ↓</a><a href="#swing">Swing ↓</a></p>
<p class="note"><b>How to read it.</b> <b>R</b> = profit per trade in units of the amount risked (entry − stop). <b>Exp R</b> = average R per trade
after costs. <b>Random R</b> = what the same stops and targets earn with random entry times — a setup only has an edge if it beats this.
<b>Robust edge</b> = profitable in both halves of the test, at least 30 trades, t ≥ 2.5 (computed on per-day / per-week averages, so
fifty stocks moving together on one day count once), and at least 0.10R better than random entries.
*Qty = shares for a ₹{(cfg or config.load())['risk_per_trade_inr']:,} risk between entry and stop.</p>
{_trendlines()}
{_momentum()}
{_intraday(sel, now)}
{_swing(sel)}
<p class="note" style="margin-top:28px">Caveat: the stock list is today's Nifty 200, so the 10-year swing test includes survivorship bias
(stocks that fell out of the index are missing). The random-entry column is measured on the same stocks, so "beats random" is the fair comparison.</p>
</main></body></html>"""
    path = os.path.join(config.REPORT_DIR, "nifty200.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    log(f"nifty page: {path}")
    return path
