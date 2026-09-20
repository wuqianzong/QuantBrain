"""Post-primary H4-aligned sensitivity, no threshold search or followthrough claim."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import ROOT, read_candles, dump, digest
from .round4 import ReturnLibrary
from .round6 import ratios


def labels(paths, e, side):
    start, slope = (e.upper, e.upper_slope) if side == 1 else (e.lower, e.lower_slope)
    times = np.arange(17) / 4
    line = side * (start + slope * times)
    ex = side * paths[:, :, 1 if side == 1 else 2]
    certain = (ex - np.maximum(line[:-1], line[1:])).max(axis=1)
    possible = (ex - np.minimum(line[:-1], line[1:])).max(axis=1)
    close = paths[:, -1, 3]
    inside = (close < e.upper + 4 * e.upper_slope) & (close > e.lower + 4 * e.lower_slope)
    result = {"one": np.ones(len(paths)), "pierce": certain > 1e-12, "possible_pierce": possible > 1e-12,
              "touch": certain >= -.02 * e.atr, "failed": (certain > 1e-12) & inside,
              "bounce": (certain >= -.02 * e.atr) & inside & (side * (close - e.price) <= -.05 * e.atr) & (ex.max(axis=1) - side * close >= .10 * e.atr),
              "range_atr": (paths[:, :, 1].max(axis=1) - paths[:, :, 2].min(axis=1)) / e.atr}
    return result


def summarize(d, cfg):
    # Reuse ratio bootstrap; missing followthrough is never reported as observed.
    temp = d.copy()
    for prefix in ["actual", "null"]:
        for pattern in ["failed", "bounce"]:
            for horizon in ["next1", "next3"]:
                for direction in ["in", "out"]:
                    temp[f"{prefix}_{pattern}_{horizon}_{direction}"] = 0.
    r = ratios(temp, cfg)
    r['metrics'] = {k: v for k, v in r['metrics'].items() if 'next' not in k}
    return r


def main():
    out = Path(sys.argv[1]).resolve()
    cfg = json.loads((out / 'config.json').read_text())
    source = ROOT / cfg['input_run']
    h1 = pd.read_csv(source / 'h1.csv.gz', parse_dates=['decision_time'], float_precision='round_trip')
    events = pd.read_csv(source / 'events.csv.gz', parse_dates=['decision_time'], float_precision='round_trip').set_index('event_id')
    d = pd.read_csv(out / 'patterns.csv.gz', parse_dates=['decision_time'], float_precision='round_trip')
    h4 = read_candles(ROOT / 'artifacts/oanda_profile5/raw/h4_bid.csv.gz')
    d = d[(d.boundary_kind == 'trend') & d.decision_time.isin(h4.index + pd.Timedelta(hours=4))]
    m = read_candles(ROOT / 'artifacts/oanda_profile5/raw/m15_bid.csv.gz')
    prices = m[['open','high','low','close']].to_numpy()
    lib = ReturnLibrary(h1, cfg)
    rows = []
    for row in d.itertuples():
        e = events.loc[row.event_id]
        j = int(e.h1_bar)
        actual_start = m.index.get_loc(e.decision_time)
        actual = labels(prices[actual_start:actual_start + 16][None], e, row.side)
        donors = []
        for k in lib.donors(j):
            start = m.index.get_indexer([lib.times[k]])[0]
            if start >= 0 and start + 16 <= len(m) and np.array_equal(m.index[start:start + 16].asi8, lib.times[k].value + np.arange(16) * 900 * 10**9):
                donors.append(e.price * np.exp(np.log(prices[start:start + 16] / lib.close[k]) / lib.sigma[k] * lib.sigma[j]))
        assert len(donors) == row.donors
        null = labels(np.array(donors), e, row.side)
        record = {'event_id': row.event_id, 'boundary_id': row.boundary_id, 'side': row.side, 'block': row.block}
        record.update({f'actual_{k}': float(v[0]) for k, v in actual.items()})
        record.update({f'null_{k}': float(v.mean()) for k, v in null.items()})
        rows.append(record)
    frame = pd.DataFrame(rows)
    frame.to_csv(out / 'h4_patterns.csv.gz', index=False)
    result = {'status': 'post-primary exploratory H4-aligned sensitivity; no later H4 followthrough measured',
              'all': summarize(frame, cfg), 'first_per_line': summarize(frame.drop_duplicates('boundary_id'), cfg), 'code_hash': digest(Path(__file__))}
    dump(out / 'h4_results.json', result)
    (out / 'source_snapshot' / Path(__file__).name).write_bytes(Path(__file__).read_bytes())
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
