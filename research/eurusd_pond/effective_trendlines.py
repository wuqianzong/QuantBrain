"""Streaming wick-to-wick lines with inside candles skipped against original A.

Separate from round3: historical experiments retain their original definitions.
"""
from .round3 import hours, value


def inside(a, b):
    """Strict inequalities follow the user's stated inside-candle condition."""
    return b.high < a.high and b.low > a.low


def structures(h, cfg):
    active = {1: None, -1: None}
    pending = {1: None, -1: None}
    levels = {1: [], -1: []}
    snapshots, creations = [], []
    for i in range(len(h)):
        b, t = h.iloc[i], h.decision_time.iloc[i]
        if not b.full:
            # An unknown H4 cannot confirm a pivot or a consecutive-close streak.
            pending = {1: None, -1: None}
            for side in [1, -1]:
                for item in levels[side] + ([active[side]] if active[side] else []):
                    item["crosses"] = 0
        else:
            for side in [1, -1]:
                line = active[side]
                if line is not None:
                    beyond = side * (b.close - value(line, t)) > 1e-12
                    line["crosses"] = line["crosses"] + 1 if beyond else 0
                    if line["crosses"] >= cfg["invalidation_h4_closes"]:
                        active[side] = None
                retained = []
                for level in levels[side]:
                    beyond = side * (b.close - level["anchor_price"]) > 1e-12
                    level["crosses"] = level["crosses"] + 1 if beyond else 0
                    if level["crosses"] < cfg["invalidation_h4_closes"] and i - level["pivot_bar"] <= cfg["horizontal_max_age_h4"]:
                        retained.append(level)
                levels[side] = retained

                a_idx = pending[side]
                if a_idx is not None:
                    a = h.iloc[a_idx]
                    if inside(a, b):
                        continue  # Keep original A, including through nested candles.
                    pa = float(a.high if side == 1 else a.low)
                    pb = float(b.high if side == 1 else b.low)
                    if side * (pb - pa) < 0:
                        ta, tb = hours(h.decision_time.iloc[a_idx]), hours(t)
                        line = {"id": f"T{side}_{a_idx}", "kind": "trend", "side": side,
                                "anchor_price": pb, "anchor_hour": tb, "slope": (pb - pa) / (tb - ta),
                                "pivot_bar": a_idx, "born_bar": i, "born_time": str(t),
                                "pivot_price": pa, "pivot_hour": ta, "crosses": 0,
                                "skipped_inside_bars": i - a_idx - 1}
                        active[side] = line
                        creations.append(line.copy())
                    pending[side] = None  # First non-inside B consumes this A.

                if i >= 1 and h.full.iloc[i - 1]:
                    previous = h.iloc[i - 1]
                    local_left = b.high > previous.high if side == 1 else b.low < previous.low
                    if local_left:
                        pending[side] = i

            # Horizontal pivots retain the previous adjacent-candle definition;
            # only sloping trendline anchors are changed in this revision.
            if i >= 2 and h.full.iloc[i - 2:i + 1].all():
                prev, a = h.iloc[i - 2], h.iloc[i - 1]
                for side in [1, -1]:
                    pivot = a.high > prev.high and b.high < a.high if side == 1 else a.low < prev.low and b.low > a.low
                    if pivot:
                        price = float(a.high if side == 1 else a.low)
                        levels[side].append({"id": f"H{side}_{i-1}", "kind": "horizontal", "side": side,
                                             "anchor_price": price, "anchor_hour": hours(t), "slope": 0.,
                                             "pivot_bar": i - 1, "born_bar": i, "born_time": str(t),
                                             "pivot_price": price, "pivot_hour": hours(h.decision_time.iloc[i - 1]), "crosses": 0})
                        levels[side] = levels[side][-cfg["horizontal_max_each_side"]:]
        snapshots.append({side: [x.copy() for x in levels[side]] + ([active[side].copy()] if active[side] else []) for side in [1, -1]})
    return snapshots, creations


def triangle(snapshot, when, price):
    """A positive-width pair remains space; no future breakout is asserted."""
    upper = next((x for x in snapshot[1] if x["kind"] == "trend"), None)
    lower = next((x for x in snapshot[-1] if x["kind"] == "trend"), None)
    if upper is None or lower is None:
        return None
    u, l = value(upper, when), value(lower, when)
    closing_speed = lower["slope"] - upper["slope"]
    return {"upper_id": upper["id"], "lower_id": lower["id"], "upper": u, "lower": l,
            "width": u - l, "has_space": u > l, "price_inside": l <= price <= u and u > l,
            "hours_to_apex": (u - l) / closing_speed if closing_speed > 0 and u > l else None}
