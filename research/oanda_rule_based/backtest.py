"""Causal OANDA bar replay for legacy Profile 1/2 and shared exits.

The replay evaluates signals after each completed M5 bar, uses only completed
M15/M30/H4 bars, and executes protective orders against OANDA bid/ask bars.
This deliberately avoids look-ahead. It cannot reproduce MetaTrader's
tick-by-tick use of a forming higher-timeframe candle, so the output is an
independent economic verification rather than an event-parity certificate.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from quantbrain.brokers.oanda import OandaBroker
from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.market.indicators import adx, atr, bollinger_bands, ema, macd, rsi, sma
from quantbrain.market.snapshots import (
    TIMEFRAME_IDS,
    _legacy_processed_candles,
    _legacy_trend_groups,
    _trend_result,
)
from quantbrain.strategies.rule_based_trend import (
    MacdCross,
    RuleBasedEntryDecision,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    current_macd_cross,
    infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    SellProfitTrack,
    UptrendExitFamily,
)
from research.oanda_profile5.pipeline import credentials, rfc3339, sha256, utc, write_candles
from research.oanda_profile5.timeframe_sweep import _frame, aggregate


ROOT = Path("artifacts/oanda_rule_based")
M5_BID = ROOT / "raw" / "m5_bid.csv.gz"
M5_ASK = ROOT / "raw" / "m5_ask.csv.gz"
M15_BID = Path("artifacts/oanda_profile5/raw/m15_bid.csv.gz")
H4_BID = Path("artifacts/oanda_profile5/raw/h4_bid.csv.gz")
MT5_TRADES = Path("imports/metatrader_backtests/Profile 5/BT_6.5_P1P2 tradedetails.csv")
REPORT = ROOT / "reports" / "backtest_2020_2025.json"
TRADES = ROOT / "trades" / "backtest_2020_2025.csv.gz"


@dataclass
class Position:
    profile: int
    side: OrderSide
    entry_time: pd.Timestamp
    entry_h4_index: int
    entry_price: float
    stop_loss: float
    take_profit: float
    initial_risk_usd: float
    track: SellProfitTrack = SellProfitTrack()
    last_protection_reason: str = "initial"
    remaining: float = 1.0
    banked_usd: float = 0.0
    units: float = 1000.0


@dataclass
class Pending:
    decision: RuleBasedEntryDecision
    created_time: pd.Timestamp
    expiry_time: pd.Timestamp
    created_h4_index: int
    units: float = 1000.0


class HistoricalSnapshots:
    """Precompute indicators once and materialize only the required 50-bar tail."""

    def __init__(self, frame: pd.DataFrame, granularity: str) -> None:
        self.frame = frame
        self.granularity = granularity
        self.times = [timestamp.isoformat() for timestamp in frame.index]
        self.open = frame.open.to_numpy(dtype=float)
        self.high = frame.high.to_numpy(dtype=float)
        self.low = frame.low.to_numpy(dtype=float)
        self.close = frame.close.to_numpy(dtype=float)
        self.volume = frame.volume.to_numpy(dtype=float)
        close = self.close.tolist()
        high = self.high.tolist()
        low = self.low.tolist()
        main, signal, histogram = macd(close, 10, 21, 7)
        adx_main, plus, minus = adx(high, low, close, 14)
        upper, middle, lower = bollinger_bands(close, 20, 2.0)
        self.values: dict[str, Sequence[float | None]] = {
            "ma_5": sma(close, 5),
            "sma_25": sma(close, 25),
            "ema_50": sma(close, 50),
            "ema_100": sma(close, 100),
            "ema_200": ema(close, 200),
            "lwa_240": ema(close, 240),
            "rsi": rsi(close, 14),
            "macd": main,
            "macd_signal": signal,
            "macd_histogram": histogram,
            "adx_main": adx_main,
            "adx_plus_di": plus,
            "adx_minus_di": minus,
            "ibb_upper": upper,
            "ibb_middle": middle,
            "ibb_lower": lower,
            "atr": atr(high, low, close, 14),
        }
        self._cache_index = -1
        self._cache: dict[str, Any] | None = None

    def snapshot(self, index: int) -> dict[str, Any]:
        if index == self._cache_index and self._cache is not None:
            return self._cache
        if index < 259:
            raise ValueError("historical snapshot is not warmed up")
        start = index - 49
        needs_candles = self.granularity in {"M5", "M15", "H4"}
        candles = [
            Candle(self.times[item], self.open[item], self.high[item], self.low[item], self.close[item], self.volume[item])
            for item in range(start, index + 1)
        ] if needs_candles else []
        result: dict[str, Any] = {
            "time": self.times[index],
            "timeframe": TIMEFRAME_IDS[self.granularity],
            "candles": [item.as_quantbrain_dict() for item in candles],
            "recent_high": float(self.high[index - 100]),
            "recent_low": float(self.low[index - 100]),
        }
        required_values = {
            "M5": {"macd", "macd_signal"},
            "M15": {"ma_5", "sma_25", "rsi", "macd", "macd_signal", "macd_histogram"},
            "M30": {"rsi"},
            "H4": {
                "ma_5", "sma_25", "ema_50", "ema_100", "ema_200", "lwa_240",
                "rsi", "macd", "macd_signal", "macd_histogram", "adx_main",
                "adx_plus_di", "adx_minus_di", "ibb_upper", "ibb_middle",
                "ibb_lower", "atr",
            },
        }[self.granularity]
        for name in required_values:
            values = self.values[name]
            tail = values[start : index + 1]
            if any(value is None or not math.isfinite(float(value)) for value in tail):
                raise ValueError(f"{name} is not warmed up at {index}")
            result[name] = [float(value) for value in tail]
        if self.granularity == "H4":
            result["di_plus"] = result["adx_plus_di"]
            result["di_minus"] = result["adx_minus_di"]
        all_trend_sources = {
            "ma_5_trend": "ma_5", "sma_25_trend": "sma_25",
            "ema_50_trend": "ema_50", "ema_100_trend": "ema_100",
            "ema_200_trend": "ema_200", "lwa_240_trend": "lwa_240",
            "rsi_trend": "rsi", "macd_trend": "macd",
            "signal_trend": "macd_signal", "histogram_trend": "macd_histogram",
            "adx_main_trend": "adx_main", "adx_plus_di_trend": "adx_plus_di",
            "adx_minus_di_trend": "adx_minus_di", "ibb_upper_trend": "ibb_upper",
            "ibb_middle_trend": "ibb_middle", "ibb_lower_trend": "ibb_lower",
            "atr_trend": "atr",
        }
        required_trends = {
            "M5": {"macd_trend"},
            "M15": {"macd_trend", "sma_25_trend", "histogram_trend"},
            "M30": set(),
            "H4": set(all_trend_sources),
        }[self.granularity]
        for target in required_trends:
            source = all_trend_sources[target]
            result[target] = _legacy_trend_groups(result[source])
        result["processed_candles"] = (
            _legacy_processed_candles(candles)
            if self.granularity in {"M5", "M15", "H4"}
            else []
        )
        for name in ("tbw_ratio", "tbw_ratioAvg", "tbw_ratioStd", "tbw_ratioAdj"):
            result[name] = [0.0] * 50
        default = [_trend_result("UPWARD", 0.0) for _ in range(5)]
        for name in ("tbw_ratio_trend", "tbw_ratioAvg_trend", "tbw_ratioStd_trend", "tbw_ratioAdj_trend"):
            result[name] = [dict(item) for item in default]
        self._cache_index, self._cache = index, result
        return result


def download_m5(start: str, end: str, output: Path = ROOT) -> None:
    broker = OandaBroker(credentials())
    start_time, end_time = utc(start), utc(end)
    bids: dict[str, Candle] = {}
    asks: dict[str, Candle] = {}
    cursor = start_time
    while cursor < end_time:
        boundary = min(cursor + timedelta(days=14), end_time)
        bid_batch, ask_batch = broker.get_bid_ask_candles_between(
            "EUR_USD", "M5", rfc3339(cursor), rfc3339(boundary)
        )
        for candle in bid_batch:
            if candle.complete and start_time <= utc(candle.time) < end_time:
                bids[candle.time] = candle
        for candle in ask_batch:
            if candle.complete and start_time <= utc(candle.time) < end_time:
                asks[candle.time] = candle
        cursor = boundary
        print(f"downloaded through {rfc3339(cursor)}: {len(bids):,} M5 bars", flush=True)
        time.sleep(0.05)
    common = sorted(set(bids).intersection(asks), key=utc)
    if not common:
        raise RuntimeError("no aligned OANDA M5 bid/ask candles downloaded")
    write_candles(output / "raw" / "m5_bid.csv.gz", [bids[key] for key in common])
    write_candles(output / "raw" / "m5_ask.csv.gz", [asks[key] for key in common])


def _latest_closed(index: pd.DatetimeIndex, end: pd.Timestamp, minutes: int) -> int:
    return int(index.searchsorted(end - pd.Timedelta(minutes=minutes), side="right") - 1)


def _h4_indices(index: pd.DatetimeIndex, end: pd.Timestamp) -> tuple[int, int]:
    current = int(index.searchsorted(end, side="right") - 1)
    return current, current - 1


def _scope_name(m30_series: HistoricalSnapshots, m30_index: int) -> str:
    check = m30_index - 1  # MQL identifyTrendScope(..., shift=2)
    if check < 0:
        return "H4"
    values = [m30_series.values[name][check] for name in ("_ema25", "_ema50", "_ema200", "_ema240")]
    if any(value is None for value in values):
        return "H4"
    ma25, ma50, ma200, ma240 = (float(value) for value in values)
    return "M30" if ((ma25 > ma50 and ma200 < ma240) or (ma25 < ma50 and ma200 > ma240)) else "H4"


def _prepare_scope(series: HistoricalSnapshots) -> None:
    close = series.frame.close.astype(float).tolist()
    series.values.update({
        "_ema25": ema(close, 25), "_ema50": ema(close, 50),
        "_ema200": ema(close, 200), "_ema240": ema(close, 240),
    })


def _pnl(position: Position, exit_price: float, units: float) -> float:
    direction = 1.0 if position.side is OrderSide.BUY else -1.0
    return direction * (exit_price - position.entry_price) * units


def _metrics(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0, "profit_factor": 0.0, "net_usd": 0.0, "win_rate": 0.0}
    pnl = frame.net_usd.astype(float)
    gains = float(pnl[pnl > 0].sum())
    losses = float(-pnl[pnl < 0].sum())
    equity = pnl.cumsum()
    drawdown = equity - equity.cummax()
    return {
        "trades": int(len(frame)),
        "wins": int((pnl > 0).sum()),
        "win_rate": float((pnl > 0).mean()),
        "profit_factor": gains / losses if losses else 99.9,
        "net_usd": float(pnl.sum()),
        "mean_usd": float(pnl.mean()),
        "net_initial_r": float(frame.net_r.sum()),
        "maximum_drawdown_usd": float(-drawdown.min()),
        "average_holding_hours": float(frame.holding_hours.mean()),
    }


def simulate(
    start: str = "2020-01-01",
    end: str = "2025-11-01",
    *,
    units: float = 1000.0,
    slippage_pips_per_side: float = 0.1,
    use_dynamic_exits: bool = True,
) -> pd.DataFrame:
    bid = _frame(M5_BID)
    ask = _frame(M5_ASK)
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(M15_BID)
    m30 = aggregate(m15, 30)
    h4 = _frame(H4_BID)
    entries = RuleBasedTrendEntries()
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    position: Position | None = None
    pending: Pending | None = None
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    slip = slippage_pips_per_side * 0.0001
    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    warmup_start = start_ts - pd.Timedelta(days=400)
    bid = bid[(bid.index >= warmup_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warmup_start) & (ask.index < end_ts)]
    m15, m30, h4 = (
        frame[(frame.index >= warmup_start) & (frame.index < end_ts)]
        for frame in (m15, m30, h4)
    )
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"),
        "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])
    first = max(260, int(common.searchsorted(start_ts, side="left")))

    def close_position(timestamp: pd.Timestamp, price: float, reason: str) -> None:
        nonlocal position
        assert position is not None
        net = _pnl(position, price, units)
        results.append({
            "profile": position.profile, "side": position.side.value,
            "entry_time": position.entry_time, "exit_time": timestamp,
            "entry_price": position.entry_price, "exit_price": price,
            "net_usd": net, "net_r": net / position.initial_risk_usd,
            "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0,
            "exit_reason": reason,
        })
        last_activity_h4[position.profile] = current_h4
        position = None

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end_ts:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259:
            continue
        if (base_index - first) % 50000 == 0:
            print(f"replay {timestamp.isoformat()} ({base_index - first:,} bars)", flush=True)
        scope_name = _scope_name(series["M30"], m30_index)
        snapshots = {
            "M5": series["M5"].snapshot(base_index),
            "M15": series["M15"].snapshot(m15_index),
            "H4": series["H4"].snapshot(h4_index),
        }
        if scope_name == "M30":
            snapshots["M30"] = series["M30"].snapshot(m30_index)
        trade_cross = current_macd_cross(snapshots["M5"], trade_cross)
        compared_cross = current_macd_cross(snapshots["M15"], compared_cross)
        context = RuleBasedTrendContext(
            snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
            infer_recent_trend(snapshots["M5"]), trade_cross, compared_cross,
        )
        exit_context = ExitFamilyContext(
            snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"]
        )
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]

        if pending is not None:
            if timestamp >= pending.expiry_time:
                pending = None
            elif float(ask_bar.high) >= pending.decision.entry_price:
                fill = max(float(ask_bar.open), pending.decision.entry_price) - slip
                risk = abs(pending.decision.stop_loss - fill) * units
                position = Position(2, OrderSide.SELL, timestamp, current_h4, fill,
                                    pending.decision.stop_loss, pending.decision.take_profit, risk)
                pending = None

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

        if position is not None and use_dynamic_exits:
            executable_close = float(bid_bar.close if position.side is OrderSide.BUY else ask_bar.close)
            profit = _pnl(position, executable_close, units)
            managed = ManagedPosition(
                str(len(results) + 1), "EUR_USD", position.side,
                73834 if position.profile == 1 else 63834,
                position.entry_price, float(bid_bar.close), profit,
                position.stop_loss, position.take_profit,
                max(0, current_h4 - position.entry_h4_index),
            )
            if position.profile == 1:
                decision = up_exit.evaluate(managed, exit_context)
            else:
                decision, position.track = down_exit.evaluate(managed, exit_context, position.track)
            if decision is not None:
                if decision.close_immediately:
                    exit_price = executable_close - slip if position.side is OrderSide.BUY else executable_close + slip
                    close_position(timestamp, exit_price, decision.reason)
                else:
                    position.stop_loss = decision.stop_loss
                    position.take_profit = decision.take_profit
                    position.last_protection_reason = decision.reason

        if position is not None or pending is not None:
            continue
        quote = Quote("EUR_USD", end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        for evaluator in (entries.profile1, entries.profile2):
            decision = evaluator(context, quote)
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pending = Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4)
            else:
                fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                risk = abs(decision.stop_loss - fill) * units
                position = Position(decision.profile, decision.side, timestamp, current_h4, fill,
                                    decision.stop_loss, decision.take_profit, risk)
            break

    if position is not None:
        final_index = min(len(common) - 1, int(common.searchsorted(end_ts, side="left") - 1))
        final_bar = bid.iloc[final_index] if position.side is OrderSide.BUY else ask.iloc[final_index]
        raw = float(final_bar.close)
        current_h4, _ = _h4_indices(h4.index, common[final_index] + pd.Timedelta(minutes=5))
        close_position(common[final_index], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test")
    return pd.DataFrame(results)


def metatrader_benchmark(path: Path = MT5_TRADES) -> dict[str, Any]:
    frame = pd.read_csv(path, encoding="utf-8-sig")
    for name in ("Commission", "Swap", "Profit"):
        frame[name] = pd.to_numeric(frame[name].astype(str).str.replace(" ", "", regex=False), errors="coerce").fillna(0.0)
    exits = frame[frame.Direction.astype(str).eq("out")].copy()
    exits["net_usd"] = exits.Commission + exits.Swap + exits.Profit
    pnl = exits.net_usd
    gains, losses = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    return {
        "source": str(path), "deal_rows": int(len(frame)), "closed_trades": int(len(exits)),
        "start": str(frame.Time.iloc[0]), "end": str(frame.Time.iloc[-1]),
        "net_usd": float(pnl.sum()), "win_rate": float((pnl > 0).mean()),
        "profit_factor": gains / losses if losses else 99.9,
    }


def run_report(start: str, end: str) -> dict[str, Any]:
    trades = simulate(start, end)
    TRADES.parent.mkdir(parents=True, exist_ok=True)
    trades.to_csv(TRADES, index=False, compression="gzip")
    yearly = {}
    if not trades.empty:
        years = pd.to_datetime(trades.entry_time, utc=True).dt.year
        for year in sorted(years.unique()):
            yearly[str(year)] = _metrics(trades[years == year])
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "strategy": "legacy Profile 1/2 plus shared 73834/63834 exits",
        "broker": "OANDA",
        "instrument": "EUR_USD",
        "period": {"start": start, "end_exclusive": end},
        "data": {
            "m5_bid_sha256": sha256(M5_BID),
            "m5_ask_sha256": sha256(M5_ASK),
            "m15_bid_sha256": sha256(M15_BID),
            "h4_bid_sha256": sha256(H4_BID),
        },
        "assumptions": {
            "decision_clock": "completed M5 bar",
            "higher_timeframes": "latest completed M15/M30/native-OANDA-H4 bar",
            "execution": "OANDA bid/ask OHLC; stop-first if both barriers occur in one M5 bar",
            "units": 1000,
            "slippage_pips_per_side": 0.1,
            "financing": "not included",
            "portfolio": "one position or pending order at a time (OANDA non-hedging safety)",
        },
        "combined": _metrics(trades),
        "profile_1": _metrics(trades[trades.profile == 1]) if not trades.empty else _metrics(trades),
        "profile_2": _metrics(trades[trades.profile == 2]) if not trades.empty else _metrics(trades),
        "yearly": yearly,
        "metatrader_reference": metatrader_benchmark(),
        "verdict_scope": "economic verification, not tick/event parity",
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    download = sub.add_parser("download")
    download.add_argument("--start", default="2019-01-01T00:00:00Z")
    download.add_argument("--end", default="2025-11-01T00:00:00Z")
    run = sub.add_parser("run")
    run.add_argument("--start", default="2020-01-01")
    run.add_argument("--end", default="2025-11-01")
    args = parser.parse_args()
    if args.command == "download":
        download_m5(args.start, args.end)
    else:
        print(json.dumps(run_report(args.start, args.end), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
