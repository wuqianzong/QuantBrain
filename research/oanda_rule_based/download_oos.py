"""Read-only OANDA downloads for P1/P2 out-of-sample tests."""
from __future__ import annotations

import sys
import time
from datetime import timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
from quantbrain.brokers.oanda import OandaBroker  # noqa: E402
from research.oanda_profile5.pipeline import credentials, rfc3339, utc, write_candles  # noqa: E402

OUT = ROOT / "artifacts" / "oanda_rule_based_oos"
JOBS = {
    "eurusd_2015_2019": ("EUR_USD", "2015-01-01T00:00:00Z", "2019-01-01T00:00:00Z", False),
    "gbpusd": ("GBP_USD", "2019-01-01T00:00:00Z", "2025-11-01T00:00:00Z", True),
    "audusd": ("AUD_USD", "2019-01-01T00:00:00Z", "2025-11-01T00:00:00Z", True),
    "usdjpy": ("USD_JPY", "2015-01-01T00:00:00Z", "2026-09-05T00:00:00Z", True),
    "usdcad": ("USD_CAD", "2015-01-01T00:00:00Z", "2026-09-05T00:00:00Z", True),
    "audjpy": ("AUD_JPY", "2015-01-01T00:00:00Z", "2026-09-05T00:00:00Z", True),
    "usdchf": ("USD_CHF", "2015-01-01T00:00:00Z", "2026-09-05T00:00:00Z", True),
}


def fetch_ba(broker, instrument, granularity, start, end, window_days):
    bids, asks = {}, {}
    cursor = utc(start)
    end_time = utc(end)
    while cursor < end_time:
        boundary = min(cursor + timedelta(days=window_days), end_time)
        for attempt in range(4):
            try:
                b, a = broker.get_bid_ask_candles_between(instrument, granularity, rfc3339(cursor), rfc3339(boundary))
                break
            except Exception as exc:  # noqa: BLE001
                print(f"retry {instrument} {granularity} {rfc3339(cursor)}: {exc}", flush=True)
                time.sleep(2 + attempt * 3)
        else:
            raise RuntimeError("download failed")
        for c in b:
            if c.complete and cursor <= utc(c.time) < end_time:
                bids[c.time] = c
        for c in a:
            if c.complete and cursor <= utc(c.time) < end_time:
                asks[c.time] = c
        cursor = boundary
        print(
            f"{instrument} {granularity}: downloaded through {rfc3339(cursor)} "
            f"({len(bids):,} aligned bars in this run)",
            flush=True,
        )
        time.sleep(0.05)
    common = sorted(set(bids) & set(asks), key=utc)
    return [bids[k] for k in common], [asks[k] for k in common]


def fetch_ba_resumable(broker, instrument, granularity, start, end, window_days, raw):
    """Download checkpointed windows and assemble one deduplicated pair of files."""
    chunks = raw / f".{granularity.lower()}_chunks"
    chunks.mkdir(parents=True, exist_ok=True)
    cursor, end_time = utc(start), utc(end)
    while cursor < end_time:
        boundary = min(cursor + timedelta(days=window_days), end_time)
        stem = cursor.strftime("%Y%m%dT%H%M%SZ")
        bid_path, ask_path = chunks / f"{stem}_bid.csv.gz", chunks / f"{stem}_ask.csv.gz"
        if not (bid_path.exists() and ask_path.exists()):
            bids, asks = fetch_ba(
                broker, instrument, granularity, rfc3339(cursor), rfc3339(boundary), window_days
            )
            write_candles(bid_path, bids)
            write_candles(ask_path, asks)
        else:
            print(f"{instrument} {granularity}: reusing {stem}", flush=True)
        cursor = boundary

    for side in ("bid", "ask"):
        paths = sorted(chunks.glob(f"*_{side}.csv.gz"))
        frames = [pd.read_csv(path) for path in paths]
        combined = pd.concat(frames, ignore_index=True)
        combined = combined.drop_duplicates("time").sort_values("time")
        combined.to_csv(raw / f"{granularity.lower()}_{side}.csv.gz", index=False, compression="gzip")
    bid = pd.read_csv(raw / f"{granularity.lower()}_bid.csv.gz", usecols=["time"])
    ask = pd.read_csv(raw / f"{granularity.lower()}_ask.csv.gz", usecols=["time"])
    if len(bid) != len(ask) or not bid.time.equals(ask.time):
        raise RuntimeError(f"assembled {instrument} {granularity} bid/ask bars are not aligned")
    return len(bid)


def main():
    broker = OandaBroker(credentials())
    for name in (sys.argv[1:] or list(JOBS)):
        inst, start, end, need_h4 = JOBS[name]
        raw = OUT / name / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        if not (raw / "m5_bid.csv.gz").exists():
            count = fetch_ba_resumable(broker, inst, "M5", start, end, 14, raw)
            print(f"{name}: M5 {count} bars", flush=True)
        if need_h4 and not (raw / "h4_bid.csv.gz").exists():
            h4_start = rfc3339(utc(start) - timedelta(days=400))
            b, a = fetch_ba(broker, inst, "H4", h4_start, end, 600)
            write_candles(raw / "h4_bid.csv.gz", b)
            print(f"{name}: H4 {len(b)} bars", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
