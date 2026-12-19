"""
config.py — settings for the Market Lab swing agent (Nifty 500 + F&O pages).

Override any key with marketlab_agent/config.json (shallow-merged).
Secrets never live here: Dhan keys come from environment variables (GitHub secrets).
"""

from __future__ import annotations

import copy
import json
import os

AGENT_DIR = os.path.dirname(os.path.abspath(__file__))
DASHBOARD_DIR = os.path.dirname(AGENT_DIR)
UNIVERSE_DIR = os.path.join(AGENT_DIR, "universe")      # committed snapshots of the NSE lists (fallback)
STATE_DIR = os.environ.get("MARKETLAB_STATE", os.path.join(AGENT_DIR, "state"))
DATA_DIR = os.path.join(STATE_DIR, "data")              # price cache: NOT published (kept in the Actions cache)
REPORT_DIR = os.path.join(STATE_DIR, "reports")         # backtest results + pages: published on the data branch
for _d in (STATE_DIR, DATA_DIR, REPORT_DIR):
    os.makedirs(_d, exist_ok=True)

DEFAULTS: dict = {
    # Price history. "auto" = Dhan when DHAN_CLIENT_ID is set, otherwise Yahoo.
    # Dhan's daily candles are not split/bonus adjusted, so the loader adjusts them (see data.adjust_splits).
    "history_source": "auto",              # auto | dhan | yahoo
    "history_start": "2014-01-01",         # ~1 year of warm-up for the 200-day average + 10 years of trades
    "backtest_start": "2015-01-01",        # first signal date counted in the tests

    # Delivery (CNC) round trip used by Market Lab: STT 0.1% x2, stamp, exchange, SEBI, DP charge, GST, 0.05% slippage a side
    "cost_round_trip": 0.00341,

    # Out-of-sample cut for the leaderboard (results after this date were not used to pick anything)
    "oos_cut": "2022-01-01",

    # The traded system (Market Lab's candidate)
    "system_strategy": "VCP tightening break",
    "system_exit": "rr3_40",
    "system_slots": 10,
    "system_capital": 1_000_000,

    # Page
    "risk_per_trade_inr": 1000,            # shown as a suggested quantity next to each signal
    "recent_days": 15,                     # closed trades shown under "recent"
}


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = os.path.join(AGENT_DIR, "config.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg
