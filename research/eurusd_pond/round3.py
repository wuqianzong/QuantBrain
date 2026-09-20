"""Causal H4 body-anchored trendlines, horizontal pivots and H1 ponds."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import HERE, ROOT, digest, dump, load_data, wilder_atr


def hours(t):
    return pd.Timestamp(t).value / 3.6e12


def value(line, when):
    return line["anchor_price"] + line["slope"] * (hours(when) - line["anchor_hour"])


def structures(h, cfg):
    """Snapshots are emitted only after each completed H4; no future bars read."""
    active = {1: None, -1: None}
    levels = {1: [], -1: []}
    snapshots, creations = [], []
    for i in range(len(h)):
        candle, t = h.iloc[i], h.decision_time.iloc[i]
        for side in [1, -1]:
            line = active[side]
            if line is not None:
                beyond = side * (candle.close - value(line, t)) > 1e-12
                line["crosses"] = line["crosses"] + 1 if beyond else 0
                if line["crosses"] >= cfg["invalidation_h4_closes"]:
                    active[side] = None
            retained = []
            for level in levels[side]:
                beyond = side * (candle.close - level["anchor_price"]) > 1e-12
                level["crosses"] = level["crosses"] + 1 if beyond else 0
                if level["crosses"] < cfg["invalidation_h4_closes"] and i - level["pivot_bar"] <= cfg["horizontal_max_age_h4"]:
                    retained.append(level)
            levels[side] = retained
        if i >= 2 and h.full.iloc[i - 2:i + 1].all():
            previous, a, b = h.iloc[i - 2], h.iloc[i - 1], candle
            for side in [1, -1]:
                pivot = (a.high > previous.high and b.high < a.high) if side == 1 else (a.low < previous.low and b.low > a.low)
                if not pivot:
                    continue
                pa = float(a.high if side == 1 else a.low)
                pb = float(max(b.open, b.close) if side == 1 else min(b.open, b.close))
                ta, tb = hours(h.decision_time.iloc[i - 1]), hours(t)
                line = {"id": f"T{side}_{i-1}", "kind": "trend", "side": side,
                        "anchor_price": pb, "anchor_hour": tb, "slope": (pb - pa) / (tb - ta),
                        "pivot_bar": i - 1, "born_bar": i, "born_time": str(t),
                        "pivot_price": pa, "pivot_hour": ta, "crosses": 0}
                active[side] = line
                creations.append(line.copy())
                horizontal = {**line, "id": f"H{side}_{i-1}", "kind": "horizontal", "anchor_price": pa, "slope": 0., "crosses": 0}
                levels[side].append(horizontal)
                levels[side] = levels[side][-cfg["horizontal_max_each_side"]:]
        snapshots.append({side: [x.copy() for x in levels[side]] + ([active[side].copy()] if active[side] is not None else []) for side in [1, -1]})
    return snapshots, creations


def aggregate_h1(m):
    g = m.index.floor("1h")
    out = m.groupby(g).agg(open=("b_open", "first"), high=("b_high", "max"), low=("b_low", "min"), close=("b_close", "last"), n=("b_close", "size"))
    out["full"] = out.n.eq(4)
    out["decision_time"] = out.index + pd.Timedelta(hours=1)
    return out


def outcome(price, atr, start, upper, lower, future_times, future_closes, cfg, frozen=False):
    """Confirm exits on H4 closes; collapse is an explicit competing event."""
    u0, l0 = value(upper, start), value(lower, start)
    streak_up = streak_down = 0
    for j, (t, close) in enumerate(zip(future_times, future_closes)):
        u, l = (u0, l0) if frozen else (value(upper, t), value(lower, t))
        if l >= u:
            return {"label": "collapse", "step": j + 1, "price_driven": False, "advance_atr": 0.}
        streak_up = streak_up + 1 if close > u else 0
        streak_down = streak_down + 1 if close < l else 0
        if max(streak_up, streak_down) >= cfg["invalidation_h4_closes"]:
            side = 1 if streak_up >= cfg["invalidation_h4_closes"] else -1
            advance = side * (close - price) / atr
            return {"label": "upper" if side == 1 else "lower", "step": j + 1,
                    "price_driven": bool(advance >= cfg["price_driven_min_atr"]), "advance_atr": float(advance)}
    return {"label": "none", "step": len(future_times), "price_driven": False, "advance_atr": 0.}


def build(h, m, cfg, structure_builder=structures):
    snapshots, lines = structure_builder(h, cfg)
    h1 = aggregate_h1(m)
    atr = wilder_atr(h, cfg["atr_period"])
    history_ok = h.full.rolling(cfg["history_complete_h4"]).sum().eq(cfg["history_complete_h4"])
    h4pos = h.decision_time.searchsorted(h1.decision_time, side="right") - 1
    records = []
    audit = {key: 0 for key in ["h1_evaluation_bars", "history_or_current_coverage", "missing_two_sides", "on_boundary_or_too_narrow", "future_coverage", "tail"]}
    for j, k in enumerate(h4pos):
        bar = h1.iloc[j]
        t, price = bar.decision_time, float(bar.close)
        if not cfg["first_evaluation_year"] <= t.year <= cfg["last_evaluation_year"]:
            continue
        audit["h1_evaluation_bars"] += 1
        if k < cfg["warmup_h4"] or not bar.full or not history_ok.iloc[k] or not np.isfinite(atr.iloc[k]) or atr.iloc[k] <= 0:
            audit["history_or_current_coverage"] += 1
            continue
        upper_options = [(value(line, t), line) for line in snapshots[k][1] if value(line, t) >= price - 1e-12]
        lower_options = [(value(line, t), line) for line in snapshots[k][-1] if value(line, t) <= price + 1e-12]
        if not upper_options or not lower_options:
            audit["missing_two_sides"] += 1
            continue
        up, upper = min(upper_options, key=lambda z: z[0])
        lo, lower = max(lower_options, key=lambda z: z[0])
        scale = float(atr.iloc[k])
        if min(up - price, price - lo) <= 1e-12 or (up - lo) / scale < cfg["min_width_atr"]:
            audit["on_boundary_or_too_narrow"] += 1
            continue
        last = k + cfg["forecast_h4"]
        if last >= len(h):
            audit["tail"] += 1
            continue
        if not h.full.iloc[k + 1:last + 1].all():
            audit["future_coverage"] += 1
            continue
        width = up - lo
        rate = lower["slope"] - upper["slope"]
        projected4 = width - rate * 4
        crowded = width / scale <= cfg["squeeze_width_atr"] and projected4 <= width * cfg["squeeze_projected_4h_ratio"]
        kind = "two_trends" if upper["kind"] == lower["kind"] == "trend" else ("horizontal_only" if upper["kind"] == lower["kind"] == "horizontal" else "trend_and_horizontal")
        row = {"event_id": len(records), "h1_bar": j, "h4_bar": int(k), "decision_time": t,
               "price": price, "atr": scale, "upper": up, "lower": lo, "width_atr": width / scale,
               "up_room_atr": (up - price) / scale, "down_room_atr": (price - lo) / scale,
               "contraction_atr_per4h": rate * 4 / scale, "projected_width_4h_atr": projected4 / scale,
               "closure_hours": width / rate if rate > 0 else np.nan, "crowded": bool(crowded), "kind": kind,
               "upper_id": upper["id"], "lower_id": lower["id"], "upper_slope": upper["slope"], "lower_slope": lower["slope"],
               "upper_anchor_price": upper["anchor_price"], "lower_anchor_price": lower["anchor_price"],
               "upper_anchor_hour": upper["anchor_hour"], "lower_anchor_hour": lower["anchor_hour"],
               "upper_born_bar": upper["born_bar"], "lower_born_bar": lower["born_bar"],
               "label_end": h.decision_time.iloc[last]}
        for prefix, frozen in [("dynamic", False), ("frozen", True)]:
            result = outcome(price, scale, t, upper, lower, h.decision_time.iloc[k + 1:last + 1], h.close.iloc[k + 1:last + 1], cfg, frozen)
            row.update({f"{prefix}_{key}": v for key, v in result.items()})
        room_diff = (up - price) - (price - lo)
        row["larger_side"] = (1 if room_diff > 0 else -1) if abs(room_diff) >= cfg["room_asymmetry_min_atr"] * scale else 0
        row["next_move_atr"], row["move_side"], row["next_inside"] = np.nan, 0, False
        row["next_h1_available"] = False
        if j + 1 < len(h1):
            nxt = h1.iloc[j + 1]
            if nxt.full and nxt.decision_time - t == pd.Timedelta(hours=1):
                move = float((nxt.close - price) / scale)
                row["next_h1_available"] = True
                row["next_move_atr"] = move
                row["move_side"] = (1 if move > 0 else -1) if abs(move) >= cfg["h1_movement_min_atr"] else 0
                row["next_inside"] = bool(value(lower, nxt.decision_time) < nxt.close < value(upper, nxt.decision_time))
        records.append(row)
    d = pd.DataFrame(records)
    d["block"] = ((d.decision_time - pd.Timestamp("2015-01-01", tz="UTC")).dt.total_seconds() // (86400 * cfg["bootstrap_block_days"])).astype(int)
    d["year"] = d.decision_time.dt.year
    return d, h1, pd.DataFrame(lines), audit


def ci_mean(frame, values, cfg):
    table = pd.DataFrame({"block": frame.block.to_numpy(), "v": np.asarray(values, dtype=float)}).groupby("block").v.agg(["sum", "count"])
    if table.empty:
        return {"n": 0, "mean": None, "ci95": [None, None], "blocks": 0}
    rng = np.random.default_rng(cfg["seed"])
    ix = rng.integers(0, len(table), size=(cfg["bootstrap_replicates"], len(table)))
    means = table["sum"].to_numpy()[ix].sum(axis=1) / table["count"].to_numpy()[ix].sum(axis=1)
    return {"n": len(frame), "mean": float(np.mean(values)), "ci95": np.quantile(means, [.025, .975]).tolist(), "blocks": len(table)}


def room_test(d, cfg):
    qualified = d[(d.larger_side != 0) & (d.move_side != 0)].copy()
    success = (qualified.larger_side == qualified.move_side).astype(float)
    if qualified.empty:
        return {"n": 0, "qualified_fraction": 0.}
    probability_up = qualified.groupby("block").move_side.transform(lambda x: (x == 1).mean())
    reference = np.where(qualified.larger_side == 1, probability_up, 1 - probability_up)
    inside = qualified[qualified.next_inside]
    return {"qualified_fraction": len(qualified) / len(d), "toward_larger_room": ci_mean(qualified, success, cfg),
            "independent_marginals_reference": float(reference.mean()),
            "excess_over_reference": ci_mean(qualified, success - reference, cfg),
            "conditional_still_inside": ci_mean(inside, (inside.larger_side == inside.move_side).astype(float), cfg)}


def event_summary(d):
    n = len(d)
    if not n:
        return {"n": 0}
    return {"n": n, "mean_width_atr": float(d.width_atr.mean()), "confirmed_exit_rate": float(d.dynamic_label.isin(["upper", "lower"]).mean()),
            "price_driven_exit_rate": float(d.dynamic_price_driven.mean()), "collapse_rate": float(d.dynamic_label.eq("collapse").mean()),
            "no_event_rate": float(d.dynamic_label.eq("none").mean()), "frozen_confirmed_exit_rate": float(d.frozen_label.isin(["upper", "lower"]).mean()),
            "frozen_price_driven_exit_rate": float(d.frozen_price_driven.mean())}


def summarize(d, cfg):
    mixed = d[d.kind != "horizontal_only"].copy()
    once = mixed.drop_duplicates(["upper_id", "lower_id"])
    results = {"all": event_summary(d), "by_kind": {k: event_summary(g) for k, g in d.groupby("kind")},
               "mixed": event_summary(mixed), "room": room_test(mixed, cfg), "unique_ponds": event_summary(once),
               "unique_pond_room": room_test(once, cfg), "crowding": {}, "by_year": [], "width_bins": []}
    for flag, name in [(True, "crowded"), (False, "not_crowded")]:
        group = mixed[mixed.crowded == flag]
        results["crowding"][name] = {**event_summary(group), "price_driven_ci": ci_mean(group, group.dynamic_price_driven.astype(float), cfg)}
    moved = mixed[mixed.dynamic_price_driven]
    results["fraction_price_exits_not_crowded"] = float((~moved.crowded).mean()) if len(moved) else None
    results["slope_effect_confirmed"] = ci_mean(mixed, mixed.dynamic_label.isin(["upper", "lower"]).astype(float) - mixed.frozen_label.isin(["upper", "lower"]).astype(float), cfg)
    results["slope_effect_price_driven"] = ci_mean(mixed, mixed.dynamic_price_driven.astype(float) - mixed.frozen_price_driven.astype(float), cfg)
    mixed["width_bin"] = pd.cut(mixed.width_atr, [0, .5, 1, 2, 4, np.inf], right=False).astype(str)
    for key, group in mixed.groupby("width_bin"):
        results["width_bins"].append({"bin": key, **event_summary(group)})
    for year, group in mixed.groupby("year"):
        rt = room_test(group, cfg)
        results["by_year"].append({"year": int(year), **event_summary(group), "room": rt})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=pd.Timestamp.now(tz="UTC").strftime("round3_%Y%m%dT%H%M%SZ"))
    args = parser.parse_args()
    cfg = json.loads((HERE / "round3.json").read_text())
    out = ROOT / "artifacts" / "eurusd_pond" / args.run_id
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "config.json", cfg)
    sources = [HERE / p for p in ["backtest.py", "round3.py", "round3.json", "ROUND3_SETUP.md", "test_round3.py"]]
    (out / "source_snapshot").mkdir()
    for source in sources:
        (out / "source_snapshot" / source.name).write_bytes(source.read_bytes())
    h, m, audit = load_data(ROOT / cfg["source"])
    d, h1, lines, coverage = build(h, m, cfg)
    d.to_csv(out / "events.csv.gz", index=False)
    h1.to_csv(out / "h1.csv.gz")
    lines.to_csv(out / "lines.csv.gz", index=False)
    audit["coverage"] = coverage
    audit["events"] = len(d)
    audit["lines_created"] = len(lines)
    dump(out / "data_audit.json", audit)
    result = summarize(d, cfg)
    dump(out / "results.json", result)
    dump(out / "manifest.json", {"source_hashes": audit["source_hashes"], "code_hashes": {p.name: digest(p) for p in sources}, "config_hash": digest(out / "config.json"), "created_utc": str(pd.Timestamp.now(tz="UTC")), "numpy": np.__version__, "pandas": pd.__version__})
    print(json.dumps({"audit": coverage, **{k: result[k] for k in ["mixed", "room", "crowding", "fraction_price_exits_not_crowded", "slope_effect_price_driven"]}}, indent=2), flush=True)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
