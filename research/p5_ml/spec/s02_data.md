# s02 Data: inventory and leakage audit (2026-11-16)

Evidence: `artifacts/p5_ml/s02_data/inventory.json`, produced by
`python -m research.p5_ml.s02_data_inventory`. Only data descriptions were
read; no outcomes. The development window is 2015-01-01 to
2024-05-02T13:00Z (D-003).

## Sources

| # | Source | Coverage | Quality | Use for P5 |
|---|---|---|---|---|
| 1 | Core M15 bid+ask, 7 pairs (`oanda_profile5*/raw`) | 2015-01-01 to 2026-09-04, about 232k development rows per pair | No duplicates, incomplete rows, OHLC errors or crossed quotes. Bid and ask match bar for bar. Only weekend and holiday gaps (≤ 3d 3h). Has tick volume | Trigger, labels and own-pair features |
| 2 | Pre-2015 M15 bid+ask, same 7 pairs (`oanda_history/*_m15_2005_2014`) | 2005-01-02 to 2014-12-31, about 254k rows per pair | Clean, no gaps > 3 days. Spreads in 2005–2009 look fixed or rounded (for example GBP 4.0, NZD 5.0 pips), so costs are less realistic | Could roughly double the development history. Needs a decision: it is not in D-003 |
| 3 | Cross H1 bid: EUR_GBP, EUR_JPY, EUR_CHF, GBP_USD, USD_JPY, USD_CHF | 2015 to 2026 | Clean | Cross-currency or USD-strength features |
| 4 | Cross M5 bid: EUR_JPY, GBP_JPY | 2015 to 2026 | Clean | Yen-cross context |
| 5 | Index H1: SPX500, UK100, EU50, JP225, AU200, CH20 | 2004-12 to 2026-09 | Gaps 37–117 times over 3 days (exchange holidays and closures). EU50 has 2.6% zero-range bars | Risk-on/off context |
| 6 | D1 universe: 127 instruments, including FX, metals, energy, bonds (e.g. USB02Y) and indices | 121 of them start by 2015 | Not audited bar by bar | Daily macro context, using the previous completed D1 bar only |
| 7 | OANDA order and position books, **EUR/USD only**, hourly | 2017-06 to 2026-09, about 57k rows | Gaps up to 34 days | Retail positioning. EUR/USD only, from 2017 |
| 8 | CFTC COT (TFF), weekly | 2015 to 2026 for EUR, JPY, CHF, AUD and CAD. GBP has a contract-name change in 2022 (rows join). NZD only from 2022 | – | Slow positioning context |
| 9 | Event calendar | Only FOMC days (170 meetings, 2005–2026) | – | FOMC flag only. **No other macro releases (NFP, CPI etc.) are in the repo** |
| 10 | Legacy MT5 training dumps (`research/data/raw`, `research/P5/AI_Training_Data_P5.jsonl`) | 2015 to 2025 | MetaTrader feed, not OANDA | Parity checks only. Not a feature source |
| ✗ | `oanda_books/hypothesis_features_hourly.csv.gz` | – | No time column, and contains forward returns (`fwd_1h` … `fwd_120h`) | **Rejected: leakage** |

## Spread facts (core, development window)

- The median spread is 1.3–2.2 pips and fairly stable by year.
- At **21:00 UTC** the median spread is 2–4× normal: 2.7 pips for EUR/USD
  and 5.8 for GBP/USD and USD/CHF. 22:00 UTC is also elevated. This is the
  daily rollover. Any cost-aware feature or filter must use the actual
  spread at entry, not an average.

## When each value can be known (leakage rules for s04)

| Source | Timestamp means | Usable at an F0 decision at bar close t |
|---|---|---|
| OANDA candles (all granularities) | Bar **start** | Bars whose start + length ≤ t |
| H4 and D1 candles | Bar start; D1 aligned to 17:00 New York | Only bars that have completed by t; never the bar still forming |
| Index candles | Bar start, on the exchange calendar | Same rule. A stale last bar during a closure must be flagged, not carried as fresh |
| Order and position books | Snapshot time | **Unverified publication lag.** Lag by at least one hour until the lag is checked against the API |
| COT | As-of Tuesday; published Friday 15:30 New York | Only from the Friday release, never the as-of date |
| FOMC flag | Scheduled date, known in advance | Yes. The scheduled date is public beforehand |

