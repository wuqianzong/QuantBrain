"""Post-result timing diagnostic; never overwrites round-three primary outputs."""
import argparse
import json

import numpy as np
import pandas as pd

from .backtest import ROOT, HERE, dump, digest
from .round3 import hours


def first_departure(prices, times, start_price, atr, upper, lower, us, ls, start_hour, minimum):
    for step, (close, tm) in enumerate(zip(prices, times)):
        up, lo = upper + us * (tm - start_hour), lower + ls * (tm - start_hour)
        if lo >= up:
            return "collapse", False, step
        if close > up:
            return "upper", bool((close - start_price) / atr >= minimum), step
        if close < lo:
            return "lower", bool((start_price - close) / atr >= minimum), step
    return "none", False, -1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    args = parser.parse_args()
    run = ROOT / args.run
    cfg = json.loads((run / "config.json").read_text())
    events = pd.read_csv(run / "events.csv.gz", parse_dates=["decision_time", "label_end"], float_precision="round_trip")
    h1 = pd.read_csv(run / "h1.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    times = h1.decision_time.astype("int64").to_numpy() / 3.6e12
    close, high, low = (h1[x].to_numpy() for x in ["close", "high", "low"])
    rows = []
    for e in events[events.kind != "horizontal_only"].itertuples():
        start, end = int(e.h1_bar) + 1, int(np.searchsorted(times, hours(e.label_end), side="right"))
        origin = hours(e.decision_time)
        item = {"event_id": e.event_id, "crowded": e.crowded, "upper_id": e.upper_id, "lower_id": e.lower_id}
        for prefix, us, ls in [("dynamic", e.upper_slope, e.lower_slope), ("frozen", 0., 0.)]:
            lab, driven, step = first_departure(close[start:end], times[start:end], e.price, e.atr, e.upper, e.lower, us, ls, origin, cfg["price_driven_min_atr"])
            item[f"{prefix}_first_label"], item[f"{prefix}_first_price_driven"] = lab, driven
            if prefix == "dynamic":
                previous_hour = origin if step <= 0 else times[start + step - 1]
                width = e.upper - e.lower + (us - ls) * (previous_hour - origin)
                item["predeparture_width_atr"] = width / e.atr
                item["predeparture_crowded"] = bool(width / e.atr <= cfg["squeeze_width_atr"] and width + (us - ls) * 4 <= width * cfg["squeeze_projected_4h_ratio"])
        item["next_pierces"], item["next_returns"], item["available"] = False, False, bool(e.next_h1_available)
        if e.next_h1_available:
            up, lo = e.upper + e.upper_slope, e.lower + e.lower_slope
            item["next_pierces"] = bool(lo < up and (high[start] > up or low[start] < lo))
            item["next_returns"] = bool(lo < close[start] < up)
        rows.append(item)
    d = pd.DataFrame(rows)
    d.to_csv(run / "supplement_events.csv.gz", index=False)

    def summarize(g):
        available = g[g.available]
        pierced = available[available.next_pierces]
        moved = g[g.dynamic_first_price_driven]
        return {"n": len(g), "first_departure_rate": float(g.dynamic_first_label.isin(["upper", "lower"]).mean()),
                "price_driven_first_departure_rate": float(g.dynamic_first_price_driven.mean()),
                "collapse_before_departure_rate": float(g.dynamic_first_label.eq("collapse").mean()),
                "frozen_first_departure_rate": float(g.frozen_first_label.isin(["upper", "lower"]).mean()),
                "next_h1_available": len(available), "next_h1_inside_rate": float(available.next_returns.mean()),
                "next_h1_pierces": len(pierced), "close_inside_given_pierce": float(pierced.next_returns.mean()) if len(pierced) else None,
                "price_driven_departures": len(moved),
                "fraction_price_departures_not_crowded_immediately_before": float((~moved.predeparture_crowded).mean()) if len(moved) else None,
                "median_predeparture_width_atr": float(moved.predeparture_width_atr.median()) if len(moved) else None}
    results = {"all": summarize(d), "crowded": summarize(d[d.crowded]), "not_crowded": summarize(d[~d.crowded]),
               "unique_ponds": summarize(d.drop_duplicates(["upper_id", "lower_id"])),
               "status": "post-result timing diagnostic, not independent confirmation",
               "code_hash": digest(HERE / "supplement_round3.py"), "contract_hash": digest(HERE / "ROUND3_SUPPLEMENT.md")}
    dump(run / "supplement_results.json", results)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
