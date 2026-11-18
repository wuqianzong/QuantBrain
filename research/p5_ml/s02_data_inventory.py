"""s02 data inventory and quality audit for the P5 rebuild. Describes sources; reads no outcomes.

For every candidate source: rows, time range, cadence, coverage of the development window,
duplicates, gaps, OHLC validity, and (bid/ask pairs) crossed quotes and spread by year.

Run:  python -m research.p5_ml.s02_data_inventory
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART, ROOT, sha
from research.p5_ml.split import TEST_START

OUT = ART / "p5_ml/s02_data"
DEV_START = pd.Timestamp("2015-01-01", tz="UTC")
TEST = pd.Timestamp(TEST_START)
PAIRS = ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF"]
P5_FOLDER = {"EUR_USD": "oanda_profile5", **{p: f"oanda_profile5_{p.replace('_', '').lower()}" for p in PAIRS[1:]}}
PIP = {p: (0.01 if p.endswith("JPY") else 0.0001) for p in PAIRS}
BAR = {"M5": "5min", "M15": "15min", "H1": "1h", "H4": "4h", "D1": "1D"}


def read_candles(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["time"] = pd.to_datetime(df["time"].str[:19], utc=True)
    return df


def candle_audit(path: Path, gran: str) -> dict:
    df = read_candles(path)
    comp = df["complete"].astype(str).str.lower() == "true"
    t = df["time"]
    gaps = t.sort_values().diff().dropna()
    step = pd.Timedelta(BAR[gran])
    bad_ohlc = ((df["high"] < df[["open", "close"]].max(1) - 1e-12) | (df["low"] > df[["open", "close"]].min(1) + 1e-12)).sum()
    dev = (t >= DEV_START) & (t < TEST)
    return {
        "path": str(path.relative_to(ROOT)), "sha256": sha(path), "granularity": gran, "rows": int(len(df)),
        "first": str(t.min()), "last": str(t.max()), "incomplete_rows": int((~comp).sum()),
        "duplicate_times": int(t.duplicated().sum()), "ohlc_violations": int(bad_ohlc),
        "zero_range_share": round(float((df["high"] == df["low"]).mean()), 4),
        "gaps_over_3d": int((gaps > pd.Timedelta("3D")).sum()), "max_gap": str(gaps.max()),
        "missing_share_weekdays": round(float(1 - (gaps[gaps < pd.Timedelta("2D")] / step).count()
                                               / max(1, (gaps[gaps < pd.Timedelta("2D")] / step).sum())), 4),
        "dev_rows": int(dev.sum()), "has_volume": "volume" in df,
    }


def spread_audit(bid_path: Path, ask_path: Path, pip: float) -> dict:
    b, a = read_candles(bid_path).set_index("time"), read_candles(ask_path).set_index("time")
    j = b[["close"]].join(a[["close"]], lsuffix="_b", rsuffix="_a", how="inner")
    s = (j["close_a"] - j["close_b"]) / pip
    by_year = s.groupby(s.index.year)
    by_hour = s[(s.index >= DEV_START) & (s.index < TEST)].groupby(s.index[(s.index >= DEV_START) & (s.index < TEST)].hour)
    return {"matched_rows": int(len(j)), "bid_only": int(len(b) - len(j)), "ask_only": int(len(a) - len(j)),
            "crossed_quotes": int((s < 0).sum()), "zero_spread": int((s == 0).sum()),
            "median_spread_pips_by_year": {int(y): round(float(v.median()), 2) for y, v in by_year},
            "p95_spread_pips_by_year": {int(y): round(float(v.quantile(0.95)), 2) for y, v in by_year},
            "median_spread_pips_by_utc_hour_dev": {int(h): round(float(v.median()), 2) for h, v in by_hour}}


def timed_table(path: Path, time_col: str, parse=None) -> dict:
    df = pd.read_csv(path)
    if time_col not in df:
        return {"path": str(path.relative_to(ROOT)), "rows": int(len(df)), "columns": list(df.columns),
                "time_column": None}
    t = pd.to_datetime(df[time_col].astype(str).str.strip(), utc=True, format=parse) if parse else pd.to_datetime(df[time_col], utc=True)
    gaps = t.sort_values().diff().dropna()
    return {"path": str(path.relative_to(ROOT)), "sha256": sha(path), "rows": int(len(df)), "columns": list(df.columns),
            "first": str(t.min()), "last": str(t.max()), "median_step": str(gaps.median()), "max_gap": str(gaps.max()),
            "duplicate_times": int(t.duplicated().sum()), "dev_rows": int(((t >= DEV_START) & (t < TEST)).sum())}


def main() -> None:
    inv: dict = {"study": "s02_data_inventory", "dev_window": [str(DEV_START), str(TEST)], "sources": {}}
    S = inv["sources"]

    # 1. core prices, 7 pairs (M15 bid/ask 2015-2026), EUR/USD native H1/H4
    S["core_m15"] = {}
    for p in PAIRS:
        raw = ART / P5_FOLDER[p] / "raw"
        S["core_m15"][p] = {"bid": candle_audit(raw / "m15_bid.csv.gz", "M15"), "ask": candle_audit(raw / "m15_ask.csv.gz", "M15"),
                            "spread": spread_audit(raw / "m15_bid.csv.gz", raw / "m15_ask.csv.gz", PIP[p])}
        print(f"core {p} done", flush=True)
    eur = ART / "oanda_profile5/raw"
    S["eurusd_native"] = {f: candle_audit(eur / f"{f}.csv.gz", f[:2].upper()) for f in ("h1_bid", "h1_ask", "h4_bid")}

    # 2. pre-2015 history, same pairs (M15 bid/ask 2005-2014)
    S["pre2015_m15"] = {}
    for p in PAIRS:
        d = ART / f"oanda_history/{p.lower()}_m15_2005_2014"
        if d.exists():
            S["pre2015_m15"][p] = {"bid": candle_audit(d / "m15_bid.csv.gz", "M15"), "ask": candle_audit(d / "m15_ask.csv.gz", "M15"),
                                   "spread": spread_audit(d / "m15_bid.csv.gz", d / "m15_ask.csv.gz", PIP[p])}
    print("pre-2015 done", flush=True)

    # 3. cross pairs (H1 bid) and M5 JPY crosses
    S["cross_h1_bid"] = {f.name.split("_h1")[0].upper(): candle_audit(f, "H1") for f in sorted((eur / "cross").glob("*_h1_bid.csv.gz"))}
    S["cross_m5"] = {d.name: candle_audit(d / "m5_bid.csv.gz", "M5") for d in sorted((ART / "oanda_history").glob("*_m5_2015_2026"))}

    # 4. equity indices H1 (risk context)
    S["index_h1"] = {d.name: candle_audit(d / "h1_bid.csv.gz", "H1") for d in sorted((ART / "oanda_history").glob("*_h1_2004_2026"))}
    print("cross/index done", flush=True)

    # 5. D1 universe: compact summary only
    uni = {}
    for f in sorted((ART / "oanda_universe_d1/raw").glob("*_d1_bid.csv.gz")):
        df = read_candles(f)
        uni[f.name.replace("_d1_bid.csv.gz", "")] = {"rows": int(len(df)), "first": str(df["time"].min())[:10], "last": str(df["time"].max())[:10]}
    S["universe_d1_bid"] = {"instruments": len(uni), "covering_dev_window": sum(v["first"] <= "2015-01-01" for v in uni.values()),
                            "detail": uni}

    # 6. OANDA order/position books (EUR/USD only)
    books = ART / "oanda_books"
    S["books"] = {f.name: timed_table(f, "time") for f in sorted(books.glob("EUR_USD_*summary.csv.gz"))}
    S["books"]["flow_features_hourly.csv.gz"] = timed_table(books / "flow_features_hourly.csv.gz", "time")
    S["books"]["hypothesis_features_hourly.csv.gz"] = timed_table(books / "hypothesis_features_hourly.csv.gz", "time")

    # 7. CFTC COT (TFF, weekly)
    cot = pd.read_csv(ART / "cot/g7_fx_tff.csv")
    asof = pd.to_datetime(cot["As_of_Date_In_Form_YYMMDD"].astype(str).str.zfill(6), format="%y%m%d", utc=True)
    S["cot_tff"] = {"path": "artifacts/cot/g7_fx_tff.csv", "sha256": sha(ART / "cot/g7_fx_tff.csv"), "rows": int(len(cot)),
                    "markets": {m.strip(): {"rows": int((cot["Market_and_Exchange_Names"] == m).sum()),
                                            "first": str(asof[cot["Market_and_Exchange_Names"] == m].min())[:10],
                                            "last": str(asof[cot["Market_and_Exchange_Names"] == m].max())[:10]}
                                for m in cot["Market_and_Exchange_Names"].unique()}}

    # 8. event calendar available locally
    fomc = pd.read_csv(ART / "fx_lab/flow_effects_20261001/fomc_day.csv.gz")
    S["calendar"] = {"fomc_day": {"rows": int(len(fomc)), "fomc_days": int(fomc["fomc"].astype(str).str.lower().eq("true").sum() / max(1, fomc["pair"].nunique())),
                                  "first": str(fomc["event"].min()), "last": str(fomc["event"].max()), "columns": list(fomc.columns)},
                     "other_macro_releases": "none found in repository"}

    # 9. legacy MT5 training dumps
    S["mt5_dumps"] = {f.name: {"bytes": f.stat().st_size} for f in sorted((ROOT / "research/data/raw").glob("*.jsonl"))}
    S["mt5_dumps"]["research/P5/AI_Training_Data_P5.jsonl"] = {"bytes": (ROOT / "research/P5/AI_Training_Data_P5.jsonl").stat().st_size}

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "inventory.json").write_text(json.dumps(inv, indent=2, default=str))

    print("\nCORE M15 (2015-2026)")
    for p, v in S["core_m15"].items():
        b, sp = v["bid"], v["spread"]
        print(f"  {p}: rows {b['rows']} {b['first'][:10]}..{b['last'][:10]} dev {b['dev_rows']} incomplete {b['incomplete_rows']} dup {b['duplicate_times']} "
              f"ohlc_bad {b['ohlc_violations']} gaps>3d {b['gaps_over_3d']} max_gap {b['max_gap']} vol {b['has_volume']} | "
              f"crossed {sp['crossed_quotes']} bid_only {sp['bid_only']} ask_only {sp['ask_only']}")
        print(f"      median spread pips by year {sp['median_spread_pips_by_year']}")
        print(f"      median spread pips by UTC hour (dev) {sp['median_spread_pips_by_utc_hour_dev']}")
    print("\nPRE-2015 M15")
    for p, v in S["pre2015_m15"].items():
        b = v["bid"]
        print(f"  {p}: rows {b['rows']} {b['first'][:10]}..{b['last'][:10]} gaps>3d {b['gaps_over_3d']} max_gap {b['max_gap']} crossed {v['spread']['crossed_quotes']} "
              f"median spread {v['spread']['median_spread_pips_by_year']}")
    for grp in ("cross_h1_bid", "cross_m5", "index_h1"):
        print(f"\n{grp.upper()}")
        for k, b in S[grp].items():
            print(f"  {k}: rows {b['rows']} {b['first'][:10]}..{b['last'][:10]} gaps>3d {b['gaps_over_3d']} zero_range {b['zero_range_share']}")
    print(f"\nD1 UNIVERSE: {S['universe_d1_bid']['instruments']} instruments, {S['universe_d1_bid']['covering_dev_window']} start by 2015-01-01")
    print("\nBOOKS")
    for k, b in S["books"].items():
        print(f"  {k}: rows {b['rows']} {b.get('first', '')[:16]}..{b.get('last', '')[:16]} step {b.get('median_step')} max_gap {b.get('max_gap')} time_col {b.get('time_column', 'time')}")
    print("\nCOT markets:", {m: (v['rows'], v['first'], v['last']) for m, v in S["cot_tff"]["markets"].items()})
    print("\nCALENDAR:", S["calendar"])
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()