## Open decisions for the user before s03

1. Add the pre-2015 history (2005–2014) to the development set? It gives
   more events and different regimes, but its early spreads are less
   realistic.
2. Should the books, as EUR/USD-only features, be in scope? They cannot be
   used for the other six pairs.
3. Macro calendar data beyond FOMC would need an outside source.

## Live parity of prices (checked in code, 2026-11-16)

- Live P5 (`quantbrain/services/oanda_trader.py`) reads **bid** H1 and H4
  candles (`candle_price="B"`). It also takes a **live bid/ask quote**
  from `/pricing` on each poll cycle: every 60 s by default, and 300 s in
  the console preset. The order fills at that quote.
- The backtests so far filled at the next H1 open from the ask candle.
  That is optimistic about timing: live fills 1–5 minutes after the
  close, at the spread then.
- **Rule for s04 onwards:**
  - Labels fill at the quote one poll interval after the decision close.
    This needs OANDA M1 or S5 bid/ask history, which is downloadable with
    `get_bid_ask_candles_between`.
  - Spread features may use only what live can see at decision time: the
    live quote, or BA candles if live is switched to request them. (The
    broker client already has `get_bid_ask_candles`.)
  - Per the standing rule, the backtest is brought closer to live, never
    the other way around.

## External sources found (not downloaded yet; each needs the user's go-ahead)

| Source | What it gives | History | Live availability | Cost and terms | Fit |
|---|---|---|---|---|---|
| OANDA order and position books, the other 6 pairs (`research/fx_lab/oanda_books.py`) | Retail positioning, and where stops and limits cluster | 20-minute snapshots from 2017-06 for currency pairs and metals (per the script and the EUR/USD pull) | Same endpoint, 0–20 minutes old | Free with an OANDA token | High: same broker, and live-identical |
| Forex Factory calendar archive (Hugging Face `Ehsanrs2/Forex_Factory_Calendar`) | Event, currency, impact, actual, forecast and previous | 2007-01 to 2025-04-07 | **Not a live feed.** Live needs another source, which is a parity risk | Community scrape. Forex Factory's terms restrict use, so research only | High for the news hypothesis. Times are in Asia/Tehran, so convert |
| financecalendar.com API `/history` | Consensus, prior and actual per series | Unverified for 2015 | Yes, an API | Free tier, terms to check | Possible live calendar |
| FRED / ALFRED | Rates and yields (2-year, policy rates), VIX (VIXCLS), release dates, data as first published | Decades | Daily; last close only | Free with an API key | Medium: daily, slow context |
| CBOE EVZ (FRED `EVZCLS`) | Euro FX implied volatility | 2007-11 to 2025-03-11, **discontinued** | No | Free | Low: it ends inside the test period |
| Dukascopy ticks (e.g. `dukascopy-python`) | Tick bid/ask with volume from one ECN | Long | Not from our broker | Free download; check terms | Medium: intrabar order flow, but a different venue from OANDA |
| CME FX futures volume and open interest | Real traded activity | Long | Daily | Mostly paid; daily bulletins are current-day only | Low |
| Central bank meeting dates (Fed, ECB, BoJ, BoE, RBA, BoC, SNB, RBNZ) | Scheduled event flags | Public | Known in advance | Free, compiled by hand | High, cheap |

Sources: [OANDA release notes](https://developer.oanda.com/rest-live-v20/release-notes),
[books discontinuation report (2024 blog)](https://dekalogblog.blogspot.com/2024/09/discontinuation-of-oandas-orderbook-and.html?m=1),
[HF Forex Factory calendar](https://huggingface.co/datasets/Ehsanrs2/Forex_Factory_Calendar),
[financecalendar.com API](https://www.financecalendar.com/api/),
[FRED release dates API](https://fred.stlouisfed.org/docs/api/fred/release_dates.html),
[ALFRED](https://alfred.stlouisfed.org/help),
[FRED EVZCLS](https://fred.stlouisfed.org/series/EVZCLS),
[Cboe EVZ cessation](https://cdn.cboe.com/resources/release_notes/2025/20250113_Consultation-Results-Regarding-the-Cessation-of-the-RVOL-and-EVZ-Indices.pdf),
[dukascopy-python](https://pypi.org/project/dukascopy-python/),
[CME FX volume](https://www.cmegroup.com/market-data/volume-open-interest/fx-volume.html).
