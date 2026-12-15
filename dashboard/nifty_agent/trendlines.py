"""
trendlines.py — Python port of "risk-reward_trendlines_gann_RR2.pine" (Invisible Trendlines,
fixed structure timeframe, R:R plan, Gann module) for scanning the Nifty 200.

Settings = the script's defaults on an NSE stock chart:
  structure timeframe 15 min, confirmation candle 15 min, bias timeframe 1 h,
  ATR zigzag swings (2.5 × ATR), timing lines (6/2-bar anchors, 3+ reversals),
  swing-trendline channel (best-fit width), swing angles (50 % / 25 %),
  momentum box (4 h, ≤ 1.5 × ATR) + trap reversal, bias filter + counter-trend,
  sideways filter, entry hours 09:30–15:00, min R:R 1.5, one trade at a time.

What is reproduced (per stock, per closed 15-min candle, walk-forward — no look-ahead):
  * the plan (lines, cross zones, time clusters, channel, 90° ladder) is built once a day,
    when the first 15-min bar (09:15) closes ("Lock per plan period", 1-day periods);
  * swing angles are rebuilt at the plan and whenever a new zigzag swing is confirmed;
  * every candle: trade manager, live channel break, momentum box / trap, the
    "What to do now" panel and the bounce BUY / SELL signal, as the script does on
    the live bar;
  * Gann time & price square (information only — the script uses it for an alert).

Deviations (chosen so that paper results mean something for NSE cash intraday):
  * paper fills at the NEXT 15-min bar's open (the script quotes the candle close);
  * every open paper trade is squared off at 15:15 (the script would hold overnight), and
    the script's "one trade at a time" state resets each morning;
  * the 15:15–15:30 bar is ignored for signals (entries close at 15:00 anyway).

The Pine script itself could not be run here (TradingView is not reachable from the
cloud), so this is a port from the source, not a bar-by-bar copy of the chart.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

IST = "Asia/Kolkata"

P = dict(
    wMaj=6, wMin=2, minHits=3, lookback=300, recent=60, conf=3, moveMult=3.0, maxZoneDist=8.0,
    clMin=2, clWin=3, clFuture=20, nLines=3, zzMult=2.5, sideMult=1.2, minConf=1, minRR=1.5,
    coolBars=12, wickMin=40.0, sizeMin=25.0, chLB=150, chMaxK=5, chLadN=3, scBand=8.0,
    angBars=150, biasAng=150, sqLen=16, sqMaxAtr=1.5, momRng=1.5, momBufPct=10.0, momTgtX=2.0,
    momMaxExt=1.0, trapBars=6, gnLb=40, gnMinB=4, gnTol=10.0, maxBars=1500,
    entry_from=9 * 60 + 30, entry_to=15 * 60, squareoff="15:00",   # bar whose close (15:15) squares off
)


# ───────────────────────────── basic series ──────────────────────────────
def atr_rma(h, l, c, n=14):
    """Pine ta.atr: RMA of true range, seeded with the SMA of the first n values."""
    pc = np.r_[np.nan, c[:-1]]
    tr = np.where(np.isnan(pc), h - l, np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))))
    out = np.full(len(c), np.nan)
    if len(c) >= n:
        out[n - 1] = tr[:n].mean()
        for i in range(n, len(c)):
            out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def zigzag(h, l, atr, mult):
    """The script's ATR zigzag. Returns lists (idx, price, type +1 high / -1 low, confirm bar)."""
    I, Pp, T, C = [], [], [], []
    d = 0
    hp = lp = None
    hi = li = None
    for nb in range(len(h)):
        hN, lN = h[nb], l[nb]
        rev = mult * (atr[nb] if np.isfinite(atr[nb]) else hN - lN)
        if d == 0:
            if hp is None or hN > hp:
                hp, hi = hN, nb
            if lp is None or lN < lp:
                lp, li = lN, nb
            if hp - lN >= rev and hi < nb:
                I.append(hi); Pp.append(hp); T.append(1); C.append(nb)
                d, lp, li = -1, lN, nb
            elif hN - lp >= rev and li < nb:
                I.append(li); Pp.append(lp); T.append(-1); C.append(nb)
                d, hp, hi = 1, hN, nb
        elif d == 1:
            if hN > hp:
                hp, hi = hN, nb
            elif hp - lN >= rev:
                I.append(hi); Pp.append(hp); T.append(1); C.append(nb)
                d, lp, li = -1, lN, nb
        else:
            if lN < lp:
                lp, li = lN, nb
            elif hN - lp >= rev:
                I.append(li); Pp.append(lp); T.append(-1); C.append(nb)
                d, hp, hi = 1, hN, nb
    return np.array(I, int), np.array(Pp, float), np.array(T, int), np.array(C, int)


def minor_pivots(h, l, w):
    """f_isPiv: high = strictly above the left side and >= the right side (mirror for lows)."""
    I, Pp = [], []
    for c2 in range(w, len(h) - w):
        v = h[c2]
        if (h[c2 - w:c2] < v).all() and (h[c2 + 1:c2 + w + 1] <= v).all():
            I.append(c2); Pp.append(v)
        v = l[c2]
        if (l[c2 - w:c2] > v).all() and (l[c2 + 1:c2 + w + 1] >= v).all():
            I.append(c2); Pp.append(v)
    return np.array(I, int), np.array(Pp, float)


