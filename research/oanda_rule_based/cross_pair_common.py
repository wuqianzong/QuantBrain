"""Shared pair registry and loaders for the cross-pair confirmation research.

The question: can a correlated pair's own P1/P2 entry signal substitute for
EUR/USD's H4 DI[-2] gate?  This module only holds data plumbing; the studies
import it.

All signal candles are bid (production `candle_price = B`).  Fills use the
executable side of the M5 bid/ask bars, matching the other rule-based studies.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.oanda_profile5.timeframe_sweep import _frame  # noqa: E402

ART = ROOT / "artifacts"


def _p(*parts: str) -> Path:
    return ART.joinpath(*parts)


# M5 bid/ask directories.  EUR/USD is split across a 2015-2018 file and the
# 2019-2026 production file; the loader concatenates and de-duplicates.
PAIRS: dict[str, dict] = {
    "EUR_USD": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "eurusd_2015_2019", "raw"), _p("oanda_rule_based", "raw")],
        m15=_p("oanda_profile5", "raw", "m15_bid.csv.gz"),
        h4=_p("oanda_profile5", "raw", "h4_bid.csv.gz"),
        quote_ccy="USD",
    ),
    "GBP_USD": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "gbpusd", "raw")],
        m15=_p("oanda_profile5_gbpusd", "raw", "m15_bid.csv.gz"),
        h4=_p("oanda_rule_based_oos", "gbpusd", "raw", "h4_bid.csv.gz"),
        quote_ccy="USD",
    ),
    "AUD_USD": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "audusd", "raw")],
        m15=_p("oanda_profile5_audusd", "raw", "m15_bid.csv.gz"),
        h4=_p("oanda_rule_based_oos", "audusd", "raw", "h4_bid.csv.gz"),
        quote_ccy="USD",
    ),
    "USD_CHF": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "usdchf", "raw")],
        m15=_p("oanda_profile5_usdchf", "raw", "m15_bid.csv.gz"),
        h4=_p("oanda_rule_based_oos", "usdchf", "raw", "h4_bid.csv.gz"),
        quote_ccy="CHF",
    ),
    "USD_JPY": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "usdjpy", "raw")],
        m15=_p("oanda_profile5_usdjpy", "raw", "m15_bid.csv.gz"),
        h4=_p("oanda_rule_based_oos", "usdjpy", "raw", "h4_bid.csv.gz"),
        quote_ccy="JPY",
    ),
    "USD_CAD": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "usdcad", "raw")],
        m15=_p("oanda_profile5_usdcad", "raw", "m15_bid.csv.gz"),
        h4=_p("oanda_rule_based_oos", "usdcad", "raw", "h4_bid.csv.gz"),
        quote_ccy="CAD",
    ),
    "AUD_JPY": dict(
        m5_dirs=[_p("oanda_rule_based_oos", "audjpy", "raw")],
        m15=_p("oanda_history", "aud_jpy_m15_2005_2026", "m15_bid.csv.gz"),
        h4=_p("oanda_rule_based_oos", "audjpy", "raw", "h4_bid.csv.gz"),
        quote_ccy="JPY",
    ),
    "EUR_JPY": dict(
        m5_dirs=[_p("oanda_history", "eur_jpy_m5_2015_2026")],
        m15=_p("oanda_history", "eur_jpy_m15_2005_2026", "m15_bid.csv.gz"),
        h4=None,  # aggregated from M15; no direct H4 history was downloaded
        quote_ccy="JPY",
    ),
    "GBP_JPY": dict(
        m5_dirs=[_p("oanda_history", "gbp_jpy_m5_2015_2026")],
        m15=_p("oanda_history", "gbp_jpy_m15_2005_2026", "m15_bid.csv.gz"),
        h4=None,
        quote_ccy="JPY",
    ),
    # Correlation-only entry: no M5 file, so P1/P2 cannot be replayed.
    "EUR_GBP": dict(m5_dirs=[], m15=_p("oanda_history", "eur_gbp_m15_2005_2026", "m15_bid.csv.gz"), h4=None),
    "EUR_CHF": dict(m5_dirs=[], m15=_p("oanda_history", "eur_chf_m15_2005_2026", "m15_bid.csv.gz"), h4=None),
    "EUR_AUD": dict(m5_dirs=[], m15=_p("oanda_history", "eur_aud_m15_2005_2026", "m15_bid.csv.gz"), h4=None),
    "EUR_CAD": dict(m5_dirs=[], m15=_p("oanda_history", "eur_cad_m15_2005_2026", "m15_bid.csv.gz"), h4=None),
}


def load_m5_bid(symbol: str) -> pd.DataFrame:
    """Concatenate and de-duplicate every M5 bid file registered for a pair."""
    frames = [_frame(Path(d) / "m5_bid.csv.gz") for d in PAIRS[symbol]["m5_dirs"]]
    out = pd.concat(frames).sort_index()
    return out[~out.index.duplicated(keep="last")]


def load_m5_ask(symbol: str) -> pd.DataFrame:
    frames = [_frame(Path(d) / "m5_ask.csv.gz") for d in PAIRS[symbol]["m5_dirs"]]
    out = pd.concat(frames).sort_index()
    return out[~out.index.duplicated(keep="last")]


def load_m15(symbol: str) -> pd.DataFrame:
    return _frame(PAIRS[symbol]["m15"])


def load_h4(symbol: str, m15: pd.DataFrame | None = None) -> pd.DataFrame:
    """Direct H4 history when present; otherwise aggregate complete H4 bars from M15."""
    path = PAIRS[symbol]["h4"]
    if path is not None:
        return _frame(path)
    if m15 is None:
        m15 = load_m15(symbol)
    values = m15.resample("240min", origin="start_day", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    counts = m15.close.resample("240min", origin="start_day", label="left", closed="left").count()
    return values[counts == 16].dropna()


def daily_close(frame: pd.DataFrame) -> pd.Series:
    """Last valid bid close per UTC calendar day."""
    return frame.close.resample("1D").last().dropna()
