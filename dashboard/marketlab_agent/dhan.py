"""
dhan.py — minimal DhanHQ v2 client: login, NSE security IDs, daily history and last-traded prices.

Endpoints and payloads follow Dhan's official Python SDK (dhanhq 2.3.0):
  POST https://auth.dhan.co/app/generateAccessToken?dhanClientId=&pin=&totp=     -> {"accessToken": ...}
  POST https://api.dhan.co/v2/charts/historical   {securityId, exchangeSegment, instrument, expiryCode, oi, fromDate, toDate}
                                                   -> {open:[], high:[], low:[], close:[], volume:[], timestamp:[epoch s]}
  POST https://api.dhan.co/v2/marketfeed/ltp       {"NSE_EQ": [ids], "IDX_I": [13]}
  headers: access-token, client-id
Security IDs for NSE stocks are NSE's exchange tokens (Dhan scrip master; Upstox's public list as a fallback).

Credentials come only from environment variables (GitHub secrets), never from files in the repo:
  DHAN_CLIENT_ID      your Dhan client ID                 (required)
  DHAN_ACCESS_TOKEN   a token from web.dhan.co            (works until it expires, about a day)
  DHAN_PIN + DHAN_TOTP_SECRET                             (optional: lets every run log in by itself)
The Data APIs plan must be active on the account, or Dhan answers without prices.
"""

from __future__ import annotations

import base64
import csv
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import struct
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

API = "https://api.dhan.co/v2"
AUTH = "https://auth.dhan.co/app/generateAccessToken"
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
UPSTOX_NSE = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
INDEX_IDS = {"NIFTY": 13, "BANKNIFTY": 25, "FINNIFTY": 27, "MIDCPNIFTY": 442}
IDS_CACHE = os.path.join(config.DATA_DIR, "dhan_ids.json")


class DhanError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(os.environ.get("DHAN_CLIENT_ID")) and bool(
        os.environ.get("DHAN_ACCESS_TOKEN") or (os.environ.get("DHAN_PIN") and os.environ.get("DHAN_TOTP_SECRET")))


def totp(secret: str) -> str:
    """RFC 6238 six-digit code from the text key shown under Dhan's TOTP QR code."""
    sec = re.sub(r"[\s-]", "", secret).upper()
    key = base64.b32decode(sec + "=" * (-len(sec) % 8))
    h = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000).zfill(6)


def _req(url, body=None, headers=None, method=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": "application/json", "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw)
        except Exception:
            j = {"raw": raw[:200].decode(errors="replace")}
        raise DhanError(f"HTTP {e.code}: {_msg(j)}") from None
    return json.loads(raw) if raw else {}


def _msg(j):
    for k in ("errorMessage", "message", "remarks", "errorCode", "error", "raw"):
        if isinstance(j, dict) and j.get(k):
            return str(j[k])[:200]
    return str(j)[:200]