def htf_bias(h1: pd.DataFrame, P=P):
    """f_htfBias on 1-hour bars: per bar (score, vStr, vAng, vMid, sDir, sA, sB, v25, mid)."""
    h, l, c = (h1[k].to_numpy(float) for k in ("High", "Low", "Close"))
    n = len(c)
    atr = atr_rma(h, l, c)
    hiR = pd.Series(h).rolling(P["biasAng"]).max().to_numpy()
    loR = pd.Series(l).rolling(P["biasAng"]).min().to_numpy()
    out = np.full((n, 9), np.nan)
    zD = 0; zHp = zLp = None; zHi = zLi = None
    h1v = h0 = l1v = l0 = None
    pvP = pvI = None; pvK = 0
    sA = sAi = sB = sBi = None; sDir = 0
    for i in range(n):
        newK = 0; newP = newI = None
        if np.isfinite(atr[i]):
            rev = P["zzMult"] * atr[i]
            if zD == 0:
                if zHp is None or h[i] > zHp:
                    zHp, zHi = h[i], i
                if zLp is None or l[i] < zLp:
                    zLp, zLi = l[i], i
                if zHp - l[i] >= rev and zHi < i:
                    newK, newP, newI = 1, zHp, zHi; zD = -1; zLp, zLi = l[i], i
                elif h[i] - zLp >= rev and zLi < i:
                    newK, newP, newI = -1, zLp, zLi; zD = 1; zHp, zHi = h[i], i
            elif zD == 1:
                if h[i] > zHp:
                    zHp, zHi = h[i], i
                elif zHp - l[i] >= rev:
                    newK, newP, newI = 1, zHp, zHi; zD = -1; zLp, zLi = l[i], i
            else:
                if l[i] < zLp:
                    zLp, zLi = l[i], i
                elif h[i] - zLp >= rev:
                    newK, newP, newI = -1, zLp, zLi; zD = 1; zHp, zHi = h[i], i
        if newK != 0:
            if pvK == -newK and pvP is not None:
                sA, sAi, sB, sBi, sDir = pvP, pvI, newP, newI, newK
            if newK == 1:
                h0, h1v = h1v, newP
            else:
                l0, l1v = l1v, newP
            pvP, pvI, pvK = newP, newI, newK
        vStr = 0 if (h0 is None or l0 is None) else (1 if (h1v > h0 and l1v > l0) else -1 if (h1v < h0 and l1v < l0) else 0)
        u = 2.0 * (hiR[i] - loR[i]) / P["biasAng"]
        v25 = mid = np.nan; vAng = vMid = 0
        if sDir != 0 and np.isfinite(u) and u > 0:
            sw = (sB - sA) / max(sBi - sAi, 1)
            th = math.atan(abs(sw) / u)
            s25 = (1.0 if sw >= 0 else -1.0) * u * math.tan(th / 4)
            v25 = sA + s25 * (i - sAi)
            vAng = 1 if c[i] > v25 else -1
            mid = (sA + sB) / 2
            vMid = (1 if c[i] > mid else -1 if c[i] < sA else 0) if sDir == 1 else (-1 if c[i] < mid else 1 if c[i] > sA else 0)
        out[i] = (vStr + vAng + vMid, vStr, vAng, vMid, sDir, np.nan if sA is None else sA,
                  np.nan if sB is None else sB, v25, mid)
    return out


