"""Backtest mean-reversion strategies targeted at P1/P2's early consolidation window.

Question (2026-12-01):
    Is there an exploitable mean-reversion pattern during the consolidation
    period right after a P1/P2 entry (without touching the main P1/P2 trade)?

Method:
    Uses the production-faithful P1/P2 replay ledgers (442 EUR/USD + 311 USD/JPY,
    2015-04 to 2026-08) and their M5 bid/ask paths from `scale_out_study.py`.
    - Discovery: entries < 2019-01-01
    - Validation (OOS): entries >= 2019-01-01
    - Real M5 bid/ask execution with 0.1 pip/side slippage; conservative
      same-bar ordering (stop checked before target if both occur in one M5 bar).

Part A: Consolidation path anatomy (touch rates & conditional reversion vs continuation).
Part B: Three separate-sleeve MR strategy families triggered on P1/P2 trades:
    1. counter_fade: fade P1/P2 at +k R targeting 0 R, stop +(k + s) R.
    2. dip_fade: enter same direction on early dip -d R targeting tp_r, stop -1.0 R.
    3. pullback_bounce: after P1/P2 reaches +k R then pulls back to <= +b R,
       enter same direction targeting +k R, stop -sl_r R.

Run:
    python3 -m research.oanda_rule_based.consolidation_mr_study
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.oanda_profile5.timeframe_sweep import _frame  # noqa: E402
from research.oanda_rule_based.scale_out_study import PAIRS, SLIP_PIPS, SPLIT, UNITS  # noqa: E402

OUT = ROOT / "artifacts/oanda_rule_based/consolidation_mr_study"


def load_trade_paths() -> list[dict[str, Any]]:
    paths: list[dict[str, Any]] = []
    for pair, cfg in PAIRS.items():
        pip = 0.01 if cfg["jpy"] else 0.0001
        slip_price = SLIP_PIPS * pip
        ledger = pd.read_csv(cfg["ledger"])
        ledger["entry_time"] = pd.to_datetime(ledger["entry_time"], utc=True)
        ledger["exit_time"] = pd.to_datetime(ledger["exit_time"], utc=True)
        if "initial_risk_usd" not in ledger:
            ledger["initial_risk_usd"] = (ledger["net_usd"] / ledger["net_r"]).abs()

        bid = pd.concat([_frame(d / "m5_bid.csv.gz") for d in cfg["m5"]]).sort_index()
        ask = pd.concat([_frame(d / "m5_ask.csv.gz") for d in cfg["m5"]]).sort_index()
        bid = bid[~bid.index.duplicated(keep="first")]
        ask = ask[~ask.index.duplicated(keep="first")].reindex(bid.index).ffill()

        for tid, t in ledger.iterrows():
            risk_usd = float(t["initial_risk_usd"])
            if not np.isfinite(risk_usd) or risk_usd <= 0:
                continue
            d = 1.0 if t["side"] == "BUY" else -1.0
            # Price-per-1R in quote currency
            # For USD_JPY, net_usd / net_r = risk_usd, and 1 pip move = UNITS * pip / quote_conv.
            # Exact R-per-price conversion from entry -> exit:
            dist_price = abs(float(t["entry_price"]) - float(t["stop_loss"])) if "stop_loss" in t and pd.notna(t.get("stop_loss")) else None
            if dist_price is None or dist_price <= 0:
                # Infer 1R price move from exit_price & price-only net_r
                # Fallback: approximate from risk_usd / UNITS for EUR_USD, or scale using net_r vs price diff
                price_move = (float(t["exit_price"]) - float(t["entry_price"])) * d
                if abs(float(t["net_r"])) > 0.05 and abs(price_move) > 0:
                    dist_price = abs(price_move / float(t["net_r"]))
                else:
                    dist_price = risk_usd / UNITS

            sl = slice(t["entry_time"] + pd.Timedelta(minutes=5), t["exit_time"] - pd.Timedelta(minutes=5))
            b, a = bid.loc[sl], ask.loc[sl]
            if len(b) < 2:
                continue

            # All marks expressed in R of main trade from main entry_price:
            # For BUY: close_side = bid, open_side = ask
            # For SELL: close_side = ask, open_side = bid
            if d > 0:
                same_fav = (b["high"].to_numpy(float) - float(t["entry_price"])) / dist_price
                same_adv = (b["low"].to_numpy(float) - float(t["entry_price"])) / dist_price
                opp_fav = (float(t["entry_price"]) - a["low"].to_numpy(float)) / dist_price
                opp_adv = (float(t["entry_price"]) - a["high"].to_numpy(float)) / dist_price
                close_px = (b["close"].to_numpy(float) - float(t["entry_price"])) / dist_price
                spread_r = (a["close"].to_numpy(float) - b["close"].to_numpy(float)) / dist_price
            else:
                same_fav = (float(t["entry_price"]) - a["low"].to_numpy(float)) / dist_price
                same_adv = (float(t["entry_price"]) - a["high"].to_numpy(float)) / dist_price
                opp_fav = (b["high"].to_numpy(float) - float(t["entry_price"])) / dist_price
                opp_adv = (b["low"].to_numpy(float) - float(t["entry_price"])) / dist_price
                close_px = (float(t["entry_price"]) - a["close"].to_numpy(float)) / dist_price
                spread_r = (a["close"].to_numpy(float) - b["close"].to_numpy(float)) / dist_price

            age_h = (b.index - t["entry_time"]).total_seconds().to_numpy(float) / 3600.0
            era = "val" if t["entry_time"] >= SPLIT else "disc"
            paths.append({
                "pair": pair,
                "era": era,
                "profile": int(t["profile"]),
                "entry_time": t["entry_time"],
                "main_net_r": float(t["net_r"]),
                "slip_r": slip_price / dist_price,
                "same_fav": same_fav,
                "same_adv": same_adv,
                "opp_fav": opp_fav,
                "opp_adv": opp_adv,
                "close_r": close_px,
                "spread_r": spread_r,
                "age_h": age_h,
            })
    return paths


def part_a_anatomy(paths: list[dict[str, Any]]) -> None:
    print("=== PART A: Consolidation Anatomy (all trades, n={}) ===".format(len(paths)))
    # 1. After touching +k R within window H=48h, does it hit 0 R first or +(k+0.5) R first?
    for k in (0.5, 0.75, 1.0):
        for s in (0.5, 0.75, 1.0):
            rev, cont = 0, 0
            for p in paths:
                hit = np.flatnonzero((p["age_h"] <= 48.0) & (p["same_fav"] >= k))
                if not len(hit):
                    continue
                i = hit[0]
                for j in range(i + 1, len(p["same_fav"])):
                    hit_cont = p["same_fav"][j] >= k + s
                    hit_rev = p["same_adv"][j] <= 0.0
                    if hit_cont:
                        cont += 1
                        break
                    if hit_rev:
                        rev += 1
                        break
            tot = rev + cont
            print(f"  After +{k:.2f}R (<=48h): revert to 0R={rev}/{tot} ({rev/tot:.1%}) vs continue to +{k+s:.2f}R={cont}/{tot} ({cont/tot:.1%})" if tot else "")

    # 2. After dipping to -d R within 48h, does it rebound to 0R/+0.25R before -1.0R?
    print("")
    for d_r in (0.35, 0.5, 0.75):
        for tp in (0.0, 0.25, 0.5):
            win, loss = 0, 0
            for p in paths:
                hit = np.flatnonzero((p["age_h"] <= 48.0) & (p["same_adv"] <= -d_r))
                if not len(hit):
                    continue
                i = hit[0]
                for j in range(i + 1, len(p["same_fav"])):
                    if p["same_adv"][j] <= -1.0:
                        loss += 1
                        break
                    if p["same_fav"][j] >= tp:
                        win += 1
                        break
            tot = win + loss
            print(f"  After -{d_r:.2f}R dip (<=48h): rebound to {tp:+.2f}R={win}/{tot} ({win/tot:.1%}) vs hit -1.0R={loss}/{tot} ({loss/tot:.1%})" if tot else "")

    # 3. Trade-5155 pattern: reached +k R then pulled back to <= b R within 72h -> what happens next?
    print("")
    for k in (0.5, 0.75, 1.0):
        for b in (0.0, 0.1):
            rebounce, stopout = 0, 0
            for p in paths:
                hit = np.flatnonzero((p["age_h"] <= 72.0) & (p["same_fav"] >= k))
                if not len(hit):
                    continue
                i0 = hit[0]
                pb = np.flatnonzero((p["age_h"][i0 + 1:] <= 72.0) & (p["same_adv"][i0 + 1:] <= b))
                if not len(pb):
                    continue
                i1 = i0 + 1 + pb[0]
                for j in range(i1 + 1, len(p["same_fav"])):
                    if p["same_adv"][j] <= -1.0:
                        stopout += 1
                        break
                    if p["same_fav"][j] >= k:
                        rebounce += 1
                        break
            tot = rebounce + stopout
            print(f"  5155-pattern (+{k:.2f}R -> <={b:.2f}R within 72h): rebounce +{k:.2f}R={rebounce}/{tot} ({rebounce/tot:.1%}) vs -1.0R={stopout}/{tot}" if tot else "")


def eval_counter_fade(p: dict[str, Any], k: float, s: float, tp_r: float, window_h: float | None) -> float | None:
    """Enter opposite direction when main reaches +k R; TP at tp_r (e.g. 0), SL at +(k+s) R."""
    mask = p["same_fav"] >= k
    if window_h is not None:
        mask = mask & (p["age_h"] <= window_h)
    hit = np.flatnonzero(mask)
    if not len(hit):
        return None
    i = int(hit[0])
    # Opposite-side limit fill at +k R (or close? Limit at +k R on opp_fav/same_fav)
    # Wait: entering OPPOSITE direction at level +k R of main:
    # For main BUY -> we SELL at bid=+k R. Our SL is at ask = +(k+s) R, TP is at ask = tp_r.
    # For main SELL -> we BUY at ask=+k R (same_fav == k is ask). Our SL is bid = +(k+s) R, TP is bid = tp_r.
    # In both cases, we enter at mark +k R less 1-side slip, and exit on opposite-side quotes!
    # Spread cost is already captured because opp_fav/opp_adv uses the opposite side's price!
    entry_r = k - p["slip_r"]
    sl_level = k + s
    for j in range(i + 1, len(p["opp_adv"])):
        # Main price moving further favorable = opp_adv moving against our fade (towards +inf)
        # Note: opp_adv is (entry - ask_high) for main BUY = -same_fav_ask; simpler:
        # Check main's adverse for fade SL: for main BUY, fade is SELL -> SL hit when ask_high >= entry + (k+s)*dist -> -opp_adv >= k+s
        if -p["opp_adv"][j] >= sl_level:
            return (entry_r - sl_level) - p["slip_r"]  # negative: -(s + 2*slip)
        if -p["opp_fav"][j] <= tp_r:
            return (entry_r - tp_r) - p["slip_r"]  # positive: (k - tp_r - 2*slip)
    # Time/main-exit close at end of path
    exit_mark = -p["opp_fav"][-1]
    return (entry_r - exit_mark) - p["slip_r"]


def eval_dip_fade(p: dict[str, Any], d_r: float, tp_r: float, sl_r: float, window_h: float | None) -> float | None:
    """Enter same direction when main dips to -d_r R; TP at tp_r, SL at -sl_r."""
    mask = p["same_adv"] <= -d_r
    if window_h is not None:
        mask = mask & (p["age_h"] <= window_h)
    hit = np.flatnonzero(mask)
    if not len(hit):
        return None
    i = int(hit[0])
    # Same-direction limit buy/sell at -d_r R (cost includes spread + slip)
    entry_level = -d_r + p["spread_r"][i] + p["slip_r"]
    for j in range(i + 1, len(p["same_adv"])):
        if p["same_adv"][j] <= -sl_r:
            return (-sl_r - entry_level) - p["slip_r"]
        if p["same_fav"][j] >= tp_r:
            return (tp_r - entry_level) - p["slip_r"]
    return (p["close_r"][-1] - entry_level) - p["slip_r"]


def eval_pullback_bounce(p: dict[str, Any], k: float, b: float, tp_r: float, sl_r: float, window_h: float | None) -> float | None:
    """5155-style: reach +k R, pull back to <= +b R, enter same direction targeting +tp_r, SL at -sl_r."""
    mask1 = p["same_fav"] >= k
    if window_h is not None:
        mask1 = mask1 & (p["age_h"] <= window_h)
    hit1 = np.flatnonzero(mask1)
    if not len(hit1):
        return None
    i0 = int(hit1[0])
    mask2 = p["same_adv"][i0 + 1:] <= b
    if window_h is not None:
        mask2 = mask2 & (p["age_h"][i0 + 1:] <= window_h)
    hit2 = np.flatnonzero(mask2)
    if not len(hit2):
        return None
    i = i0 + 1 + int(hit2[0])
    entry_level = b + p["spread_r"][i] + p["slip_r"]
    for j in range(i + 1, len(p["same_adv"])):
        if p["same_adv"][j] <= -sl_r:
            return (-sl_r - entry_level) - p["slip_r"]
        if p["same_fav"][j] >= tp_r:
            return (tp_r - entry_level) - p["slip_r"]
    return (p["close_r"][-1] - entry_level) - p["slip_r"]


def summarize_rule(family: str, label: str, paths: list[dict[str, Any]], fn) -> dict[str, Any]:
    res = {"family": family, "rule": label}
    all_r = []
    for sub_name, filt in (
        ("disc_eur", lambda p: p["era"] == "disc" and p["pair"] == "EUR_USD"),
        ("disc_jpy", lambda p: p["era"] == "disc" and p["pair"] == "USD_JPY"),
        ("val_eur", lambda p: p["era"] == "val" and p["pair"] == "EUR_USD"),
        ("val_jpy", lambda p: p["era"] == "val" and p["pair"] == "USD_JPY"),
    ):
        vals = [r for p in paths if filt(p) for r in [fn(p)] if r is not None]
        res[f"{sub_name}_n"] = len(vals)
        res[f"{sub_name}_r"] = round(float(np.sum(vals)), 2) if vals else 0.0
        all_r.extend(vals)
    arr = np.array(all_r, dtype=float)
    n = len(arr)
    t_stat, p_val = stats.ttest_1samp(arr, 0.0) if n > 1 else (0.0, 1.0)
    res["total_n"] = n
    res["win_rate"] = round(float((arr > 0).mean()), 3) if n else 0.0
    res["mean_r"] = round(float(arr.mean()), 3) if n else 0.0
    res["total_r"] = round(float(arr.sum()), 2) if n else 0.0
    res["t_stat"] = round(float(t_stat), 2)
    res["p_val"] = round(float(p_val), 4)
    res["passes_disc_both"] = bool(res["disc_eur_r"] > 0 and res["disc_jpy_r"] > 0)
    res["passes_all_4"] = bool(
        res["disc_eur_r"] > 0 and res["disc_jpy_r"] > 0 and res["val_eur_r"] > 0 and res["val_jpy_r"] > 0
    )
    return res


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = load_trade_paths()
    part_a_anatomy(paths)

    rows: list[dict[str, Any]] = []
    # Family 1: counter_fade
    for k in (0.5, 0.75, 1.0, 1.5):
        for s in (0.5, 0.75, 1.0):
            for w in (48.0, None):
                rows.append(summarize_rule(
                    "counter_fade",
                    f"fade@{k}R tp=0 sl=+{k+s}R w={w}",
                    paths,
                    lambda p, k=k, s=s, w=w: eval_counter_fade(p, k, s, 0.0, w),
                ))

    # Family 2: dip_fade
    for d_r in (0.35, 0.5, 0.75):
        for tp_r in (0.0, 0.25, 0.5):
            for w in (48.0, None):
                rows.append(summarize_rule(
                    "dip_fade",
                    f"dip@-{d_r}R tp={tp_r}R sl=-1R w={w}",
                    paths,
                    lambda p, d_r=d_r, tp_r=tp_r, w=w: eval_dip_fade(p, d_r, tp_r, 1.0, w),
                ))

    # Family 3: pullback_bounce (5155 pattern)
    for k in (0.5, 0.75, 1.0):
        for b in (0.0, 0.1):
            for sl_r in (0.75, 1.0):
                for w in (72.0, None):
                    rows.append(summarize_rule(
                        "pullback_bounce",
                        f"pb({k}->{b}) tp={k}R sl=-{sl_r}R w={w}",
                        paths,
                        lambda p, k=k, b=b, sl_r=sl_r, w=w: eval_pullback_bounce(p, k, b, k, sl_r, w),
                    ))

    df = pd.DataFrame(rows)
    df.to_csv(OUT / "all_rules.csv", index=False)

    print("\n=== PART B: Summary across 3 MR Families (753 trades total: 442 EUR + 311 JPY) ===")
    for fam in ("counter_fade", "dip_fade", "pullback_bounce"):
        sub = df[df["family"] == fam].sort_values("total_r", ascending=False)
        print(f"\n--- {fam} (tested={len(sub)}, passes_disc_both={sub['passes_disc_both'].sum()}, passes_all_4={sub['passes_all_4'].sum()}) ---")
        print(sub.head(5)[["rule", "total_n", "win_rate", "mean_r", "total_r", "t_stat", "p_val", "disc_eur_r", "disc_jpy_r", "val_eur_r", "val_jpy_r"]].to_string(index=False))

    (OUT / "summary.json").write_text(
        json.dumps({
            "total_paths": len(paths),
            "rules_tested": len(df),
            "passes_disc_both": int(df["passes_disc_both"].sum()),
            "passes_all_4": int(df["passes_all_4"].sum()),
            "best_per_family": {
                fam: df[df["family"] == fam].sort_values("total_r", ascending=False).head(3).to_dict("records")
                for fam in ("counter_fade", "dip_fade", "pullback_bounce")
            },
        }, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
