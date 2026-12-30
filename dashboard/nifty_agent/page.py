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


def _angles() -> str:
    from . import angle_speed as A
    a = _read(A.OUT)
    out = ["<h2 id='angles'>Gann angle speed — which angle is each stock riding? (daily)</h2>",
           "<p class='note'>From each stock's last confirmed swing (ATR zigzag, 3 × ATR) the 1x2, 1x1 and 2x1 angles are drawn with the "
           "stock's own 1x1 speed (range ÷ bars of its biggest recent swing). <b>Speed</b> = how fast price has moved since the swing, in units "
           "of the 1x1. Rules: <b>on the 2x1</b> → buy in-the-money calls (puts on a down leg); <b>above the 1x1</b> → price riding above time; "
           "<b>between 1x2 and 1x1</b> → too slow for options; a close back through the 1x1 → trend change. Same rules as "
           "<i>gann_angle_speed.pine</i>.<br><b>Backtest (28 Dec):</b> on Nifty 200 stocks daily the zones made almost no difference over the next "
           "5 days (within 0.04 ATR of the average); on Nifty / Bank Nifty hourly the 1x1–2x1 zone was best and the 2x1 zone tended to pull back "
           "the next session. Use this list as a shortlist to check on the chart, not as a signal.</p>"]
    if a.empty:
        return "\n".join(out + ["<p class='note'>Fills after the next daily update (after 16:00 IST).</p>"])
    a = a.copy()
    out.append(f"<p class='sub'>Daily close {html.escape(str(a['date'].max()))} · {len(a)} stocks</p>")
    head = ["Stock", "Leg", "Since swing", "Swing", "Close", "1x1 now", "2x1 now", "Speed", "Zone", "Rule"]

    def row(x):
        cl = "pos" if x.leg == "up" else "neg"
        return (f"<tr><td class='l'><b>{_sym(x.sym)}</b></td><td class='l {cl}'>{x.leg}</td>"
                f"<td>{html.escape(str(x.swing_date))} ({int(x.bars)} d)</td><td>{_f(x.swing)}</td><td>{_f(x.close)}</td>"
                f"<td>{_f(x.a1x1)}</td><td>{_f(x.a2x1)}</td><td><b>{_f(x.speed, 2)}×</b></td>"
                f"<td class='l'>{html.escape(str(x.zone))}</td><td class='l'>{html.escape(str(x.rule))}</td></tr>")

    fast = a[a.speed >= 2].sort_values("speed", ascending=False)
    above = a[(a.speed >= 1) & (a.speed < 2)].sort_values("speed", ascending=False)
    brk = a[a.break_1x1.astype(bool)].sort_values("sym")
    for title, part, note in (
            ("On / above the 2x1 — rule: buy ITM calls (puts on a down leg)", fast,
             "Fast legs. On the indices these tended to pause the next session — wait for a pullback towards the 1x1."),
            ("Above the 1x1 (below the 2x1) — price riding above time", above,
             "The zone that tested best on the indices (hourly)."),
            ("Closed back through the 1x1 today — rule: trend change / exit", brk,
             "In the backtest the leg still continued about half the time — treat as a warning, not a reversal signal.")):
        ups, dns = part[part.leg == "up"], part[part.leg == "down"]
        out.append(f"<h3>{title} ({len(ups)} up · {len(dns)} down)</h3><p class='note'>{note}</p>")
        out.append(_table(head, [row(x) for x in pd.concat([ups, dns]).itertuples()], (0, 1, 8, 9)))
    cnt = a["zone"].value_counts()
    out.append("<p class='note'>All stocks by zone: " + " · ".join(f"{html.escape(k)} {v}" for k, v in cnt.items()) + "</p>")
    out.append("<details><summary>All stocks ▸</summary>"
               + _table(head, [row(x) for x in a.sort_values(["speed"], ascending=False).itertuples()], (0, 1, 8, 9)) + "</details>")
    return "\n".join(out)


