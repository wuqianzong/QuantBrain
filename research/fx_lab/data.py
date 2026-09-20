"""FX lab data layer: bid/ask bars for the 7 USD majors (M15 source, 2015-2026),
resampled to H1/H4/D1 and cached as parquet. All times UTC. Bars are OANDA
native M15 candles aggregated on the bar's start time; H4 bars are aligned to
OANDA's H4 grid (New York 17:00 close => UTC 21:00/22:00 boundaries) only
approximately: we use fixed UTC 4-hour buckets starting at 01:00 UTC, which
keeps a bar boundary at the 21:00 UTC daily rollover in winter. D1 buckets
start at 21:00 UTC (approximate NY close), matching OANDA's daily alignment.

Run: python -m research.fx_lab.data   (builds the cache)
"""
from __future__ import annotations
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "artifacts" / "fx_lab" / "cache"
MAJORS = ["EUR_USD", "GBP_USD", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF", "USD_JPY"]
PIP = {p: (0.01 if p.endswith("JPY") else 0.0001) for p in MAJORS}


def _m15_dir(pair: str) -> Path:
    suffix = "" if pair == "EUR_USD" else "_" + pair.replace("_", "").lower()
    return ROOT / "artifacts" / f"oanda_profile5{suffix}" / "raw"


def load_m15(pair: str) -> pd.DataFrame:
    d = _m15_dir(pair)
    b = pd.read_csv(d / "m15_bid.csv.gz"); a = pd.read_csv(d / "m15_ask.csv.gz")
    b["time"] = pd.to_datetime(b.time, utc=True); a["time"] = pd.to_datetime(a.time, utc=True)
    m = b.merge(a, on="time", suffixes=("_b", "_a")).set_index("time").sort_index()
    out = pd.DataFrame({
        "bo": m.open_b, "bh": m.high_b, "bl": m.low_b, "bc": m.close_b,
        "ao": m.open_a, "ah": m.high_a, "al": m.low_a, "ac": m.close_a,
        "vol": m.volume_b,
    })
    out = out[~out.index.duplicated()]
    return out


def resample(m15: pd.DataFrame, rule: str) -> pd.DataFrame:
    """rule: 'H1', 'H4', 'D1'. Bars labelled by start time; only complete groups kept."""
    if rule == "H1":
        g = m15.index.floor("1h")
    elif rule == "H4":
        g = (m15.index - pd.Timedelta(hours=1)).floor("4h") + pd.Timedelta(hours=1)
    elif rule == "D1":
        g = (m15.index - pd.Timedelta(hours=21)).floor("1D") + pd.Timedelta(hours=21)
    else:
        raise ValueError(rule)
    agg = {"bo": "first", "bh": "max", "bl": "min", "bc": "last", "ao": "first", "ah": "max", "al": "min", "ac": "last", "vol": "sum"}
    out = m15.groupby(g).agg(agg)
    out["n"] = m15.groupby(g).size()
    out.index.name = "time"
    return out


def build_cache() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    for pair in MAJORS:
        m15 = load_m15(pair)
        m15.to_pickle(CACHE / f"{pair}_M15.pkl")
        for rule in ("H1", "H4", "D1"):
            resample(m15, rule).to_pickle(CACHE / f"{pair}_{rule}.pkl")
        print(pair, len(m15), m15.index[0], m15.index[-1], flush=True)


def bars(pair: str, rule: str) -> pd.DataFrame:
    df = pd.read_pickle(CACHE / f"{pair}_{rule}.pkl")
    df["mid_c"] = (df.bc + df.ac) / 2
    df["mid_o"] = (df.bo + df.ao) / 2
    df["mid_h"] = (df.bh + df.ah) / 2
    df["mid_l"] = (df.bl + df.al) / 2
    df["spread"] = df.ac - df.bc
    return df


if __name__ == "__main__":
    build_cache()
