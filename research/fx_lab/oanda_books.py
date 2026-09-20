"""OANDA position book / order book downloader (read-only, resumable, threaded).

Snapshots exist every 20 minutes from about 2017-06 for currency pairs and metals.
Live: the latest snapshot is typically 0-20 minutes old, served by the same
endpoint without a `time` parameter, so anything derived here is usable live.

Modes:
  history INSTRUMENT --cadence-min 60 --start 2017-06-01 --end 2026-09-05 --book both
  events  INSTRUMENT COHORT_CSV   (fetch snapshots at floor20(entry_time) and floor20(exit_time))

Output (artifacts/oanda_books/):
  {inst}_{book}_{tag}_summary.csv.gz   one row per snapshot: time, price, bucket_width, totals and
                                        near-price aggregates (see SUMMARY_COLS)
  {inst}_{book}_{tag}_buckets.csv.gz   buckets within +/- NEAR_PIPS of price: time, bucket_price, long_pct, short_pct
"""
from __future__ import annotations
import argparse, gzip, os, sys, time, csv, io
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "oanda_books"
NEAR_PIPS = 300
SUMMARY_COLS = ["time", "price", "bucket_width", "n_buckets", "long_total", "short_total", "long_share",
                "long_above", "long_below", "short_above", "short_below",
                "long_near_above", "long_near_below", "short_near_above", "short_near_below"]


def _session():
    tok = os.environ["OANDA_API_TOKEN"]; env = os.environ.get("OANDA_ENVIRONMENT", "practice")
    host = "https://api-fxpractice.oanda.com" if env == "practice" else "https://api-fxtrade.oanda.com"
    s = requests.Session(); s.headers.update({"Authorization": f"Bearer {tok}", "Accept-Datetime-Format": "RFC3339"})
    return s, host


def fetch(session, host, inst, book, t: str | None):
    params = {} if t is None else {"time": t}
    for attempt in range(5):
        try:
            r = session.get(f"{host}/v3/instruments/{inst}/{book}", params=params, timeout=30)
            if r.status_code == 200:
                snap = r.json()[book]
                if not snap.get("price") or not snap.get("buckets"):
                    return None
                return snap
            if r.status_code == 404:
                return None
            if r.status_code == 429:
                time.sleep(2 + attempt * 2); continue
            time.sleep(1 + attempt)
        except requests.RequestException:
            time.sleep(1 + attempt)
    return "error"


def summarize(snap: dict, pip: float):
    price = float(snap["price"]); bw = float(snap["bucketWidth"]); near = NEAR_PIPS * pip
    lt = st = la = lb = sa = sb = lna = lnb = sna = snb = 0.0
    rows = []
    for b in snap["buckets"]:
        p = float(b["price"]); l = float(b["longCountPercent"]); s = float(b["shortCountPercent"])
        lt += l; st += s
        if p >= price:
            la += l; sa += s
            if p - price <= near: lna += l; sna += s
        else:
            lb += l; sb += s
            if price - p <= near: lnb += l; snb += s
        if abs(p - price) <= near:
            rows.append((snap["time"], p, l, s))
    summ = [snap["time"], price, bw, len(snap["buckets"]), lt, st, lt / (lt + st) if lt + st else float("nan"),
            la, lb, sa, sb, lna, lnb, sna, snb]
    return summ, rows


def run(inst: str, book: str, times: list[str], tag: str, workers: int = 8):
    pip = 0.01 if inst.endswith("JPY") else (0.01 if inst.startswith("XAU") else 0.0001)
    if inst.startswith("XAU"): pip = 0.1
    OUT.mkdir(parents=True, exist_ok=True)
    sfile = OUT / f"{inst}_{book}_{tag}_summary.csv.gz"; bfile = OUT / f"{inst}_{book}_{tag}_buckets.csv.gz"
    done = set()
    if sfile.exists():
        done = set(pd.read_csv(sfile, usecols=["time"]).time.astype(str))
    todo = [t for t in times if t not in done]
    print(f"{inst} {book} {tag}: {len(times)} requested, {len(done)} already done, {len(todo)} to fetch", flush=True)
    session, host = _session()
    s_buf = io.StringIO(); b_buf = io.StringIO()
    sw = csv.writer(s_buf); bw_ = csv.writer(b_buf)
    if not sfile.exists(): sw.writerow(SUMMARY_COLS)
    if not bfile.exists(): bw_.writerow(["time", "bucket_price", "long_pct", "short_pct"])
    n_ok = n_missing = n_err = 0; t0 = time.time()
    def flush():
        with gzip.open(sfile, "at") as f: f.write(s_buf.getvalue())
        with gzip.open(bfile, "at") as f: f.write(b_buf.getvalue())
        s_buf.seek(0); s_buf.truncate(); b_buf.seek(0); b_buf.truncate()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch, session, host, inst, book, t): t for t in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            res = fut.result()
            if res is None: n_missing += 1
            elif res == "error": n_err += 1
            else:
                summ, rows = summarize(res, pip); sw.writerow(summ); bw_.writerows(rows); n_ok += 1
            if i % 500 == 0:
                flush(); print(f"  {i}/{len(todo)} ok={n_ok} missing={n_missing} err={n_err} {i/(time.time()-t0):.1f} req/s", flush=True)
    flush()
    print(f"done {inst} {book} {tag}: ok={n_ok} missing={n_missing} err={n_err} in {(time.time()-t0)/60:.1f} min", flush=True)


def floor20(ts: pd.Timestamp) -> str:
    ts = ts.tz_convert("UTC"); m = (ts.minute // 20) * 20
    return ts.replace(minute=m, second=0, microsecond=0, nanosecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("history"); h.add_argument("inst"); h.add_argument("--cadence-min", type=int, default=60)
    h.add_argument("--start", default="2017-06-01"); h.add_argument("--end", default="2026-09-05"); h.add_argument("--book", default="both"); h.add_argument("--workers", type=int, default=8)
    e = sub.add_parser("events"); e.add_argument("inst"); e.add_argument("cohort"); e.add_argument("--book", default="both")
    a = ap.parse_args()
    books = ["positionBook", "orderBook"] if a.book == "both" else [a.book]
    if a.cmd == "history":
        idx = pd.date_range(a.start, a.end, freq=f"{a.cadence_min}min", tz="UTC")
        idx = idx[idx.dayofweek < 5]
        times = [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in idx]
        for book in books: run(a.inst, book, times, f"h{a.cadence_min}", a.workers)
    else:
        c = pd.read_csv(a.cohort); ts = set()
        for col in ("entry_time", "exit_time"):
            for t in pd.to_datetime(c[col], utc=True):
                ts.add(floor20(t)); ts.add(floor20(t - pd.Timedelta(minutes=20))); ts.add(floor20(t - pd.Timedelta(minutes=40)))
        times = sorted(ts)
        for book in books: run(a.inst, book, times, "events", 6)


if __name__ == "__main__":
    main()
