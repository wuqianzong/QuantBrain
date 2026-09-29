"""Causal AUD/JPY P1/P2 parameter discovery and validation.

The simulator uses the production entry and exit decision engines, OANDA
bid/ask bars, USD conversion for CAD quote-currency P&L, and a
chronological discovery/validation/test protocol.  Price-denominated EUR/USD
defaults are scaled before threshold tuning so the initial experiment is not
invalidated by pair volatility differences.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from quantbrain.domain import OrderSide, Quote  # noqa: E402
from quantbrain.market.indicators import atr  # noqa: E402
from quantbrain.strategies.rule_based_trend import (  # noqa: E402
    RuleBasedTrendConfig, RuleBasedTrendContext, RuleBasedTrendEntries, current_macd_cross, infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (  # noqa: E402
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, RuleBasedExitConfig, UptrendExitFamily,
)
from research.oanda_rule_based.backtest import (  # noqa: E402
    HistoricalSnapshots, Pending, Position, _h4_indices, _latest_closed, _pnl, _prepare_scope, _scope_name,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate  # noqa: E402
from research.oanda_rule_based.review_threshold_variant import DATASETS, metrics  # noqa: E402

OUT = Path("artifacts/oanda_rule_based_audjpy")
REFERENCE = "eurusd_2020_2025"
DATASETS = dict(DATASETS)
DATASETS["audjpy_2015_2026"] = {
    "instrument": "AUD_JPY",
    "m5": ROOT / "artifacts/oanda_rule_based_oos/audjpy/raw",
    "m15": ROOT / "artifacts/oanda_rule_based_oos/audjpy/raw/m5_bid.csv.gz",
    "h4": ROOT / "artifacts/oanda_rule_based_oos/audjpy/raw/h4_bid.csv.gz",
    "conversion_m5": ROOT / "artifacts/oanda_rule_based_oos/usdjpy/raw",
    "start": "2015-04-01",
    "end": "2026-09-05",
}
TARGET = "audjpy_2015_2026"


def _m5_to_m15(source: pd.DataFrame) -> pd.DataFrame:
    values = source.resample("15min", origin="start_day", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    counts = source.close.resample(
        "15min", origin="start_day", label="left", closed="left"
    ).count()
    return values[counts == 3].dropna()


def instrument_scale(dataset: str, reference: str = REFERENCE) -> float:
    def median_h4_atr(ds: str) -> float:
        cfg = DATASETS[ds]
        h4 = _frame(cfg["h4"])
        # Use the same dates for both instruments; raw-price ATR ratios are
        # otherwise contaminated by different volatility regimes.
        start, end = pd.Timestamp("2020-01-01", tz="UTC"), pd.Timestamp("2025-11-01", tz="UTC")
        h4 = h4[(h4.index >= start) & (h4.index < end)]
        values = np.array([np.nan if x is None else float(x) for x in atr(h4.high.astype(float).tolist(), h4.low.astype(float).tolist(), h4.close.astype(float).tolist(), 14)])
        return float(np.nanmedian(values))

    return median_h4_atr(dataset) / median_h4_atr(reference)


def simulate_candidate(
    dataset: str,
    scale: float,
    *,
    enabled_profiles: tuple[int, ...] = (1, 2),
    entry_overrides: dict[str, Any] | None = None,
    exit_overrides: dict[str, Any] | None = None,
    exit_threshold_scale: float = 1.0,
    profile1_exit_threshold_scale: float | None = None,
    profile2_exit_threshold_scale: float | None = None,
    units: float = 1000.0,
    slippage_pips_per_side: float = 0.1,
    profile1_require_above_ema200: bool = False,
    end_override: str | None = None,
) -> pd.DataFrame:
    cfg = DATASETS[dataset]
    instrument = cfg["instrument"]
    bid, ask = _frame(cfg["m5"] / "m5_bid.csv.gz"), _frame(cfg["m5"] / "m5_ask.csv.gz")
    conversion_bid = pd.read_csv(
        cfg["conversion_m5"] / "m5_bid.csv.gz", usecols=["time", "close"]
    )
    conversion_ask = pd.read_csv(
        cfg["conversion_m5"] / "m5_ask.csv.gz", usecols=["time", "close"]
    )
    conversion_bid["time"] = pd.to_datetime(conversion_bid.time, utc=True)
    conversion_ask["time"] = pd.to_datetime(conversion_ask.time, utc=True)
    conversion_bid = conversion_bid.set_index("time")
    conversion_ask = conversion_ask.set_index("time")
    conversion_common = conversion_bid.index.intersection(conversion_ask.index)
    conversion_mid = (
        conversion_bid.loc[conversion_common, "close"].astype(float)
        + conversion_ask.loc[conversion_common, "close"].astype(float)
    ) / 2.0
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _m5_to_m15(_frame(cfg["m15"]))
    m30 = aggregate(m15, 30)
    h4 = _frame(cfg["h4"])
    entry_values = dict(
        profile1_target_price_distance=0.05 * scale,
        profile2_target_price_distance=0.02 * scale,
        stop_atr_multiple=1.5,
        profile1_minimum_stop_distance=0.003 * scale,
    )
    entry_values.update(entry_overrides or {})
    entries = RuleBasedTrendEntries(config=RuleBasedTrendConfig(**entry_values))
    exit_values = dict(
        profile1_initial_target_price_distance=0.05 * scale,
        profile2_initial_target_price_distance=0.02 * scale,
        profile2_macd_price_floor=0.0001 * scale,
    )
    exit_values.update(exit_overrides or {})
    exit_config = RuleBasedExitConfig(**exit_values)
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    trade_cross = compared_cross = None
    from quantbrain.strategies.rule_based_trend import MacdCross
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    position: Position | None = None
    pending: Pending | None = None
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    pip_size = 0.01 if instrument.endswith("_JPY") else 0.0001
    slip = slippage_pips_per_side * pip_size
    start_ts = pd.Timestamp(cfg["start"], tz="UTC")
    end_ts = pd.Timestamp(end_override or cfg["end"], tz="UTC")
    warmup_start = start_ts - pd.Timedelta(days=400)
    bid = bid[(bid.index >= warmup_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warmup_start) & (ask.index < end_ts)]
    m15, m30, h4 = (f[(f.index >= warmup_start) & (f.index < end_ts)] for f in (m15, m30, h4))
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    conversion_mid = conversion_mid.reindex(common, method="ffill")
    if conversion_mid.isna().any():
        raise RuntimeError("USD/JPY conversion series does not cover AUD/JPY replay")
    series = {"M5": HistoricalSnapshots(bid, "M5"), "M15": HistoricalSnapshots(m15, "M15"),
              "M30": HistoricalSnapshots(m30, "M30"), "H4": HistoricalSnapshots(h4, "H4")}
    _prepare_scope(series["M30"])
    first = max(260, int(common.searchsorted(start_ts, side="left")))
    best_price = 0.0
    max_profit_r = 0.0
    trade_seq = 0
    entry_meta: dict[str, Any] = {}
    pending_meta: dict[str, Any] = {}
    conversion_price = 1.0

    def decision_meta(decision, trend: dict[str, Any]) -> dict[str, Any]:
        """Record causal entry-state diagnostics for candidate analysis."""
        return {
            "entry_order_type": decision.order_type.value,
            "entry_h4_rsi": float(trend["rsi"][-1]),
            "entry_h4_adx": float(trend["adx_main"][-2]),
            "entry_h4_plus_di": float(trend["adx_plus_di"][-2]),
            "entry_h4_minus_di": float(trend["adx_minus_di"][-2]),
            "entry_h4_atr": float(trend["atr"][-1]),
            "entry_h4_macd": float(trend["macd"][-1]),
            "entry_h4_macd_signal": float(trend["macd_signal"][-1]),
            "entry_above_ema200": float(decision.entry_price > float(trend["ema_200"][-1])),
            "entry_above_lwa240": float(decision.entry_price > float(trend["lwa_240"][-1])),
        }

    def pnl_usd(pos: Position, price: float) -> float:
        quote_pnl = _pnl(pos, price, units)
        return quote_pnl / conversion_price

    def risk_usd(fill: float, stop: float) -> float:
        quote_risk = abs(stop - fill) * units
        return quote_risk / conversion_price

    def close_position(timestamp, price, reason):
        nonlocal position
        assert position is not None
        net = pnl_usd(position, price)
        results.append({"trade_seq": trade_seq, "profile": position.profile, "side": position.side.value,
                        "entry_time": position.entry_time, "exit_time": timestamp, "entry_price": position.entry_price,
                        "exit_price": price, "net_usd": net, "net_r": net / position.initial_risk_usd,
                        "initial_risk_usd": position.initial_risk_usd, "max_profit_r": max_profit_r,
                        "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0, "exit_reason": reason,
                        **entry_meta})
        last_activity_h4[position.profile] = current_h4
        position = None

    def open_position(pos: Position, meta: dict[str, Any]):
        nonlocal position, best_price, max_profit_r, trade_seq, entry_meta
        position = pos
        entry_meta = meta
        trade_seq += 1
        best_price = pos.entry_price
        max_profit_r = 0.0

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        conversion_price = float(conversion_mid.iloc[base_index])
        if timestamp >= end_ts:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259:
            continue
        scope_name = _scope_name(series["M30"], m30_index)
        snapshots = {"M5": series["M5"].snapshot(base_index), "M15": series["M15"].snapshot(m15_index), "H4": series["H4"].snapshot(h4_index)}
        if scope_name == "M30":
            snapshots["M30"] = series["M30"].snapshot(m30_index)
        trade_cross = current_macd_cross(snapshots["M5"], trade_cross)
        compared_cross = current_macd_cross(snapshots["M15"], compared_cross)
        context = RuleBasedTrendContext(snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
                                        infer_recent_trend(snapshots["M5"]), trade_cross, compared_cross)
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]

        if pending is not None:
            if timestamp >= pending.expiry_time:
                pending = None
            elif float(ask_bar.high) >= pending.decision.entry_price:
                fill = max(float(ask_bar.open), pending.decision.entry_price) - slip
                risk = risk_usd(fill, pending.decision.stop_loss)
                open_position(Position(2, OrderSide.SELL, timestamp, current_h4, fill, pending.decision.stop_loss, pending.decision.take_profit, risk), pending_meta)
                pending = None
                pending_meta = {}

        if position is not None:
            if position.side is OrderSide.BUY:
                if float(bid_bar.low) <= position.stop_loss:
                    close_position(timestamp, min(float(bid_bar.open), position.stop_loss) - slip, f"protective_stop:{position.last_protection_reason}")
                elif float(bid_bar.high) >= position.take_profit:
                    close_position(timestamp, max(float(bid_bar.open), position.take_profit) - slip, "take_profit")
            else:
                if float(ask_bar.high) >= position.stop_loss:
                    close_position(timestamp, max(float(ask_bar.open), position.stop_loss) + slip, f"protective_stop:{position.last_protection_reason}")
                elif float(ask_bar.low) <= position.take_profit:
                    close_position(timestamp, min(float(ask_bar.open), position.take_profit) + slip, "take_profit")

        if position is not None:
            is_buy = position.side is OrderSide.BUY
            executable_close = float(bid_bar.close if is_buy else ask_bar.close)
            profit = pnl_usd(position, executable_close)
            best_price = max(best_price, executable_close) if is_buy else min(best_price, executable_close)
            max_profit_r = max(max_profit_r, profit / position.initial_risk_usd)
            bars_open = max(0, current_h4 - position.entry_h4_index)
            threshold_scale = (
                profile1_exit_threshold_scale if position.profile == 1 else profile2_exit_threshold_scale
            )
            exit_context = ExitFamilyContext(
                snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
                threshold_scale=exit_threshold_scale if threshold_scale is None else threshold_scale,
                config=exit_config,
            )
            managed = ManagedPosition(str(len(results) + 1), instrument, position.side, 73834 if position.profile == 1 else 63834,
                                      position.entry_price, float(bid_bar.close), profit, position.stop_loss, position.take_profit, bars_open)
            if position.profile == 1:
                decision = up_exit.evaluate(managed, exit_context)
            else:
                decision, position.track = down_exit.evaluate(managed, exit_context, position.track)
            if decision is not None:
                if decision.close_immediately:
                    close_position(timestamp, executable_close - slip if is_buy else executable_close + slip, decision.reason)
                else:
                    position.stop_loss = decision.stop_loss
                    position.take_profit = decision.take_profit
                    position.last_protection_reason = decision.reason

        if position is not None or pending is not None:
            continue
        quote = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        evaluators = tuple(
            evaluator for profile, evaluator in ((1, entries.profile1), (2, entries.profile2))
            if profile in enabled_profiles
        )
        for evaluator in evaluators:
            decision = evaluator(context, quote)
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            if (
                decision.profile == 1
                and profile1_require_above_ema200
                and decision.entry_price <= float(snapshots["H4"]["ema_200"][-1])
            ):
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pending = Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4)
                pending_meta = decision_meta(decision, snapshots["H4"])
            else:
                fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                risk = risk_usd(fill, decision.stop_loss)
                open_position(Position(decision.profile, decision.side, timestamp, current_h4, fill, decision.stop_loss, decision.take_profit, risk), decision_meta(decision, snapshots["H4"]))
            break

    if position is not None:
        final_index = min(len(common) - 1, int(common.searchsorted(end_ts, side="left") - 1))
        final_bar = bid.iloc[final_index] if position.side is OrderSide.BUY else ask.iloc[final_index]
        raw = float(final_bar.close)
        close_position(common[final_index], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test")
    return pd.DataFrame(results)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    k = instrument_scale(TARGET)
    print(f"AUD/JPY raw H4 ATR scale versus EUR/USD: {k:.6f}", flush=True)
    variants = {
        "unscaled_both": (1.0, (1, 2)),
        "scaled_both": (k, (1, 2)),
        "scaled_p1": (k, (1,)),
        "scaled_p2": (k, (2,)),
    }
    rows: list[dict[str, Any]] = []
    for name, (scale, profiles) in variants.items():
        print(f"running {name}", flush=True)
        trades = simulate_candidate(
            TARGET, scale, enabled_profiles=profiles, end_override="2021-01-01"
        )
        trades.to_csv(OUT / f"discovery_{name}.csv.gz", index=False, compression="gzip")
        summary = {"name": name, "scale": scale, "profiles": list(profiles), **metrics(trades)}
        rows.append(summary)
        print(summary, flush=True)
        if not trades.empty:
            years = pd.to_datetime(trades.entry_time, utc=True).dt.year
            print(
                "yearly",
                {str(year): metrics(trades.loc[years == year]) for year in sorted(years.unique())},
                flush=True,
            )
    pd.DataFrame(rows).to_csv(OUT / "discovery_baselines.csv", index=False)


def run_one(args: argparse.Namespace) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    scale = instrument_scale(TARGET) if args.scale == "auto" else float(args.scale)
    profiles = tuple(int(value) for value in args.profiles.split(","))
    entry_overrides = json.loads(args.entry_json)
    exit_overrides = json.loads(args.exit_json)
    trades = simulate_candidate(
        TARGET,
        scale,
        enabled_profiles=profiles,
        entry_overrides=entry_overrides,
        exit_overrides=exit_overrides,
        exit_threshold_scale=args.exit_threshold_scale,
        profile1_exit_threshold_scale=args.profile1_exit_threshold_scale,
        profile2_exit_threshold_scale=args.profile2_exit_threshold_scale,
        slippage_pips_per_side=args.slippage_pips_per_side,
        profile1_require_above_ema200=args.profile1_require_above_ema200,
        end_override=args.end,
    )
    output = OUT / f"{args.name}.csv.gz"
    trades.to_csv(output, index=False, compression="gzip")
    print(json.dumps({
        "name": args.name,
        "scale": scale,
        "profiles": list(profiles),
        "entry_overrides": entry_overrides,
        "exit_overrides": exit_overrides,
        "exit_threshold_scale": args.exit_threshold_scale,
        "profile1_exit_threshold_scale": args.profile1_exit_threshold_scale,
        "profile2_exit_threshold_scale": args.profile2_exit_threshold_scale,
        "slippage_pips_per_side": args.slippage_pips_per_side,
        "profile1_require_above_ema200": args.profile1_require_above_ema200,
        "end": args.end,
        **metrics(trades),
    }, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--name")
    parser.add_argument("--scale", default="auto")
    parser.add_argument("--profiles", default="1,2")
    parser.add_argument("--entry-json", default="{}")
    parser.add_argument("--exit-json", default="{}")
    parser.add_argument(
        "--exit-threshold-scale",
        "--exit-risk-multiplier",
        dest="exit_threshold_scale",
        type=float,
        default=1.0,
    )
    parser.add_argument("--profile1-exit-threshold-scale", type=float)
    parser.add_argument("--profile2-exit-threshold-scale", type=float)
    parser.add_argument("--slippage-pips-per-side", type=float, default=0.1)
    parser.add_argument("--profile1-require-above-ema200", action="store_true")
    parser.add_argument("--end", default="2021-01-01")
    parsed = parser.parse_args()
    run_one(parsed) if parsed.name else main()
