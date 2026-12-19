"""
universe.py — the Nifty 500 and F&O stock lists, refreshed from the official sources on every run.

  Nifty 500 : NSE Indices' constituent file (niftyindices.com), the same file NSE links to
  F&O       : NSE's list of underlyings in the F&O segment (nseindia.com/api/underlying-information)

If a download fails (NSE often blocks data-centre IPs), the committed snapshot in universe/ is used and the
page says so. The snapshots were taken on 19 Dec 2026: 500 stocks and 218 F&O stocks.
"""

from __future__ import annotations

import io
import json
import os
import time
import urllib.request

import pandas as pd

from . import config

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/130.0 Safari/537.36", "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}
N500_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"
FNO_URL = "https://www.nseindia.com/api/underlying-information"
SNAP_N500 = os.path.join(config.UNIVERSE_DIR, "nifty500.csv")
SNAP_FNO = os.path.join(config.UNIVERSE_DIR, "fno.csv")
META = os.path.join(config.REPORT_DIR, "universe.json")


def _get(url, headers=None, timeout=30, opener=None):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with (opener or urllib.request.build_opener()).open(req, timeout=timeout) as r:
        return r.read()


def fetch_nifty500() -> pd.DataFrame:
    raw = _get(N500_URL, {"Referer": "https://www.niftyindices.com/"})
    d = pd.read_csv(io.BytesIO(raw))
    d = d.rename(columns={"Symbol": "Symbol", "Industry": "Industry", "Series": "Series"})
    if len(d) < 450 or "Symbol" not in d:
        raise ValueError(f"unexpected Nifty 500 file ({len(d)} rows)")
    return d[["Symbol", "Industry", "Series"]]


def fetch_fno() -> pd.DataFrame:
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    _get("https://www.nseindia.com/", opener=op)                 # NSE wants its cookies first
    time.sleep(1)
    j = json.loads(_get(FNO_URL, {"Referer": "https://www.nseindia.com/products-services/equity-derivatives-list-underlyings-information"},
                        opener=op))
    syms = [x["symbol"] for x in j["data"]["UnderlyingList"]]
    if len(syms) < 150:
        raise ValueError(f"unexpected F&O list ({len(syms)} stocks)")
    return pd.DataFrame({"Symbol": syms})


def refresh(log=print) -> dict:
    """Download both lists; keep the snapshot when a download fails. Returns the metadata written to universe.json."""
    meta = {"time": int(time.time())}
    for name, fn, snap in (("nifty500", fetch_nifty500, SNAP_N500), ("fno", fetch_fno, SNAP_FNO)):
        try:
            d = fn()
            d.to_csv(snap, index=False)
            meta[name] = {"source": "live", "n": len(d)}
            log(f"universe: {name} {len(d)} stocks (downloaded)")
        except Exception as e:
            meta[name] = {"source": "snapshot", "n": len(pd.read_csv(SNAP_N500 if name == 'nifty500' else SNAP_FNO)),
                          "error": f"{type(e).__name__}: {str(e)[:120]}"}
            log(f"universe: {name} download failed ({e}); using the committed snapshot")
    with open(META, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    return meta


def meta() -> dict:
    try:
        with open(META, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def nifty500() -> pd.DataFrame:
    d = pd.read_csv(SNAP_N500)
    return d[d.Series.isin(["EQ", "BE", "BZ"])]                # REITs (series RR) are not stocks


def fno() -> list[str]:
    return pd.read_csv(SNAP_FNO).Symbol.tolist()


def lists() -> dict[str, list[str]]:
    n = nifty500().Symbol.tolist()
    f = fno()
    return {"nifty500": n, "fno": f, "all": sorted(set(n) | set(f))}


def industries() -> dict[str, str]:
    return dict(zip(pd.read_csv(SNAP_N500).Symbol, pd.read_csv(SNAP_N500).Industry))
