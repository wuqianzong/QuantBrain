"""Read-only OANDA downloads for P1/P2 out-of-sample tests."""
from __future__ import annotations

import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from quantbrain.brokers.oanda import OandaBroker  # noqa: E402
from research.oanda_profile5.pipeline import credentials, rfc3339, utc, write_candles  # noqa: E402

OUT = ROOT / "artifacts" / "oanda_rule_based_oos"
JOBS = {
    "eurusd_2015_2019": ("EUR_USD", "2015-01-01T00:00:00Z", "2019-01-01T00:00:00Z", False),
    "gbpusd": ("GBP_USD", "2019-01-01T00:00:00Z", "2025-11-01T00:00:00Z", True),
    "audusd": ("AUD_USD", "2019-01-01T00:00:00Z", "2025-11-01T00:00:00Z", True),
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
        time.sleep(0.05)
    common = sorted(set(bids) & set(asks), key=utc)
    return [bids[k] for k in common], [asks[k] for k in common]


def main():
    broker = OandaBroker(credentials())
    for name in (sys.argv[1:] or list(JOBS)):
        inst, start, end, need_h4 = JOBS[name]
        raw = OUT / name / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        if not (raw / "m5_bid.csv.gz").exists():
            b, a = fetch_ba(broker, inst, "M5", start, end, 14)
            write_candles(raw / "m5_bid.csv.gz", b)
            write_candles(raw / "m5_ask.csv.gz", a)
            print(f"{name}: M5 {len(b)} bars", flush=True)
        if need_h4 and not (raw / "h4_bid.csv.gz").exists():
            b, a = fetch_ba(broker, inst, "H4", "2018-01-01T00:00:00Z", end, 600)
            write_candles(raw / "h4_bid.csv.gz", b)
            print(f"{name}: H4 {len(b)} bars", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
