# Market Lab swing system — Nifty 500 and F&O pages

Two new pages on the dashboard site, in the same style as the Nifty 200 page:

| Page | Address |
|---|---|
| Nifty 500 | `https://pankygr8.github.io/tradingview-mcp-jackson/nifty500/` |
| F&O stocks | `https://pankygr8.github.io/tradingview-mcp-jackson/fno/` |

Each page shows:
- **Paper record**: forward-only log from the first run. Every buy-list signal (market filter on) is logged the day it fires and followed on real daily bars with the backtest's rules: one trade per stock, at most 10 open. Its win rate and R per trade sit next to the backtest's, so after a few months you can see whether live matches the test. New buys and closed trades go to Telegram when `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` are set (the same secrets as the crypto agent).
- **Buy list**: stocks where the system fired at the latest close (buy next open), with stop, 3R target and quantity for ₹1,000 risk
- **Forming**: stocks tight near their 52-week high, with the trigger price, distance and the volume needed
- **Other signals** from any of the 23 strategies that beat the universe on 10 years of data
- **Open trades** and trades closed in the last 15 days
- **System backtest** (₹10 lakh, 10 slots, since 2015) against Nifty 50 and the equal-weight universe, with and without the market filter
- **All 23 strategies**: best exit each, win %, net % and R per trade after costs, excess over the universe, before/after 2022, t-stat, every year
- **Where it works**: sector, liquidity, base width, relative strength

The rules are ported from [heysanjeevv/market-lab](https://github.com/heysanjeevv/market-lab) (MIT licence, see `LICENSE-marketlab`).

## Stock lists
- **Nifty 500**: NSE Indices' constituent file (`niftyindices.com/IndexConstituent/ind_nifty500list.csv`). REITs are left out.
- **F&O**: NSE's list of F&O underlyings (`nseindia.com/api/underlying-information`), 218 stocks on 19 Dec 2026.

Both are downloaded again on every daily run. When NSE blocks GitHub's servers, the committed snapshot in `universe/` is used, and the page says "snapshot".

## Prices: Dhan or Yahoo
Add these **repository secrets** to use your Dhan Data APIs plan. Go to GitHub → Settings → Secrets and variables → Actions → New repository secret:

| Secret | What |
|---|---|
| `DHAN_CLIENT_ID` | Your Dhan client ID |
| `DHAN_PIN` | Your Dhan login PIN |
| `DHAN_TOTP_SECRET` | The text key under the QR code in Dhan → Profile → Trading & Data APIs → Setup TOTP |
| `DHAN_ACCESS_TOKEN` | Optional, instead of PIN + TOTP. It expires in about a day, so it doesn't suit daily runs. |

With PIN + TOTP, each run logs in by itself. GitHub encrypts secrets and never shows them in logs. Without any Dhan secrets, the job uses Yahoo Finance, like the Nifty 200 page.

**Dhan's daily candles are not adjusted for splits and bonuses.** The loader finds those jumps and rescales the older bars. It checks three things: the open matches a split/bonus ratio within 3%, the close matches within 8%, and trading volume afterwards rose by at least 0.7 × the ratio. Every adjustment is listed at the bottom of each page so you can check it. The same check runs on Yahoo data, which missed the MOTILALOFS (Jan 2024) and TRENT (Jan 2026) bonuses in the Nifty 200 cache.

The price cache is kept in GitHub's Actions cache and is **not** published, because broker and Yahoo data can't be redistributed. Only the results and pages go to the public `agent-data` branch.

## Schedule (`.github/workflows/marketlab-agent.yml`)
| When (IST, Mon–Fri) | Command | What |
|---|---|---|
| 17:15 | `daily` | lists, prices, full 10-year backtest, scan, pages |
| 10:20–15:20 hourly | `live` | Dhan last prices in the buy list / forming / open tables (skipped without Dhan) |

To run it now: Actions → **marketlab-agent** → Run workflow → `daily`. The first run takes about 10–15 minutes. Later runs take a few minutes.

## Run it on your PC
```bash
cd dashboard
pip install -r scanner_agent/requirements.txt
python -m marketlab_agent daily          # Yahoo, or Dhan if the DHAN_* environment variables are set
# then open dashboard/marketlab_agent/state/reports/nifty500/index.html
python -m pytest -q marketlab_agent/test_marketlab.py      # offline tests
```

## Settings
Put overrides in `marketlab_agent/config.json`, for example `{"risk_per_trade_inr": 2000, "history_source": "yahoo"}`. The keys are in `config.py`: costs, out-of-sample cut, slots, capital, backtest start.

## Limits
- **Survivorship bias**: the tests use today's lists. Stocks that left the index or were delisted are missing, which flatters every number, including the equal-weight benchmark.
- **Delivery only**: these are long-only swing trades held 2–40 days. Nothing here trades F&O contracts. The F&O page uses the same equity rules on F&O stocks.
- **Educational, not investment advice.** Backtests don't predict future returns.