# ───────────────────────────── one stock ──────────────────────────────
class Stock:
    def __init__(self, sym: str, bars: pd.DataFrame, P=P):
        self.sym, self.P = sym, P
        bars = bars[~bars.index.duplicated(keep="last")].sort_index()
        self.t = bars.index
        self.o, self.h, self.l, self.c = (bars[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
        self.n = n = len(bars)
        self.atr = atr_rma(self.h, self.l, self.c)
        self.atrPct = self.atr / self.c * 100
        self.tolPct = np.clip(0.35 * self.atrPct, 0.05, 2.0)
        self.maxSlope = np.clip(0.5 * self.atrPct, 0.05, 2.0)
        self.mjI, self.mjP, self.mjT, self.mjC = zigzag(self.h, self.l, self.atr, P["zzMult"])
        self.mnI, self.mnP = minor_pivots(self.h, self.l, P["wMin"])
        self.mnC = self.mnI + P["wMin"]
        o = np.argsort(self.mnC, kind="stable")
        self.mnI, self.mnP, self.mnC = self.mnI[o], self.mnP[o], self.mnC[o]
        mins = (self.t.hour * 60 + self.t.minute).to_numpy()
        self.mins = mins
        self.date = np.array(self.t.date)
        _, first = np.unique(self.date, return_index=True)
        self.sess = list(zip(first, list(first[1:]) + [n]))
        # momentum boxes: box incl. candle j (16 bars) and the one ending at j-1
        L = P["sqLen"]
        self.bxH1 = pd.Series(self.h).rolling(L).max().to_numpy()
        self.bxL1 = pd.Series(self.l).rolling(L).min().to_numpy()
        self.bxH2 = np.r_[np.nan, self.bxH1[:-1]]
        self.bxL2 = np.r_[np.nan, self.bxL1[:-1]]
        # 1-hour bias (bars 09:15, 10:15, ... like TradingView's NSE 60-minute bars)
        h1 = bars.resample("60min", offset="15min").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
        # end time of each 1h bar (the session's last one ends at 15:30)
        end = h1.index + pd.Timedelta(minutes=60)
        cap = h1.index.normalize() + pd.Timedelta(hours=15, minutes=30)
        self.h1_end = end.where(end <= cap, cap)
        self.bias = htf_bias(h1, P)

    # majors / minors confirmed by bar nb (the script's arrays at that time)
    def majors(self, nb):
        k = np.searchsorted(self.mjC, nb, side="right")
        s = max(0, k - 300)
        return self.mjI[s:k], self.mjP[s:k], self.mjT[s:k]

    def minors(self, nb):
        k = np.searchsorted(self.mnC, nb, side="right")
        s = max(0, k - 900)
        return self.mnI[s:k], self.mnP[s:k]

    def first(self, nb):
        return max(0, nb + 1 - self.P["maxBars"])

    def bias_at(self, decision_time):
        """hScore etc. of the last 1-hour bar that has closed by decision_time."""
        k = int(self.h1_end.searchsorted(decision_time, side="right")) - 1
        if k < 0:
            return None
        return self.bias[k]

    # ───────────────────────── the daily plan ─────────────────────────
    def plan(self, nb):
        P, c, h, l = self.P, self.c, self.h, self.l
        first = self.first(nb)
        tolPct = self.tolPct[nb]; tol = tolPct / 100
        maxS = self.maxSlope[nb]; stepS = maxS / 50.0; steps = int(round(maxS / stepS))
        lastC = c[nb]
        mI, mP, mT = self.majors(nb)
        nI, nP = self.minors(nb)
        cand = []
        if len(mI) and len(nI) and steps > 0:
            sts = np.array([s for s in range(-steps, steps + 1) if s != 0], float)
            for a, p0 in zip(mI, mP):
                if not (a >= nb - P["lookback"] and a >= first and a <= nb - 2 * P["wMaj"]):
                    continue
                # first minor whose index > a+3 (minors are in confirm order = index order)
                ms = next((m for m in range(len(nI)) if nI[m] > a + 3), len(nI))
                if ms >= len(nI):
                    continue
                ii, pp = nI[ms:], nP[ms:]
                slopes = p0 * sts * stepS / 100.0
                Lm = p0 + slopes[:, None] * (ii[None, :] - a)
                with np.errstate(divide="ignore", invalid="ignore"):
                    hit = (Lm > 0) & (np.abs(pp[None, :] / Lm - 1) <= tol)
                hits = hit.sum(1)
                rec = (hit & (ii[None, :] > nb - P["recent"])).sum(1)
                nowV = p0 + slopes * (nb - a)
                ok = (hits >= P["minHits"]) & (nowV > 0)
                if not ok.any():
                    continue
                sc = np.where(ok, hits * 2.0 + rec * 3.0 - np.abs(nowV / lastC - 1) * 40.0, -1e10)
                b = int(np.argmax(sc))
                s = slopes[b]
                j = np.arange(a + 1, nb + 1)
                Lj = p0 + s * (j - a)
                hug = int(((Lj > 0) & (np.abs(c[j] / Lj - 1) < tol)).sum())
                cand.append((sc[b] - 20.0 * hug / max(len(j), 1), int(a), float(p0), float(s)))
        order = sorted(range(len(cand)), key=lambda q: -cand[q][0])
        lines = []
        for q in order:
            if len(lines) >= P["nLines"]:
                break
            _, a, p0, s = cand[q]
            nowV = p0 + s * (nb - a)
            dup = any(abs(nowV / (x[1] + x[2] * (nb - x[0])) - 1) < 2.5 * tol and abs(s - x[2]) < abs(p0) * 0.0015 for x in lines)
            if not dup:
                lines.append((a, p0, s))
        zones = [self._zone(nb, ln, tol) for ln in lines]
        clusters = self._clusters(nb, lines, tolPct)
        pl = {"nb": nb, "lines": lines, "zones": zones, "clusters": clusters, "tolPct": tolPct}
        pl.update(self._channel(nb, lines, mI, mP, mT, nI, nP))
        return pl

    def _zone(self, nb, ln, tol):
        a, p0, s = ln
        c, h, l, K = self.c, self.h, self.l, self.P["conf"]
        j = nb - K
        while j > a + 1:
            Lj, Lj1 = p0 + s * (j - a), p0 + s * (j - 1 - a)
            up = c[j - 1] <= Lj1 and c[j] > Lj
            dn = c[j - 1] >= Lj1 and c[j] < Lj
            if up or dn:
                q = np.arange(1, K + 1)
                Lq = p0 + s * (j + q - a)
                cq = c[j + q]
                held = not (((cq <= Lq) & up) | ((cq >= Lq) & dn)).any()
                far = (h[j + q] / Lq - 1).max() if up else (1 - l[j + q] / Lq).max()
                if held and far >= self.P["moveMult"] * tol:
                    return Lj if abs(Lj / c[nb] - 1) * 100 <= self.P["maxZoneDist"] else None
            j -= 1
        return None

    def _clusters(self, nb, lines, tolPct):
        P = self.P
        cx, cy, cp = [], [], []
        for u in range(len(lines) - 1):
            for v in range(u + 1, len(lines)):
                a1, p1, s1 = lines[u]; a2, p2, s2 = lines[v]
                if abs(s1 - s2) > abs(p1) * 1e-7:
                    xm = (p2 - p1 + s1 * a1 - s2 * a2) / (s1 - s2)
                    ym = p1 + s1 * (xm - a1)
                    if nb - 40 <= xm <= nb + P["clFuture"] and ym > 0 and abs(ym / self.c[nb] - 1) * 100 <= P["maxZoneDist"]:
                        for w in range(len(cx)):
                            if abs(cx[w] - xm) <= P["clWin"] and abs(cy[w] / ym - 1) <= 3 * tolPct / 100:
                                cp[w] += 1; break
                        else:
                            cx.append(xm); cy.append(ym); cp.append(1)
        return [(x, y) for x, y, p in zip(cx, cy, cp) if round((1 + math.sqrt(1 + 8 * p)) / 2) >= P["clMin"]]

    # ── channel (Day 4): swing trendline, best-fit width ──
    def _scoreW(self, a, p0, s, w, tolAbs, refC, nI, nP, mS, nb):
        if mS >= len(nI) or w <= 0:
            return 0, 0, -1e9
        ii, pp = nI[mS:], nP[mS:]
        r = pp - (p0 + s * (ii - a))
        tolI = tolAbs * pp / refC
        k = np.round(r / w)
        hitm = np.abs(r - k * w) <= tolI
        hits = int(hitm.sum()); rec = int((hitm & (ii > nb - self.P["recent"])).sum())
        pI = np.minimum(0.99, 2.0 * tolI / w)
        e, pv = pI.sum(), (pI * (1 - pI)).sum()
        z = (hits - e) / math.sqrt(pv) if e > 0 and pv > 0 else -1e9
        return hits, rec, z

    def _bestW(self, a, p0, s, tolAbs, refC, wLo, wHi, mI, mP, nI, nP, mS, nb):
        bW, bSc, bI, cnt = np.nan, -1e9, None, 0
        for m in range(len(mI) - 1, -1, -1):
            i = mI[m]
            if i < nb - self.P["chLB"] or cnt >= 12:
                break
            w = abs(mP[m] - (p0 + s * (i - a)))
            if wLo <= w <= wHi:
                cnt += 1
                hh, rc, z = self._scoreW(a, p0, s, w, tolAbs, refC, nI, nP, mS, nb)
                sc = z + 0.3 * rc
                if hh >= 4 and rc >= 1 and sc > bSc:
                    bSc, bW, bI = sc, w, m
        return bW, bSc, bI

    def _channel(self, nb, lines, mI, mP, mT, nI, nP):
        P, c, h, l = self.P, self.c, self.h, self.l
        out = {"ch": None, "tgt": None, "planK": 0}
        first = self.first(nb)
        refC = c[nb]
        tolAbs = self.tolPct[nb] / 100.0 * refC
        atrV0 = self.atrPct[nb] / 100.0 * refC
        x0r = max(first, nb - P["chLB"])
        hiP, loP = h[x0r:nb + 1].max(), l[x0r:nb + 1].min()
        wLo = max(6.0 * tolAbs, 2.5 * atrV0)
        wHi = max(wLo * 1.5, (hiP - loP) * 0.7)
        mS = len(nI)
        for m in range(len(nI) - 1, -1, -1):
            if nI[m] < nb - P["chLB"]:
                break
            mS = m
        best = None
        nMj = len(mI)
        if nMj >= 3:
            u0 = nMj
            for m in range(nMj - 1, -1, -1):
                if mI[m] < nb - P["chLB"]:
                    break
                u0 = m
            bSc = -1e9
            for u in range(u0, nMj - 1):
                a, p0, tu = mI[u], mP[u], mT[u]
                cnt = 0
                for v in range(u + 1, nMj):
                    if cnt >= 4:
                        break
                    if mT[v] == tu and mI[v] - a >= 2 * P["wMaj"]:
                        cnt += 1
                        s = (mP[v] - p0) / (mI[v] - a)
                        if abs(s) / p0 * 100 <= self.maxSlope[nb]:
                            w, sc, _ = self._bestW(a, p0, s, tolAbs, refC, wLo, wHi, mI, mP, nI, nP, mS, nb)
                            if np.isfinite(w) and w > 0 and sc > bSc:
                                bSc, best = sc, (int(a), float(p0), float(s), float(w))
        if best is None and lines:
            a, p0, s = lines[0]
            w, sc, _ = self._bestW(a, p0, s, tolAbs, refC, wLo, wHi, mI, mP, nI, nP, mS, nb)
            if np.isfinite(w) and w > 0:
                best = (a, p0, s, float(w))
        if best is None or best[0] < first:
            return out
        a, p0, s, w = best
        out["ch"] = {"a": a, "p0": p0, "s": s, "w": w}
        out["planK"] = int(math.floor((refC - (p0 + s * (nb - a))) / w))
        jHi = nb - P["conf"]
        jLo = max(a + 2, max(first + 1, nb - P["lookback"]))
        for j in range(jHi, jLo - 1, -1):
            d, g = self.brk(j, out["ch"], tolAbs * c[j] / refC)
            if d:
                out["tgt"] = self._targets(j, g, d, w, refC)
                out["tgt"]["t1Hit"] = bool((h[j + 1:nb + 1] >= out["tgt"]["t1"]).any() if d == 1 else (l[j + 1:nb + 1] <= out["tgt"]["t1"]).any())
                break
        return out

    def _targets(self, j, g, d, w, refC):
        P = self.P
        lad = []
        for k in range(-P["chLadN"], P["chLadN"] + 1):
            lvl = g + d * k * w
            if lvl > 0 and abs(lvl - refC) <= (P["chLadN"] + 0.5) * w and (k == 0 or abs(lvl - refC) <= P["scBand"] / 100 * refC):
                lad.append((lvl, k))
        return {"dir": d, "g": g, "t1": max(0.05, g + d * w), "t2": max(0.05, g + d * 2 * w), "t1Hit": False, "ladder": lad, "j": j}

    def brk(self, j, ch, tolAbs):
        """f_break on structure bar j (needs j + conf closed)."""
        a, p0, s, w = ch["a"], ch["p0"], ch["s"], ch["w"]
        c, h, l, K = self.c, self.h, self.l, self.P["conf"]
        b0, b1 = p0 + s * (j - a), p0 + s * (j - 1 - a)
        k0 = math.floor((c[j] - b0) / w); k1 = math.floor((c[j - 1] - b1) / w)
        if k0 == k1:
            return 0, np.nan
        kk = max(k0, k1); up = k0 > k1
        q = np.arange(1, K + 1)
        gq = p0 + s * (j + q - a) + kk * w
        held = not ((c[j + q] <= gq).any() if up else (c[j + q] >= gq).any())
        far = (h[j + q] - gq).max() if up else (gq - l[j + q]).max()
        if held and far >= self.P["moveMult"] * tolAbs:
            return (1 if up else -1), b0 + kk * w
        return 0, np.nan

    def brk_band(self, j, ch, tolAbs, k):
        a, p0, s, w = ch["a"], ch["p0"], ch["s"], ch["w"]
        c, h, l, K = self.c, self.h, self.l, self.P["conf"]
        q = np.arange(1, K + 1)
        for side in (0, 1):
            kk = k + 1 if side == 0 else k
            g0 = p0 + s * (j - a) + kk * w
            g1 = p0 + s * (j - 1 - a) + kk * w
            up = side == 0 and c[j - 1] <= g1 and c[j] > g0
            dn = side == 1 and c[j - 1] >= g1 and c[j] < g0
            if up or dn:
                gq = p0 + s * (j + q - a) + kk * w
                held = not ((c[j + q] <= gq).any() if up else (c[j + q] >= gq).any())
                far = (h[j + q] - gq).max() if up else (gq - l[j + q]).max()
                if held and far >= self.P["moveMult"] * tolAbs:
                    return (1 if up else -1), g0
        return 0, np.nan

    # ── swing angles of the last completed swing (rebuilt at plan / new swing) ──
    def angles(self, nb):
        P, c, h, l = self.P, self.c, self.h, self.l
        mI, mP, mT = self.majors(nb)
        nM = len(mI)
        if nM < 2 or mT[-2] == mT[-1] or mI[-2] < self.first(nb) or nb < 2:
            return None
        a, pa, b, pb = int(mI[-2]), mP[-2], int(mI[-1]), mP[-1]
        x0 = max(self.first(nb), nb - P["angBars"])
        u = 2.0 * (h[x0:nb + 1].max() - l[x0:nb + 1].min()) / max(nb - x0, 1)
        if not (u > 0 and b > a):
            return None
        sw = (pb - pa) / max(b - a, 1)
        th = math.atan(abs(sw) / u); sg = 1.0 if sw >= 0 else -1.0
        s50, s25 = sg * u * math.tan(th * 0.5), sg * u * math.tan(th * 0.25)
        d = 1 if pb > pa else -1
        ag = {"a": a, "pa": pa, "b": b, "pb": pb, "dir": d, "deg": math.degrees(th), "s50": s50, "s25": s25,
              "mid": (pa + pb) / 2, "lv50": None, "lv25": None, "zone": None}
        for key, sl in (("lv50", s50), ("lv25", s25)):
            for j in range(b + 1, nb + 1):
                L = pa + sl * (j - a)
                if (d == 1 and l[j] <= L) or (d == -1 and h[j] >= L):
                    ag[key] = L
                    break
        for j in range(b + 1, nb + 1):
            L25 = pa + s25 * (j - a)
            if (d == 1 and c[j] < L25) or (d == -1 and c[j] > L25):
                ag["zone"] = L25
                break
        return ag


def line_at(ln, x):
    return ln[1] + ln[2] * (x - ln[0])


# ───────────────────────────── one session, walk-forward ──────────────────────────────
def run_session(S: Stock, k: int, P=P, cost: float = 0.0005, rng=None):
    """Simulate session k of stock S. Returns (trades, events, snapshot at the last closed candle)."""
    a0, b0 = S.sess[k]
    o, h, l, c, t, mins = S.o, S.h, S.l, S.c, S.t, S.mins
    if a0 < 400 or b0 - a0 < 3:
        return [], [], None
    sq_min = int(P["squareoff"][:2]) * 60 + int(P["squareoff"][3:])
    last_bar = b0 - 1
    while last_bar > a0 and mins[last_bar] > sq_min:
        last_bar -= 1                                      # ignore 15:15-15:30 for signals
    trades, events = [], []
    pl = None
    ag = None
    nMaj_seen = -1
    trS = None              # script's bounce / channel trade state
    moS = None              # script's momentum trade state
    lastBuy = (None, -10 ** 9); lastSell = (None, -10 ** 9)
    planBroken = False
    ctUp = ctDn = False
    snap = None
    gn_last_key = None
    for nb in range(a0, last_bar + 1):
        dec_t = t[nb] + pd.Timedelta(minutes=15)       # the chart bar on which the script acts
        hm = dec_t.hour * 60 + dec_t.minute
        sess_ok = P["entry_from"] <= hm < P["entry_to"]
        # ---- plan once a day, when the first bar of the day has closed
        if nb == a0:
            pl = S.plan(nb)
            planBroken = False
        nMaj = int(np.searchsorted(S.mjC, nb, side="right"))
        if nb == a0 or nMaj != nMaj_seen:
            ag = S.angles(nb)
            nMaj_seen = nMaj
        tolPct = S.tolPct[nb]
        aP = S.atrPct[nb]
        ch, tgt = pl["ch"], pl["tgt"]
        bz = S.bias_at(dec_t)
        hScore = None if bz is None else bz[0]
        hBias = 0 if hScore is None or not np.isfinite(hScore) else (1 if hScore >= 2 else -1 if hScore <= -2 else 0)

        # ---- TRADE MANAGER (bounce / channel trades): close beyond stop, or target touched
        if trS is not None and nb > trS["sig"]:
            d = trS["dir"]
            stop_hit = c[nb] < trS["stop"] if d == 1 else c[nb] > trS["stop"]
            tgt_hit = (h[nb] >= trS["target"]) if d == 1 else (l[nb] <= trS["target"])
            if stop_hit or tgt_hit:
                _close(trS, nb, "stop" if stop_hit else "target", c[nb] if stop_hit else trS["target"], o, t, cost)
                trades.append(trS); trS = None

        # ---- live channel break on this structure bar (not on the plan bar)
        if ch is not None and nb > pl["nb"]:
            tolL = tolPct / 100.0 * c[nb]
            jB = nb - P["conf"]
            if jB > pl["nb"] and jB - 1 > ch["a"] and not planBroken:
                bd, bg = S.brk_band(jB, ch, tolL, pl["planK"])
                if bd:
                    planBroken = True
                    tgt = pl["tgt"] = S._targets(jB, bg, bd, ch["w"], c[nb])
                    events.append(_ev(S, nb, "channel_break", bd, f"channel break {'up' if bd == 1 else 'down'} at {bg:.2f}, T1 {tgt['t1']:.2f}"))
                    blocked = hBias == -bd and not ((bd == 1 and ctUp) or (bd == -1 and ctDn))
                    if sess_ok and trS is None and not blocked:
                        eP = c[nb]
                        stX = bg - tolL if bd == 1 else bg + tolL
                        rr = (tgt["t1"] - eP) / max(eP - stX, 0.05) if bd == 1 else (eP - tgt["t1"]) / max(stX - eP, 0.05)
                        if rr >= P["minRR"]:
                            trS = _open(S, nb, "channel_break", bd, eP, stX, tgt["t1"], rr, f"break of {bg:.2f}")
            if tgt is not None and not tgt["t1Hit"] and ((h[nb] >= tgt["t1"]) if tgt["dir"] == 1 else (l[nb] <= tgt["t1"])):
                tgt["t1Hit"] = True

        # ---- nearest timing line, counter-trend state (needs angles)
        xNow = nb + 1.0
        lines = pl["lines"]
        cS = c[nb]
        nIdx, nDist = -1, 1e18
        for i, ln in enumerate(lines):
            vi = line_at(ln, nb)
            if abs(cS - vi) < nDist:
                nDist, nIdx = abs(cS - vi), i
        bandG = max(1.5 * tolPct / 100.0 * cS, 0.25 * aP / 100.0 * cS)
        ctUp = ctDn = False
        if hBias != 0 and ag is not None:
            v25G = ag["pa"] + ag["s25"] * (nb - ag["a"])
            nV = line_at(lines[nIdx], nb) if nIdx >= 0 else None
            ctUp = hBias == -1 and ag["dir"] == -1 and cS > v25G and (nIdx < 0 or (cS > nV and nDist > bandG))
            ctDn = hBias == 1 and ag["dir"] == 1 and cS < v25G and (nIdx < 0 or (cS < nV and nDist > bandG))

        # ---- MOMENTUM ENGINE on the closed candle nb
        atrVg = S.atr[nb]
        momTxt = None
        coiled = False
        if np.isfinite(atrVg) and atrVg > 0:
            mBuf = P["momBufPct"] / 100.0 * atrVg
            ht1, ht2 = S.bxH1[nb] - S.bxL1[nb], S.bxH2[nb] - S.bxL2[nb]
            coilNow = np.isfinite(ht1) and 0 < ht1 <= P["sqMaxAtr"] * atrVg
            coilPrev = np.isfinite(ht2) and 0 < ht2 <= P["sqMaxAtr"] * atrVg
            rngC = h[nb] - l[nb]
            rngOk = np.isfinite(S.atr[nb]) and rngC >= P["momRng"] * S.atr[nb]
            brkUp = coilPrev and c[nb] > S.bxH2[nb] + mBuf and rngOk and c[nb] >= h[nb] - 0.35 * rngC
            brkDn = coilPrev and c[nb] < S.bxL2[nb] - mBuf and rngOk and c[nb] <= l[nb] + 0.35 * rngC
            trapDir = 0; trapTaken = False
            if moS is not None and nb > moS["sig"]:
                moS["cnt"] += 1
                moS["ext"] = max(moS["ext"], h[nb]) if moS["dir"] == 1 else min(moS["ext"], l[nb])
                st_hit = l[nb] <= moS["stop"] if moS["dir"] == 1 else h[nb] >= moS["stop"]
                tg_hit = h[nb] >= moS["target"] if moS["dir"] == 1 else l[nb] <= moS["target"]
                if st_hit or tg_hit:
                    dirM, wasTrap, cnt = moS["dir"], moS["engine"] == "trap", moS["cnt"]
                    bh, bl, ext = moS["bh"], moS["bl"], moS["ext"]
                    if st_hit:
                        px = min(o[nb], moS["stop"]) if dirM == 1 else max(o[nb], moS["stop"])
                    else:
                        px = moS["target"]
                    _close(moS, nb, "stop" if st_hit else "target", px, o, t, cost)
                    trades.append(moS); moS = None
                    if st_hit and not wasTrap and cnt <= P["trapBars"]:
                        trapDir = -dirM
            if trapDir:
                tHt = bh - bl
                tStp = ext - mBuf if trapDir == 1 else ext + mBuf
                tTgt = bh + P["momTgtX"] * tHt if trapDir == 1 else bl - P["momTgtX"] * tHt
                tRR = (tTgt - c[nb]) / max(c[nb] - tStp, 0.05) if trapDir == 1 else (c[nb] - tTgt) / max(tStp - c[nb], 0.05)
                okSide = (tStp < c[nb] < tTgt) if trapDir == 1 else (tTgt < c[nb] < tStp)
                if okSide and tRR >= P["minRR"] and sess_ok:
                    trapTaken = True
                    moS = _open(S, nb, "trap", trapDir, c[nb], tStp, tTgt, tRR, f"failed box break {bl:.2f}-{bh:.2f}")
                    moS.update(cnt=0, ext=h[nb] if trapDir == 1 else l[nb], bh=bh, bl=bl)
            if (brkUp or brkDn) and not trapTaken:
                mD = 1 if brkUp else -1
                edge = S.bxH2[nb] if brkUp else S.bxL2[nb]
                mid = (S.bxH2[nb] + S.bxL2[nb]) / 2
                mStop = mid - mD * mBuf
                mTgt = edge + mD * P["momTgtX"] * ht2
                mRR = (mTgt - c[nb]) / max(c[nb] - mStop, 0.05) if mD == 1 else (c[nb] - mTgt) / max(mStop - c[nb], 0.05)
                mExt = c[nb] - edge if mD == 1 else edge - c[nb]
                if mExt <= P["momMaxExt"] * ht2 and mRR >= P["minRR"] and sess_ok and moS is None:
                    moS = _open(S, nb, "momentum", mD, c[nb], mStop, mTgt, mRR, f"4h box {S.bxL2[nb]:.2f}-{S.bxH2[nb]:.2f}")
                    moS.update(cnt=0, ext=h[nb] if mD == 1 else l[nb], bh=S.bxH2[nb], bl=S.bxL2[nb])
            elif coilNow and not trapTaken:
                coiled = True
                momTxt = (S.bxL1[nb] - mBuf, S.bxH1[nb] + mBuf, (S.bxH1[nb] + S.bxL1[nb]) / 2)

        # ---- panel + bounce signal (what the script does on the live bar)
        haveCh = ch is not None
        hasAng = ag is not None
        if not lines and not haveCh and not hasAng:
            continue
        px = c[nb]
        atrV = aP / 100.0 * px
        band = max(1.5 * tolPct / 100.0 * px, 0.25 * atrV)
        lv, nm = [], []
        for i, ln in enumerate(lines):
            lv.append(line_at(ln, xNow)); nm.append(f"L{i + 1} line")
            if pl["zones"][i] is not None:
                lv.append(pl["zones"][i]); nm.append(f"L{i + 1} cross zone")
        if tgt is not None:
            lv += [tgt["t1"], tgt["t2"]]; nm += ["T1 reached - profit level" if tgt["t1Hit"] else "T1 target", "T2 target"]
            for lvl, kq in tgt["ladder"]:
                if kq <= 0 or kq >= 3:
                    lv.append(lvl); nm.append("break level (90°)" if kq == 0 else f"90° level {kq}")
        if hasAng:
            lv += [ag["pa"] + ag["s50"] * (xNow - ag["a"]), ag["pa"] + ag["s25"] * (xNow - ag["a"])]
            nm += ["50% angle", "25% angle"]
            if ag["lv50"] is not None:
                lv.append(ag["lv50"]); nm.append("50% angle touch level")
            if ag["lv25"] is not None:
                lv.append(ag["lv25"]); nm.append("25% angle touch level")
            lv += [ag["mid"], ag["pb"], ag["pa"]]
            nm += ["swing 50% level", "swing high" if ag["dir"] == 1 else "swing low", "swing low" if ag["dir"] == 1 else "swing high"]
            if ag["zone"] is not None:
                lv.append(ag["zone"]); nm.append("25° break zone")
        if haveCh:
            base = ch["p0"] + ch["s"] * (xNow - ch["a"])
            stp = ch["w"] / 2
            kD = int(math.floor((px - base) / stp))
            for kk in range(kD - 1, kD + 3):
                lv.append(base + kk * stp); nm.append("channel line" if kk % 2 == 0 else "channel 50%")
        sup = res = None; supN = resN = ""
        for v, n_ in zip(lv, nm):
            anyD = "T2" in n_ or "channel" in n_
            if "T1 reached" in n_ and abs(v - px) > band:
                continue
            if v <= px and (sup is None or v > sup) and (v >= px - 3 * atrV or anyD):
                sup, supN = v, n_
            if v > px and (res is None or v < res) and (v <= px + 3 * atrV or anyD):
                res, resN = v, n_
        l1 = lv[0] if lines else None
        nValC = line_at(lines[nIdx], nb) if nIdx >= 0 else None
        nVal = line_at(lines[nIdx], xNow) if nIdx >= 0 else None
        vA25 = ag["pa"] + ag["s25"] * (nb - ag["a"]) if hasAng else None
        angBull = hasAng and cS > vA25
        posCh = None
        if haveCh:
            f_ = (px - (ch["p0"] + ch["s"] * (xNow - ch["a"]))) / ch["w"]
            posCh = f_ - math.floor(f_)
        bull = (cS > nValC) if nIdx >= 0 else (posCh < 0.5) if haveCh else angBull
        bigBull = (px > l1) if lines else bull
        onLine = nIdx >= 0 and abs(cS - nValC) <= band
        clusterSoon = any(-1 <= x - xNow <= 3 for x, _ in pl["clusters"])
        nearSup = sup is not None and px - sup <= band
        nearRes = res is not None and res - px <= band
        zRrB = (res - px) / max(px - (sup - band), 0.05) if sup is not None and res is not None else None
        zRrS = (px - sup) / max((res + band) - px, 0.05) if sup is not None and res is not None else None
        sideways, legTrend = _sideways(S, nb, px, atrV, P)
        zPos = posCh
        if clusterSoon:
            act = "WAIT: time cluster"
        elif onLine:
            act = "ON THE LINE"
        elif sideways:
            act = "SIDEWAYS"
        elif (nearSup and "T1 reached" in supN) or (nearRes and "T1 reached" in resN):
            act = "AT T1 (reached)"
        elif (nearSup and bull and zRrB is not None and zRrB < P["minRR"]) or (nearRes and not bull and zRrS is not None and zRrS < P["minRR"]):
            act = "SQUEEZED"
        elif nearSup and bull and zPos is not None and zPos > 0.8 and (tgt is None or tgt["dir"] != 1):
            act = "SUPPORT, TOP OF BAND"
        elif nearRes and not bull and zPos is not None and zPos < 0.2 and (tgt is None or tgt["dir"] != -1):
            act = "RESISTANCE, BOTTOM OF BAND"
        elif nearSup and bull:
            act = "BUY ZONE"
        elif nearRes and not bull:
            act = "SELL ZONE"
        elif nearSup and not bull:
            act = "AT SUPPORT, TREND DOWN"
        elif nearRes and bull:
            act = "AT RESISTANCE, UPTREND"
        else:
            act = "MIDDLE"
        # the levels the candle actually tested
        cO, cH, cL, cC = o[nb], h[nb], l[nb], c[nb]
        lvS = lvR = None; lvSN = lvRN = ""
        for v, n_ in zip(lv, nm):
            if "T1 reached" in n_:
                continue
            if cL <= v + band and cL >= v - 2 * band and cC > v and (lvS is None or v > lvS):
                lvS, lvSN = v, n_
            if cH >= v - band and cH <= v + 2 * band and cC < v and (lvR is None or v < lvR):
                lvR, lvRN = v, n_
        gn = _gann(S, nb, xNow, px, atrV, band, sideways, ag, P)
        if gn and gn["sq"] and gn["key"] != gn_last_key:
            gn_last_key = gn["key"]
            events.append(_ev(S, nb, "gann_square", -1 if gn["dir"] == 1 else 1, gn["txt"]))
        confB = sum(1 for v in lv if lvS is not None and abs(v - lvS) <= band)
        confS = sum(1 for v in lv if lvR is not None and abs(v - lvR) <= band)
        rngC = cH - cL
        bodyTop, bodyBot = max(cO, cC), min(cO, cC)
        sizeOk = rngC >= P["sizeMin"] / 100.0 * atrV and rngC > 0
        cO2, cC2 = o[nb - 1], c[nb - 1]
        bullEng = cC > cO and cO2 > cC2 and cC >= cO2 and cO <= cC2
        bearEng = cC < cO and cO2 < cC2 and cC <= cO2 and cO >= cC2
        hammer = rngC > 0 and (bodyBot - cL) >= P["wickMin"] / 100 * rngC and cC >= cL + 0.6 * rngC
        shooter = rngC > 0 and (cH - bodyTop) >= P["wickMin"] / 100 * rngC and cC <= cL + 0.4 * rngC
        chBull = tgt is not None and tgt["dir"] == 1 and not tgt["t1Hit"] and cC > tgt["g"]
        chBear = tgt is not None and tgt["dir"] == -1 and not tgt["t1Hit"] and cC < tgt["g"]
        trendB = (bull and (not lines or bigBull)) or chBull
        trendS = (not bull and (not lines or not bigBull)) or chBear
        tgB = tgS = None; tgBN = tgSN = ""
        for v, n_ in zip(lv, nm):
            if "T1 reached" in n_:
                continue
            if v > cC + band and (tgB is None or v < tgB):
                tgB, tgBN = v, n_
            if v < cC - band and (tgS is None or v > tgS):
                tgS, tgSN = v, n_
        stopB = min(cL, lvS) - 0.5 * band if lvS is not None else None
        stopS = max(cH, lvR) + 0.5 * band if lvR is not None else None
        rrB = (tgB - cC) / max(cC - stopB, 0.05) if stopB is not None and tgB is not None else None
        rrS = (cC - tgS) / max(stopS - cC, 0.05) if stopS is not None and tgS is not None else None
        buySet = lvS is not None and trendB and sizeOk and cC > cO and (hammer or bullEng)
        sellSet = lvR is not None and trendS and sizeOk and cC < cO and (shooter or bearEng)
        zQ = None
        if haveCh:
            fQ = (cC - (ch["p0"] + ch["s"] * (xNow - ch["a"]))) / ch["w"]
            zQ = fQ - math.floor(fQ)
        edgeB = zQ is None or zQ <= 0.8 or chBull
        edgeS = zQ is None or zQ >= 0.2 or chBear
        ctB = hBias == -1 and ctUp
        ctS = hBias == 1 and ctDn
        biasNoB = hBias == -1 and not ctB
        biasNoS = hBias == 1 and not ctS
        common = not onLine and not clusterSoon and not sideways and sess_ok and trS is None
        buyOk = buySet and not biasNoB and edgeB and common and confB >= P["minConf"] and rrB is not None and rrB >= P["minRR"]
        sellOk = sellSet and not biasNoS and edgeS and common and confS >= P["minConf"] and rrS is not None and rrS >= P["minRR"]
        sig = None
        if buyOk and (lastBuy[0] is None or abs(lvS - lastBuy[0]) > band or nb - lastBuy[1] >= P["coolBars"]):
            lastBuy = (lvS, nb)
            trS = _open(S, nb, "bounce_ct" if ctB else "bounce", 1, cC, stopB, tgB, rrB,
                        f"{'hammer' if hammer else 'bullish engulfing'} at {lvSN} {lvS:.2f}, target {tgBN}")
            sig = "BUY"
        if sellOk and trS is None and (lastSell[0] is None or abs(lvR - lastSell[0]) > band or nb - lastSell[1] >= P["coolBars"]):
            lastSell = (lvR, nb)
            trS = _open(S, nb, "bounce_ct" if ctS else "bounce", -1, cC, stopS, tgS, rrS,
                        f"{'shooting star' if shooter else 'bearish engulfing'} at {lvRN} {lvR:.2f}, target {tgSN}")
            sig = "SELL"
        snap = {
            "sym": S.sym, "ts": t[nb], "close": cC, "bias": hBias, "bias_score": None if hScore is None or not np.isfinite(hScore) else int(hScore),
            "trend": "on line" if onLine else ("bullish" if bull else "bearish"), "action": act,
            "support": sup, "support_name": supN, "resistance": res, "resistance_name": resN,
            "coiled": coiled, "oco_sell": momTxt[0] if momTxt else None, "oco_buy": momTxt[1] if momTxt else None,
            "gann": gn["txt"] if gn else "", "gann_square": bool(gn and gn["sq"]), "signal": sig,
            "lines": len(lines), "channel_w": ch["w"] if ch else None, "ct_buy": ctUp, "ct_sell": ctDn,
        }
    # square off whatever is still open at 15:15 (close of the 15:00 bar); on a session that is
    # still running, an open trade is marked at the last close and a fresh signal is "pending"
    complete = mins[last_bar] == sq_min
    for st in (trS, moS):
        if st is None:
            continue
        if st["sig"] >= last_bar:
            if not complete:
                st.update(status="pending", fill=None, R=np.nan, outcome="pending")
                trades.append(st)
            continue                                         # no bar left today to fill it
        _close(st, last_bar, "squareoff", c[last_bar], o, t, cost)
        if not complete and st.get("fill") is not None and np.isfinite(st.get("R", np.nan)):
            st.update(outcome="open", status="open")
        trades.append(st)
    trades = [x for x in trades if x.get("fill") is not None or x.get("status") == "pending"]
    if rng is not None:
        for x in trades:
            x["random_R"] = _random_twin(S, x, rng, cost, P)
    return trades, events, snap


def _ev(S, nb, kind, d, txt):
    return {"sym": S.sym, "ts": S.t[nb], "event": kind, "dir": d, "text": txt}


def _open(S, nb, engine, d, entry, stop, tgt, rr, why):
    return {"sym": S.sym, "engine": engine, "side": "long" if d == 1 else "short", "dir": d, "sig": nb,
            "signal_ts": S.t[nb] + pd.Timedelta(minutes=15), "script_entry": float(entry), "stop": float(stop),
            "target": float(tgt), "rr": round(float(rr), 2), "why": why}


def _close(st, nb, outcome, px, o, t, cost):
    """Paper fill = open of the bar after the signal candle; exit as the script decides."""
    e = st["sig"] + 1
    st["exit_ts"] = t[nb] + pd.Timedelta(minutes=15)
    st["outcome"] = outcome
    if e > nb:
        st["fill"] = None
        return
    fill = o[e]
    d = st["dir"]
    risk = d * (fill - st["stop"])
    st["entry_ts"] = t[e]
    st["status"] = "closed"
    if risk <= 0:                       # opened beyond the stop: the trade cannot be taken
        st.update(fill=float(fill), exit=float(fill), outcome="skipped: opened past the stop", R=np.nan, net_pct=np.nan)
        return
    if risk / fill < 0.001:             # stop within 0.1 % of the fill: R would be meaningless
        st.update(fill=float(fill), exit=float(fill), outcome="skipped: stop within 0.1% of the fill", R=np.nan, net_pct=np.nan)
        return
    st["fill"] = float(fill)
    st["exit"] = float(px)
    st["net_pct"] = d * (px - fill) / fill * 100 - 2 * cost * 100
    st["R"] = st["net_pct"] / (risk / fill * 100)
    st["risk_pct"] = risk / fill * 100


def _random_twin(S, x, rng, cost, P, draws=3):
    """Same stock, same side, same stop and target distance, random bar of a random earlier session."""
    if not np.isfinite(x.get("R", np.nan)):
        return np.nan
    d = x["dir"]
    sp = x["risk_pct"] / 100
    tp = abs(x["target"] / x["fill"] - 1)
    close_stop = x["engine"] in ("bounce", "bounce_ct", "channel_break")
    sq_min = int(P["squareoff"][:2]) * 60 + int(P["squareoff"][3:])
    out = []
    for _ in range(draws * 3):
        if len(out) >= draws:
            break
        k = int(rng.integers(0, len(S.sess)))
        a, b = S.sess[k]
        idx = [i for i in range(a + 1, b) if P["entry_from"] + 15 <= S.mins[i] <= P["entry_to"]]
        if not idx:
            continue
        e = int(rng.choice(idx))
        last = max(i for i in range(a, b) if S.mins[i] <= sq_min)
        fill = S.o[e]
        stop, tgt = fill * (1 - d * sp), fill * (1 + d * tp)
        px = None
        for j in range(e, last + 1):
            if close_stop:
                if (S.c[j] < stop) if d == 1 else (S.c[j] > stop):
                    px = S.c[j]; break
            elif (S.l[j] <= stop) if d == 1 else (S.h[j] >= stop):
                px = min(S.o[j], stop) if d == 1 and j > e else max(S.o[j], stop) if j > e else stop; break
            if (S.h[j] >= tgt) if d == 1 else (S.l[j] <= tgt):
                px = tgt; break
        if px is None:
            px = S.c[last]
        out.append((d * (px - fill) / fill * 100 - 2 * cost * 100) / (sp * 100))
    return float(np.mean(out)) if out else np.nan


def _sideways(S, nb, px, atrV, P):
    mI, mP, mT = S.majors(nb)
    nMs = len(mP)
    if nMs < 4:
        return False, False
    lim = P["sideMult"] * P["zzMult"] * atrV
    side = all(abs(mP[k] - mP[k - 1]) < lim for k in range(nMs - 3, nMs))
    iL, pL = mI[-1], mP[-1]
    fromLow = mT[-1] == -1
    ext = max(px, pL) if fromLow else min(px, pL)
    if iL + 1 <= nb:
        seg = S.h[iL + 1:nb + 1] if fromLow else S.l[iL + 1:nb + 1]
        ext = max(ext, seg.max()) if fromLow else min(ext, seg.min())
    leg = ext - pL if fromLow else pL - ext
    if side and leg >= lim:
        return False, True
    return side, False


def _gann(S, nb, xNow, px, atrV, band, sideways, ag, P):
    mI, mP, mT = S.majors(nb)
    nMs = len(mP)
    if nMs < 3:
        return None
    gR, gT, gPA, gPB = 0.0, 0, None, None
    bN = nb + 1
    for k in range(nMs - 1, 0, -1):
        if mI[k] < bN - P["gnLb"]:
            break
        dk, rk = mI[k] - mI[k - 1], abs(mP[k] - mP[k - 1])
        if dk >= P["gnMinB"] and rk > gR:
            gR, gT, gPA, gPB = rk, dk, mP[k - 1], mP[k]
    if gR <= 0:
        return {"sq": False, "txt": "no usable DNA swing yet", "key": None, "dir": 0}
    gS = gR / gT
    gI0, gP0 = mI[-1], mP[-1]
    gnD = -mT[-1]
    gPe = max(px, gP0) if gnD == 1 else min(px, gP0)
    if gI0 + 1 <= nb:
        gPe = max(gPe, S.h[gI0 + 1:nb + 1].max()) if gnD == 1 else min(gPe, S.l[gI0 + 1:nb + 1].min())
    gEl = xNow - gI0
    gTol = max(1.0, P["gnTol"] / 100.0 * gT)
    gDMin, name = 1e9, ""
    for m in range(5):
        gd = (gI0 + abs(gPe - gP0) / gS if m == 0 else gI0 + m * 0.5 * gT) - xNow
        if gd >= -gTol and abs(gd) < abs(gDMin):
            gDMin, name = gd, "range/S" if m == 0 else f"{m * 0.5:g}T"
    timeSq = abs(gDMin) <= gTol
    best, qtxt = 1e18, "-"
    for q in range(-8, 13):
        lvq = min(gPA, gPB) + gR * q / 4.0
        if lvq > 0 and abs(lvq - px) <= 6 * atrV and abs(lvq - px) < best:
            best, qtxt = abs(lvq - px), f"{q * 25}% {lvq:.2f}"
    gA1 = gP0 + gnD * gS * gEl
    on = best <= band or abs(px - gA1) <= band
    if ag is not None:
        on = on or abs(px - (ag["pa"] + ag["s50"] * (xNow - ag["a"]))) <= band or abs(px - (ag["pa"] + ag["s25"] * (xNow - ag["a"]))) <= band
    sq = timeSq and on and not sideways
    turn = "TOP: sell side" if gnD == 1 else "BOTTOM: buy side"
    due = ("no time square ahead" if not name else
           f"{name} {'due now' if abs(gDMin) < 0.5 else f'in {gDMin:.1f} bars' if gDMin > 0 else f'{-gDMin:.1f} bars ago'}")
    txt = f"{'SQUARE NOW: ' + turn if sq else 'time due, price off-level' if timeSq else 'no square'}; {due}; level {qtxt}"
    return {"sq": sq, "time": timeSq, "txt": txt, "key": int(xNow + gDMin) * 7 + int(gI0), "dir": gnD}
