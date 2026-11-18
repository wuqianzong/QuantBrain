"""Read-only OANDA bid/ask downloads for untouched holdout research data.

* 2005-2014 M15 for the 7 USD majors: the untouched period for the
  level-anchored W/M study.
* 2005-2014 M5 USD/JPY: primary data for research hint H-001.
* 2015-2026 M5 EUR/JPY and GBP/JPY: secondary data for H-001.

Downloads are checkpointed per window and resume after interruption. Uses the
practice credentials from the environment with order submission disabled.

Run: set -a; source .env; set +a
     python -m research.fx_lab.download_history [job ...]
"""
from __future__ import annotations

import sys
from pathlib import Path

from quantbrain.brokers.oanda import OandaBroker
from research.oanda_profile5.pipeline import credentials
from research.oanda_rule_based.download_oos import fetch_ba_resumable

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "oanda_history"
MAJORS = ("EUR_USD", "GBP_USD", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF", "USD_JPY")
HOLDOUT = ("2005-01-01T00:00:00Z", "2015-01-01T00:00:00Z")
RECENT = ("2015-01-01T00:00:00Z", "2026-09-05T00:00:00Z")
JOBS: dict[str, tuple[str, str, str, str, int]] = {
    **{f"{pair.lower()}_m15_2005_2014": (pair, "M15", *HOLDOUT, 40) for pair in MAJORS},
    "usd_jpy_m5_2005_2014": ("USD_JPY", "M5", *HOLDOUT, 14),
    "eur_jpy_m5_2015_2026": ("EUR_JPY", "M5", *RECENT, 14),
    "gbp_jpy_m5_2015_2026": ("GBP_JPY", "M5", *RECENT, 14),
    # D-018 (P5 ML rebuild): liquid G10 crosses, M15 bid/ask, full history.
    **{f"{pair.lower()}_m15_2005_2026": (pair, "M15", HOLDOUT[0], RECENT[1], 40)
       for pair in ("EUR_JPY", "GBP_JPY", "EUR_GBP", "AUD_JPY", "EUR_CHF", "EUR_AUD", "EUR_CAD", "AUD_NZD")},
    # Equity index CFDs (H1) for the month-end hedge-rebalancing test.
    **{f"{index.lower()}_h1_2004_2026": (index, "H1", "2004-12-01T00:00:00Z", RECENT[1], 180)
       for index in ("SPX500_USD", "EU50_EUR", "UK100_GBP", "JP225_USD", "AU200_AUD", "CH20_CHF")},
}


def main() -> None:
    config = credentials()
    if config.environment != "practice" or config.allow_order_submission:
        raise RuntimeError("history downloads must use read-only practice credentials")
    broker = OandaBroker(config)
    for name in sys.argv[1:] or list(JOBS):
        instrument, granularity, start, end, window_days = JOBS[name]
        raw = OUT / name
        raw.mkdir(parents=True, exist_ok=True)
        if (raw / f"{granularity.lower()}_bid.csv.gz").exists():
            print(f"{name}: already assembled", flush=True)
            continue
        count = fetch_ba_resumable(broker, instrument, granularity, start, end, window_days, raw)
        print(f"{name}: {count} aligned {granularity} bars", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