def _anglescan() -> str:
    from . import angle_scan as A
    res = _read(A.RESULT)
    if res.empty or not os.path.isfile(A.META):
        return ("<h2 id='rr3scan'>50 % angle + EMA 62 — end-of-day scan (RR3)</h2>"
                "<p class='note'>Starts with the next run that has daily prices (or run <code>python -m nifty_agent scan</code>).</p>")
    with open(A.META) as f:
        meta = json.load(f)
    st = meta["settings"]
    res["match"] = res["match"].astype(str).str.lower().eq("true")
    res["sym"] = res["sym"].astype(str)

    def rows_for(df):
        out = []
        for r in df.itertuples():
            cls = "pos" if r.side == 1 else "neg"
            chip = {1: "<span class='chip rec'>above both</span>", -1: "<span class='chip'>below both</span>"}.get(
                int(r.align), "<span class='chip'>mixed</span>")
            swing = (f"{'↑' if r.swing_dir == 1 else '↓'} {_t(r.swing_start, '%d %b')} {_f(r.swing_start_px)} → "
                     f"{_t(r.swing_end, '%d %b')} {_f(r.swing_end_px)}")
            out.append(
                f"<tr><td class='l'><b>{_sym(r.sym)}</b></td><td>{_f(r.close)}</td><td class='l'>{swing}</td>"
                f"<td>{_f(r.angle)}</td><td class='{cls}'>{_f(r.d_ang_atr, 2, True)} ATR · {_f(r.d_ang_pct, 2, True)}%</td>"
                f"<td>{_f(r.ema)}</td><td class='{_c(r.d_ema_atr)}'>{_f(r.d_ema_atr, 2, True)} ATR · {_f(r.d_ema_pct, 2, True)}%</td>"
                f"<td class='l {cls}' title='{'above' if r.side == 1 else 'below'} the 50 % angle'>{'bullish' if r.side == 1 else 'bearish'}</td>"
                f"<td class='l'>{chip}</td><td>{_f(r.angle_next)}</td><td>{html.escape(str(r.asof))}</td></tr>")
        return out

    head = ["Symbol", "Close", "Last swing", "50 % angle", "Close vs angle", f"EMA {st['ema']}", f"Close vs EMA", "Side", "Vs both lines",
            "Angle next bar", "Bar"]
    left = (0, 2, 7, 8)
    nse = res[res.market == "NSE"].sort_values(["match", "closeness"], ascending=[False, True])
    cry = res[res.market == "Crypto"].sort_values("sym")
    n_all, n_hit = len(nse), int(nse.match.sum())
    out = [f"<h2 id='rr3scan'>50 % angle + EMA {st['ema']} — end-of-day scan (RR3)</h2>",
           f"<p class='note'><b>Rule.</b> Daily bars. Take the last completed swing (ATR zigzag, reversal of at least {st['zigzag_atr']} × ATR) "
           f"and draw its 50 % angle from the swing start — half the swing's angle on a chart scale locked when the swing was confirmed "
           f"(same as the RR3 indicator). A symbol <b>matches</b> when the close is within {st['near_angle_atr']} × ATR(14) of that line "
           f"<b>and</b> within {st['near_ema_atr']} × ATR(14) of the EMA {st['ema']}. Above the 50 % angle = bullish, below = bearish. "
           "This is a list of charts worth opening in TradingView with RR3 — it gives no entry, stop or target.</p>",
           f"<p class='sub'>Updated {html.escape(_t(meta['updated'], '%d %b %H:%M'))} IST · NSE bars to {html.escape(meta['asof'].get('NSE', '–'))} · "
           f"crypto bars to {html.escape(meta['asof'].get('Crypto', '–'))} (UTC days) · matches logged so far: {meta.get('log_rows', 0)}</p>"]
    if st.get("crypto", True):
        out.append("<h3>Crypto</h3>" + _table(head, rows_for(cry), left))
        if not cry.empty:
            out.append("<p class='note'>Match: " + (", ".join(f"<b>{_sym(x)}</b>" for x in cry[cry.match].sym) or "none") + ".</p>")
    out.append(f"<h3>NSE — Nifty 200: {n_hit} of {n_all} match</h3>")
    out.append(_table(head, rows_for(nse[nse.match]), left))
    rest = nse[~nse.match].head(40)
    if not rest.empty:
        out.append("<details><summary>Closest non-matches (40) ▸</summary>" + _table(head, rows_for(rest), left) + "</details>")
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
<h1>Nifty 200 screener</h1>
<p class="sub">Updated {now:%d %b %Y %H:%M} IST{since} · signals and paper trades only, no orders are sent</p>
<p class="jump"><a href="#rr3scan">50 % angle + EMA scan ↓</a><a href="#angles">Gann angle speed ↓</a><a href="#momentum">Momentum top 20 ↓</a><a href="#swing">Swing ↓</a></p>
<p class="note"><b>How to read it.</b> <b>R</b> = profit per trade in units of the amount risked (entry − stop). <b>Exp R</b> = average R per trade
after costs. <b>Random R</b> = what the same stops and targets earn with random entry times — a setup only has an edge if it beats this.
<b>Robust edge</b> = profitable in both halves of the test, at least 30 trades, t ≥ 2.5 (computed on per-day / per-week averages, so
fifty stocks moving together on one day count once), and at least 0.10R better than random entries.
*Qty = shares for a ₹{(cfg or config.load())['risk_per_trade_inr']:,} risk between entry and stop.</p>
{_anglescan()}
{_angles()}
{_momentum()}
{_swing(sel)}
<p class="note" style="margin-top:28px">Caveat: the stock list is today's Nifty 200, so the 10-year swing test includes survivorship bias
(stocks that fell out of the index are missing). The random-entry column is measured on the same stocks, so "beats random" is the fair comparison.</p>
</main></body></html>"""
    path = os.path.join(config.REPORT_DIR, "nifty200.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    log(f"nifty page: {path}")
    return path
