"""Step 2: per-bar P1/P2 signal cache for every candidate pair.

For each pair this replays the production entry engine bar by bar and stores a
compact record of (a) the production decision, (b) the same decision with the
H4 DI[-2] gate removed, and (c) the DI sign itself.  The cache lets later steps
test gate substitutions without re-running the expensive snapshot loop.

Fidelity contract:
    The cloned decision functions are byte-for-byte equivalent to
    `RuleBasedTrendEntries.profile1/profile2` except for the named DI term.
    `verify_parity()` checks this against the production engine on real bars.

Run:
    python3 -m research.oanda_rule_based.cross_pair_signals EUR_USD
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quantbrain.domain import OrderSide, Quote  # noqa: E402
from quantbrain.strategies.rule_based_trend import (  # noqa: E402
    MacdCross,
    RuleBasedEntryDecision,
    RuleBasedTrendConfig,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    RuleBasedTrendEntries as _Entries,
    TrendDirection,
    _candle,
    _identify_entry,
    _identify_market_trend,
    _scope_allowed,
    _trend,
    _value,
    current_macd_cross,
    infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend import EntryOrderType  # noqa: E402
from research.oanda_rule_based.backtest import (  # noqa: E402
    HistoricalSnapshots,
    _h4_indices,
    _latest_closed,
    _prepare_scope,
    _scope_name,
)
from research.oanda_rule_based.cross_pair_common import (  # noqa: E402
    PAIRS,
    load_h4,
    load_m15,
    load_m5_bid,
)

CACHE = ROOT / "artifacts/oanda_rule_based/cross_pair_gate/signals"
DECISION_FIELDS = ("entry", "stop", "tp")


def _aggregate(source: pd.DataFrame, minutes: int) -> pd.DataFrame:
    rule = f"{minutes}min"
    values = source.resample(rule, origin="start_day", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    counts = source.close.resample(rule, origin="start_day", label="left", closed="left").count()
    return values[counts == minutes // 15].dropna()


def profile1_clone(
    context: RuleBasedTrendContext,
    quote: Quote,
    cfg: RuleBasedTrendConfig,
    *,
    entry_side: OrderSide | None,
    require_di: bool,
) -> RuleBasedEntryDecision | None:
    if not quote.tradeable or not _scope_allowed(context.scope):
        return None
    trend = context.trend
    plus = _value(trend, "adx_plus_di", -2)
    minus = _value(trend, "adx_minus_di", -2)
    momentum = _trend(trend, "histogram_trend", 0) is TrendDirection.UPWARD or all(
        _value(trend, "macd", offset) > _value(trend, "macd_signal", offset) for offset in (-1, -2, -3)
    )
    ema50 = _value(trend, "ema_50", -1)
    lwa240 = _value(trend, "lwa_240", -1)
    above_regime = (
        ema50 >= lwa240
        and minus > cfg.profile1_above_regime_minus_di_min
        and (
            (
                _value(trend, "macd", -1) > 0
                and _trend(trend, "ema_50_trend", 0) is TrendDirection.UPWARD
                and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
            )
            or (
                _trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD
                and _trend(trend, "adx_plus_di_trend", 0) is TrendDirection.UPWARD
                and _value(trend, "macd_histogram", -2) > 0
                and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
            )
        )
    )
    candle_3_low = _candle(trend, 3)["l"]
    below_regime = (
        ema50 < lwa240
        and _value(trend, "rsi", -2) < cfg.profile1_below_regime_rsi_max
        and (quote.ask - candle_3_low) / _value(trend, "atr", -2) <= cfg.profile1_below_regime_distance_atr_max
        and (
            _trend(trend, "ema_100_trend", 0) is TrendDirection.UPWARD
            or (
                _trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD
                and _value(trend, "ema_100", -2) < _value(trend, "lwa_240", -2)
                and _value(trend, "macd_histogram", -2) > 0
                and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
                and _value(trend, "rsi", -2) < cfg.profile1_below_regime_rsi_max
            )
        )
    )
    non_equal_guards = quote.ask != _value(trend, "sma_25", -1) and ema50 != lwa240
    if not (momentum and (above_regime or below_regime) and non_equal_guards):
        return None
    if require_di and not (plus > minus):
        return None
    if entry_side is None:
        entry_side = _identify_entry(context)
    if entry_side is not OrderSide.BUY:
        return None
    if not cfg.profile1_rsi_min <= _value(context.trend, "rsi", -1) <= cfg.profile1_rsi_max:
        return None
    atr_value = _value(context.trend, "atr", -1)
    stop_distance = max(atr_value * cfg.stop_atr_multiple, cfg.profile1_minimum_stop_distance)
    return RuleBasedEntryDecision(
        profile=1,
        strategy_id="rule_profile_1_uptrend",
        side=OrderSide.BUY,
        order_type=EntryOrderType.MARKET,
        entry_price=quote.ask,
        stop_loss=quote.ask - stop_distance,
        take_profit=quote.ask + cfg.profile1_target_price_distance,
        legacy_magic=73834,
        exit_magic_prefix=73834,
        expiration_minutes=cfg.market_expiration_minutes,
        reason="Profile 1 coarse H4 trend and M5/M15 uptrend entry matched",
    )


def profile2_clone(
    context: RuleBasedTrendContext,
    quote: Quote,
    cfg: RuleBasedTrendConfig,
    *,
    entry_side: OrderSide | None,
    require_di: bool,
) -> RuleBasedEntryDecision | None:
    if not quote.tradeable or not _scope_allowed(context.scope):
        return None
    trend = context.trend
    plus = _value(trend, "adx_plus_di", -2)
    minus = _value(trend, "adx_minus_di", -2)
    momentum = _trend(trend, "histogram_trend", 0) is TrendDirection.DOWNWARD or (
        _value(trend, "macd", -1) < _value(trend, "macd_signal", -1)
        and _value(trend, "macd", -2) < _value(trend, "macd_signal", -2)
        and _value(trend, "rsi", -1) > cfg.profile2_momentum_rsi_min
        and _trend(trend, "macd_trend", 0) is TrendDirection.DOWNWARD
        and quote.bid < _value(trend, "lwa_240", -1)
    )
    ema50 = _value(trend, "ema_50", -1)
    lwa240 = _value(trend, "lwa_240", -1)
    if cfg.profile2_require_below_ema200 and quote.bid >= _value(trend, "ema_200", -1):
        return None
    filter_match = (
        (
            ema50 > lwa240
            and _value(trend, "adx_plus_di", -1) > cfg.profile2_up_regime_plus_di_min
            and _trend(trend, "ibb_lower_trend", 1) is not TrendDirection.DOWNWARD
        )
        or (ema50 < lwa240 and minus - plus <= cfg.profile2_down_regime_di_spread_max)
    )
    during_downtrend = ema50 < lwa240 and (
        _trend(trend, "sma_25_trend", 0) is TrendDirection.DOWNWARD
        or _value(trend, "macd_signal", -2) < _value(trend, "atr", -2) * cfg.profile2_signal_atr_ratio
        or quote.bid > lwa240
    )
    during_uptrend_pullback = ema50 > lwa240 and (
        (
            _trend(trend, "ema_100_trend", 0) is TrendDirection.UPWARD
            and _value(trend, "ema_100", -2) > _value(trend, "lwa_240", -2)
            and _trend(trend, "macd_trend", 0) is TrendDirection.DOWNWARD
            and _value(trend, "macd_histogram", -2) < 0
            and _value(trend, "rsi", -2) > cfg.profile2_pullback_rsi_min
        )
        or (
            _trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD
            and _value(trend, "rsi", -2) > cfg.profile2_weak_pullback_rsi_min
        )
    )
    if not (momentum and filter_match and (during_downtrend or during_uptrend_pullback)):
        return None
    if require_di and not (plus < minus):
        return None
    if _identify_market_trend(context.trend) == "Potential uptrend":
        return None
    if entry_side is None:
        entry_side = _identify_entry(context)
    if entry_side is not OrderSide.SELL:
        return None
    if not (
        cfg.profile2_compared_rsi_min <= _value(context.compared, "rsi", -1) <= 100
        and cfg.profile2_scope_rsi_min <= _value(context.scope, "rsi", -1) <= 100
        and cfg.profile2_trend_rsi_min <= _value(context.trend, "rsi", -1) <= cfg.profile2_trend_rsi_max
    ):
        return None
    atr_value = _value(trend, "atr", -1)
    if (
        _value(trend, "ema_200", -1) - atr_value * cfg.profile2_ema_zone_atr
        <= quote.bid
        <= _value(trend, "ema_200", -1) + atr_value * cfg.profile2_ema_zone_atr
        and _value(trend, "ema_100", -1) > _value(trend, "lwa_240", -1)
    ):
        order_type, entry, expiration = EntryOrderType.LIMIT, quote.bid + atr_value * cfg.profile2_far_limit_atr, cfg.limit_expiration_minutes
    elif (
        _trend(trend, "ibb_middle_trend", 1) is TrendDirection.UPWARD
        and _value(trend, "ema_50", -1) > _value(trend, "lwa_240", -1)
        and _value(trend, "adx_main", -2) < cfg.profile2_limit_adx_max
    ):
        order_type, entry, expiration = EntryOrderType.LIMIT, quote.bid + atr_value * cfg.profile2_near_limit_atr, cfg.limit_expiration_minutes
    else:
        order_type, entry, expiration = EntryOrderType.MARKET, quote.bid, cfg.market_expiration_minutes
    return RuleBasedEntryDecision(
        profile=2,
        strategy_id="rule_profile_2_downtrend",
        side=OrderSide.SELL,
        order_type=order_type,
        entry_price=entry,
        stop_loss=entry + atr_value * cfg.stop_atr_multiple,
        take_profit=entry - cfg.profile2_target_price_distance,
        legacy_magic=63834,
        exit_magic_prefix=63834,
        expiration_minutes=expiration,
        reason="Profile 2 coarse H4 trend and M5/M15 downtrend entry matched",
    )


def _pack(decisions: list[RuleBasedEntryDecision | None], n: int, fields: tuple[str, ...]) -> dict[str, np.ndarray]:
    """Pack decisions into per-bar arrays. code: 0 none, 1 market, 2 limit."""
    code = np.zeros(n, dtype=np.int8)
    out = {name: np.full(n, np.nan, dtype=np.float64) for name in fields}
    for i, dec in enumerate(decisions):
        if dec is None:
            continue
        code[i] = 2 if dec.order_type is EntryOrderType.LIMIT else 1
        out["entry"][i] = dec.entry_price
        out["stop"][i] = dec.stop_loss
        out["tp"][i] = dec.take_profit
        if "exp" in out:
            out["exp"][i] = dec.expiration_minutes
    return {"code": code, **out}


def build_window(
    symbol: str,
    start: str,
    end: str,
    *,
    warmup_days: int = 420,
    cache: bool = True,
    verbose: bool = True,
) -> dict[str, np.ndarray]:
    """Replay one pair over [start, end) and return compact per-bar signal arrays."""
    tag = f"{symbol}_{start}_{end}"
    path = CACHE / f"{tag}.npz"
    if cache and path.exists():
        with np.load(path) as handle:
            if verbose:
                print(f"cache hit {path.name}", flush=True)
            return {k: handle[k] for k in handle.files}

    t0 = time.time()
    from research.oanda_rule_based.cross_pair_common import load_m5_ask

    bid = load_m5_bid(symbol)[["open", "high", "low", "close", "volume"]]
    ask = load_m5_ask(symbol)[["open", "high", "low", "close", "volume"]]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = load_m15(symbol)
    m30 = _aggregate(m15, 30)
    h4 = load_h4(symbol, m15)

    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    warm_start = start_ts - pd.Timedelta(days=warmup_days)
    bid = bid[(bid.index >= warm_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warm_start) & (ask.index < end_ts)]

    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15[(m15.index >= warm_start) & (m15.index < end_ts)], "M15"),
        "M30": HistoricalSnapshots(m30[(m30.index >= warm_start) & (m30.index < end_ts)], "M30"),
        "H4": HistoricalSnapshots(h4[(h4.index >= warm_start) & (h4.index < end_ts)], "H4"),
    }
    _prepare_scope(series["M30"])
    first = max(260, int(bid.index.searchsorted(start_ts, side="left")))

    cfg = RuleBasedTrendConfig()
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    n = len(bid)
    bid_c = bid.close.to_numpy(dtype=float)
    ask_c = ask.close.to_numpy(dtype=float)
    h4_index = series["H4"].frame.index
    h4_pdi = series["H4"].values["adx_plus_di"]
    h4_mdi = series["H4"].values["adx_minus_di"]

    prod1: list[RuleBasedEntryDecision | None] = [None] * n
    prod2: list[RuleBasedEntryDecision | None] = [None] * n
    nodi1: list[RuleBasedEntryDecision | None] = [None] * n
    nodi2: list[RuleBasedEntryDecision | None] = [None] * n
    di_sign = np.zeros(n, dtype=np.int8)
    valid = np.zeros(n, dtype=bool)

    m15_index, m30_index = series["M15"].frame.index, series["M30"].frame.index
    for bi in range(first, n):
        ts = bid.index[bi]
        eob = ts + pd.Timedelta(minutes=5)
        m15_i = _latest_closed(m15_index, eob, 15)
        m30_i = _latest_closed(m30_index, eob, 30)
        cur_h4, h4_i = _h4_indices(h4_index, eob)
        if min(m15_i, m30_i, h4_i) < 259:
            continue
        scope_name = _scope_name(series["M30"], m30_i)
        sm5 = series["M5"].snapshot(bi)
        sm15 = series["M15"].snapshot(m15_i)
        sh4 = series["H4"].snapshot(h4_i)
        sscope = series["M30"].snapshot(m30_i) if scope_name == "M30" else sh4
        trade_cross = current_macd_cross(sm5, trade_cross)
        compared_cross = current_macd_cross(sm15, compared_cross)
        ctx = RuleBasedTrendContext(sm5, sm15, sscope, sh4, infer_recent_trend(sm5), trade_cross, compared_cross)
        q = Quote(symbol, eob.isoformat(), float(bid_c[bi]), float(ask_c[bi]))
        side = _identify_entry(ctx)
        valid[bi] = True
        diff = float(h4_pdi[h4_i - 1]) - float(h4_mdi[h4_i - 1])
        di_sign[bi] = 1 if diff > 0 else (-1 if diff < 0 else 0)
        prod1[bi] = profile1_clone(ctx, q, cfg, entry_side=side, require_di=True)
        prod2[bi] = profile2_clone(ctx, q, cfg, entry_side=side, require_di=True)
        nodi1[bi] = profile1_clone(ctx, q, cfg, entry_side=side, require_di=False)
        nodi2[bi] = profile2_clone(ctx, q, cfg, entry_side=side, require_di=False)

    arrays: dict[str, np.ndarray] = {
        "ts": bid.index.to_numpy(dtype="datetime64[ns]"),
        "valid": valid.astype(np.int8),
        "di_sign": di_sign,
    }
    for prefix, first_list, second_list, fields in (
        ("p1", prod1, nodi1, DECISION_FIELDS),
        ("p2", prod2, nodi2, DECISION_FIELDS + ("exp",)),
        ("nd1", nodi1, nodi1, DECISION_FIELDS),
        ("nd2", nodi2, nodi2, DECISION_FIELDS + ("exp",)),
    ):
        packed = _pack(first_list, n, fields)
        for name, values in packed.items():
            arrays[f"{prefix}_{name}"] = values

    if cache:
        CACHE.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, **arrays)
    if verbose:
        print(
            f"built {symbol} {start}->{end}: {n:,} bars, "
            f"P1 {int((arrays['p1_code'] > 0).sum())}, P2 {int((arrays['p2_code'] > 0).sum())}, "
            f"noDI P1 {int((arrays['nd1_code'] > 0).sum())}, noDI P2 {int((arrays['nd2_code'] > 0).sum())} "
            f"in {time.time() - t0:.0f}s",
            flush=True,
        )
    return arrays


def verify_parity(symbol: str = "EUR_USD", start: str = "2021-01-01", end: str = "2021-02-01", sample: int = 4000) -> dict:
    """Confirm the clones reproduce the production engine when the DI gate passes."""
    bid = load_m5_bid(symbol)[["open", "high", "low", "close", "volume"]]
    from research.oanda_rule_based.cross_pair_common import load_m5_ask

    ask = load_m5_ask(symbol)[["open", "high", "low", "close", "volume"]]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15, h4 = load_m15(symbol), load_h4(symbol)
    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    warm = start_ts - pd.Timedelta(days=420)
    bid = bid[(bid.index >= warm) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warm) & (ask.index < end_ts)]
    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15[(m15.index >= warm) & (m15.index < end_ts)], "M15"),
        "M30": HistoricalSnapshots(_aggregate(m15, 30)[lambda d: (d.index >= warm) & (d.index < end_ts)], "M30"),
        "H4": HistoricalSnapshots(h4[(h4.index >= warm) & (h4.index < end_ts)], "H4"),
    }
    _prepare_scope(series["M30"])
    cfg = RuleBasedTrendConfig()
    entries = _Entries(cfg)
    tc = cc = MacdCross.UNCERTAIN
    checked = mismatch = fired = 0
    h4_index = series["H4"].frame.index
    first = max(260, int(bid.index.searchsorted(start_ts, side="left")))
    for bi in range(first, len(bid)):
        ts = bid.index[bi]
        eob = ts + pd.Timedelta(minutes=5)
        m15_i = _latest_closed(series["M15"].frame.index, eob, 15)
        m30_i = _latest_closed(series["M30"].frame.index, eob, 30)
        _, h4_i = _h4_indices(h4_index, eob)
        if min(m15_i, m30_i, h4_i) < 259:
            continue
        sc = _scope_name(series["M30"], m30_i)
        sm5 = series["M5"].snapshot(bi)
        sm15 = series["M15"].snapshot(m15_i)
        sh4 = series["H4"].snapshot(h4_i)
        sscope = series["M30"].snapshot(m30_i) if sc == "M30" else sh4
        tc = current_macd_cross(sm5, tc)
        cc = current_macd_cross(sm15, cc)
        ctx = RuleBasedTrendContext(sm5, sm15, sscope, sh4, infer_recent_trend(sm5), tc, cc)
        q = Quote(symbol, eob.isoformat(), float(bid.close.iloc[bi]), float(ask.close.iloc[bi]))
        side = _identify_entry(ctx)
        for prod, clone in (
            (entries.profile1, profile1_clone),
            (entries.profile2, profile2_clone),
        ):
            a = prod(ctx, q)
            b = clone(ctx, q, cfg, entry_side=side, require_di=True)
            checked += 1
            if (a is None) != (b is None):
                mismatch += 1
                continue
            if a is None:
                continue
            fired += 1
            if (
                abs(a.entry_price - b.entry_price) > 1e-9
                or abs(a.stop_loss - b.stop_loss) > 1e-9
                or abs(a.take_profit - b.take_profit) > 1e-9
                or a.order_type is not b.order_type
                or a.expiration_minutes != b.expiration_minutes
            ):
                mismatch += 1
    return {"checked": checked, "mismatch": mismatch, "fired": fired}


def main() -> None:
    symbols = sys.argv[1:] or list(PAIRS)
    for symbol in symbols:
        if not PAIRS[symbol]["m5_dirs"]:
            print(f"skip {symbol}: no M5 history", flush=True)
            continue
        build_window(symbol, "2015-04-01", "2026-09-04")


if __name__ == "__main__":
    main()