class Client:
    def __init__(self, log=print):
        self.log = log
        self.cid = os.environ.get("DHAN_CLIENT_ID", "").strip()
        if not self.cid:
            raise DhanError("DHAN_CLIENT_ID is not set")
        self.token = self._login()
        self.calls = 0

    def _login(self) -> str:
        pin, sec = os.environ.get("DHAN_PIN", "").strip(), os.environ.get("DHAN_TOTP_SECRET", "").strip()
        if pin and sec:
            q = urllib.parse.urlencode({"dhanClientId": self.cid, "pin": pin, "totp": totp(sec)})
            j = _req(f"{AUTH}?{q}", body={})
            if j.get("accessToken"):
                self.log("dhan: logged in with PIN + TOTP")
                return j["accessToken"]
            self.log(f"dhan: PIN + TOTP login refused ({_msg(j)}); trying DHAN_ACCESS_TOKEN")
        tok = os.environ.get("DHAN_ACCESS_TOKEN", "").strip()
        if not tok:
            raise DhanError("no usable Dhan login: set DHAN_ACCESS_TOKEN, or DHAN_PIN and DHAN_TOTP_SECRET")
        return tok

    def post(self, path, body):
        """Dhan allows a few data requests a second; stay well under it and retry once on a rate-limit answer."""
        for attempt in range(3):
            time.sleep(0.25)
            self.calls += 1
            try:
                return _req(API + path, {**body, "dhanClientId": self.cid},
                            {"access-token": self.token, "client-id": self.cid})
            except DhanError as e:
                if "429" in str(e) or "805" in str(e) or "Too many" in str(e):
                    time.sleep(2 + 3 * attempt)
                    continue
                raise
        raise DhanError(f"rate limited on {path}")

    # ── history ──────────────────────────────────────────────────────────────
    def daily(self, sec_id: int, start: str, end: str, index=False) -> list[tuple]:
        """[(date 'YYYY-MM-DD', o, h, l, c, v)] — asked for in 4-year pieces to stay inside any range limit."""
        import datetime as dt
        out, a, z = [], dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        while a <= z:
            b = min(z, a.replace(year=a.year + 4))
            j = self.post("/charts/historical", {
                "securityId": str(sec_id), "exchangeSegment": "IDX_I" if index else "NSE_EQ",
                "instrument": "INDEX" if index else "EQUITY", "expiryCode": 0, "oi": False,
                "fromDate": a.isoformat(), "toDate": (b + dt.timedelta(days=1)).isoformat()})
            ts = j.get("timestamp") or []
            for i, t in enumerate(ts):
                d = (dt.datetime.utcfromtimestamp(float(t)) + dt.timedelta(hours=5, minutes=30)).date().isoformat()
                out.append((d, j["open"][i], j["high"][i], j["low"][i], j["close"][i], (j.get("volume") or [0] * len(ts))[i]))
            a = b + dt.timedelta(days=1)
        seen, rows = set(), []
        for r in sorted(out):
            if r[0] not in seen:
                seen.add(r[0])
                rows.append(r)
        return rows

    # ── live ─────────────────────────────────────────────────────────────────
    def ltp(self, ids: dict[str, int]) -> dict[str, float]:
        """{symbol: last price}; up to 1000 instruments per request. NIFTY etc. go in the index segment."""
        back = {}
        for s, v in ids.items():
            back[("IDX_I" if s in INDEX_IDS else "NSE_EQ", str(v))] = s
        out = {}
        keys = list(back)
        for i in range(0, len(keys), 900):
            part = keys[i:i + 900]
            body = {}
            for seg, v in part:
                body.setdefault(seg, []).append(int(v))
            j = self.post("/marketfeed/ltp", body)
            data = j.get("data") or {}
            for seg, rows in data.items():
                for sid, x in (rows or {}).items():
                    s = back.get((seg, str(sid)))
                    p = (x or {}).get("last_price")
                    if s and p:
                        out[s] = float(p)
        return out


# ── symbol -> security id ─────────────────────────────────────────────────────
def security_ids(symbols: list[str], log=print) -> dict[str, int]:
    """NSE symbol -> Dhan security id. Dhan's scrip master first, Upstox's public NSE list (same NSE tokens) second."""
    d = {}
    if os.path.isfile(IDS_CACHE) and time.time() - os.path.getmtime(IDS_CACHE) < 3 * 86400:
        with open(IDS_CACHE, encoding="utf-8") as f:
            d = json.load(f)
    if len(d) < 1000:
        d = {}
        try:
            raw = urllib.request.urlopen(urllib.request.Request(SCRIP_MASTER, headers={"User-Agent": "Mozilla/5.0"}), timeout=120).read().decode()
            rows = csv.DictReader(io.StringIO(raw))
            for r in rows:
                g = {k.upper(): (v or "").strip() for k, v in r.items() if k}
                exch = g.get("SEM_EXM_EXCH_ID") or g.get("EXCH_ID")
                seg = g.get("SEM_SEGMENT") or g.get("SEGMENT")
                inst = g.get("SEM_INSTRUMENT_NAME") or g.get("INSTRUMENT")
                series = g.get("SEM_SERIES") or g.get("SERIES")
                sym = g.get("SEM_TRADING_SYMBOL") or g.get("UNDERLYING_SYMBOL") or g.get("SYMBOL_NAME")
                sid = g.get("SEM_SMST_SECURITY_ID") or g.get("SECURITY_ID")
                if exch == "NSE" and seg == "E" and inst in ("EQUITY", "") and sym and sid and series in ("EQ", "BE", "BZ", ""):
                    if sym not in d or series == "EQ":
                        d[sym] = int(float(sid))
            log(f"dhan: scrip master {len(d)} NSE stocks")
        except Exception as e:
            log(f"dhan: scrip master failed ({e}); using Upstox's NSE list")
        if len(d) < 1000:
            raw = urllib.request.urlopen(urllib.request.Request(UPSTOX_NSE, headers={"User-Agent": "Mozilla/5.0"}), timeout=120).read()
            for x in json.loads(gzip.decompress(raw)):
                if x.get("segment") == "NSE_EQ" and x.get("trading_symbol") and (x.get("instrument_type") == "EQ" or x["trading_symbol"] not in d):
                    d[x["trading_symbol"]] = int(x["exchange_token"])
        if len(d) > 1000:
            with open(IDS_CACHE, "w", encoding="utf-8") as f:
                json.dump(d, f)
    out = {s: d[s] for s in symbols if s in d}
    for s in symbols:
        if s in INDEX_IDS:
            out[s] = INDEX_IDS[s]
    missing = [s for s in symbols if s not in out]
    if missing:
        log(f"dhan: no security id for {len(missing)}: {', '.join(missing[:12])}")
    return out
