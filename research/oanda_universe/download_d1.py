"""Run: python -m research.oanda_universe.download_d1 (needs .env credentials). Download OANDA D1 bid/ask candles for every instrument on the practice account
plus its current financing metadata. Read-only. Output: artifacts/oanda_universe_d1/."""
from __future__ import annotations

import csv
import gzip
import json
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from quantbrain.brokers.oanda import OandaBroker  # noqa: E402
from research.oanda_profile5.pipeline import credentials  # noqa: E402

OUT = ROOT / "artifacts" / "oanda_universe_d1"
(OUT / "raw").mkdir(parents=True, exist_ok=True)
START = datetime(2004, 1, 1, tzinfo=timezone.utc)
END = datetime(2026, 9, 6, tzinfo=timezone.utc)
WINDOW = timedelta(days=4000)  # < 5000 D1 candles


def rfc(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path, candles):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as h:
        w = csv.writer(h)
        w.writerow(["time", "open", "high", "low", "close", "volume", "complete"])
        for c in candles:
            w.writerow([c.time, c.open, c.high, c.low, c.close, c.volume, str(c.complete).lower()])


def main():
    broker = OandaBroker(credentials())
    acct = urllib.parse.quote(broker.config.account_id, safe="-")
    resp = broker._request("GET", f"/accounts/{acct}/instruments")
    items = [i for i in resp.get("instruments", []) if isinstance(i, dict)]
    meta = {}
    for i in items:
        fin = i.get("financing", {}) or {}
        meta[i["name"]] = {
            "type": i.get("type"), "displayName": i.get("displayName"), "pipLocation": i.get("pipLocation"),
            "marginRate": i.get("marginRate"), "longRate": fin.get("longRate"), "shortRate": fin.get("shortRate"),
            "financingDaysOfWeek": fin.get("financingDaysOfWeek"),
            "minimumTradeSize": i.get("minimumTradeSize"), "tradeUnitsPrecision": i.get("tradeUnitsPrecision"),
        }
    (OUT / "instruments.json").write_text(json.dumps(meta, indent=1))
    print(f"{len(meta)} instruments on account", flush=True)
    done = 0
    for name in sorted(meta):
        bid_path, ask_path = OUT / "raw" / f"{name}_d1_bid.csv.gz", OUT / "raw" / f"{name}_d1_ask.csv.gz"
        if bid_path.exists() and ask_path.exists():
            continue
        bids, asks = [], []
        cursor = START
        try:
            while cursor < END:
                boundary = min(cursor + WINDOW, END)
                b, a = broker.get_bid_ask_candles_between(name, "D", rfc(cursor), rfc(boundary))
                bids.extend(b)
                asks.extend(a)
                cursor = boundary
                time.sleep(0.15)
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: FAILED {exc}", flush=True)
            continue
        # de-duplicate on time (includeFirst may repeat boundaries)
        seen, bb, aa = set(), [], []
        for cb, ca in zip(bids, asks):
            if cb.time in seen or not cb.complete:
                continue
            seen.add(cb.time)
            bb.append(cb)
            aa.append(ca)
        write(bid_path, bb)
        write(ask_path, aa)
        done += 1
        print(f"{name}: {len(bb)} candles {bb[0].time[:10] if bb else '-'} .. {bb[-1].time[:10] if bb else '-'}", flush=True)
    print("downloaded", done, flush=True)


if __name__ == "__main__":
    main()
