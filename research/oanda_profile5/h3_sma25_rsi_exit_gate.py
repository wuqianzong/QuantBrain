"""Test an H3 SMA25 structure gate on Profile 5's RSI checkpoint exit.

At a newly crossed +0.5 entry-ATR rung, run the existing latest-30 M15 RSI
test only in either of two H3 zones:

* BUY: executable price below H3 SMA25, or >= SMA25 + 2 current H3 ATR.
* SELL: executable price above H3 SMA25, or <= SMA25 - 2 current H3 ATR.

The strict checkpoint interpretation consumes a rung when the gate is closed;
the next evaluation opportunity is the next newly crossed +0.5 ATR rung.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.market.indicators import atr, sma
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.timeframe_sweep import _frame


ROOT = Path(__file__).resolve().parents[2]
REPORT = PANEL.parent / "reports" / "h3_sma25_rsi_exit_gate.json"
SMA_PERIOD = 25
EXTENSION_ATR = 2.0


def _attach_structure_gate(rungs: pd.DataFrame) -> pd.DataFrame:
    pieces: list[pd.DataFrame] = []
    for name in MODERN + PRE:
        selected = rungs[rungs.panel_name == name].copy()
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz",
            usecols=["signal_time", "decision_time"],
            parse_dates=["signal_time", "decision_time"],
        ).drop_duplicates("signal_time")
        selected = selected.merge(panel, on="signal_time", how="left", validate="many_to_one")

        source = ROOT / INSTRUMENTS[name][0] / "raw"
        bid = _frame(source / "m15_bid.csv.gz")
        ask = _frame(source / "m15_ask.csv.gz")
        common = bid.index.intersection(ask.index)
        bid, ask = bid.loc[common], ask.loc[common]
        h3 = pd.read_csv(
            PANEL / f"h3_bid_{name}.csv.gz", index_col=0, parse_dates=True
        )
        h3.index = pd.DatetimeIndex(h3.index)
        if h3.index.tz is None:
            h3.index = h3.index.tz_localize("UTC")
        else:
            h3.index = h3.index.tz_convert("UTC")

        entry_position = common.get_indexer(selected.decision_time)
        if (entry_position < 0).any():
            raise ValueError(f"{name}: one or more entries are absent from M15 data")
        rung_position = entry_position + selected.bars.to_numpy(int) - 1
        if (rung_position >= len(common)).any():
            raise ValueError(f"{name}: one or more rungs extend beyond M15 data")

        # A bar stamped T is complete at T + duration. At an M15 close, the
        # newest usable H3 bar starts no later than close_time - 180 minutes.
        rung_close_time = common[rung_position] + pd.Timedelta(minutes=15)
        h3_position = h3.index.searchsorted(
            rung_close_time - pd.Timedelta(minutes=180), side="right"
        ) - 1
        h3_close = h3.close.astype(float).tolist()
        h3_sma = np.array([np.nan if value is None else value for value in sma(h3_close, SMA_PERIOD)], dtype=float)
        h3_atr = np.array(
            [
                np.nan if value is None else value
                for value in atr(
                    h3.high.astype(float).tolist(),
                    h3.low.astype(float).tolist(),
                    h3_close,
                    14,
                )
            ],
            dtype=float,
        )
        if (h3_position < SMA_PERIOD - 1).any():
            raise ValueError(f"{name}: insufficient H3 warmup")

        is_buy = selected.side.to_numpy() == "BUY"
        executable = np.where(
            is_buy,
            bid.close.to_numpy(float)[rung_position],
            ask.close.to_numpy(float)[rung_position],
        )
        mean = h3_sma[h3_position]
        current_atr = h3_atr[h3_position]
        if np.isnan(mean).any() or np.isnan(current_atr).any():
            raise ValueError(f"{name}: non-finite H3 SMA25/ATR at a rung")

        weak_side = np.where(is_buy, executable < mean, executable > mean)
        extension_side = np.where(
            is_buy,
            executable >= mean + EXTENSION_ATR * current_atr,
            executable <= mean - EXTENSION_ATR * current_atr,
        )
        selected["rung_time"] = common[rung_position]
        selected["executable_close"] = executable
        selected["h3_sma25"] = mean
        selected["h3_atr_current"] = current_atr
        selected["directional_sma_distance_atr"] = np.where(
            is_buy, executable - mean, mean - executable
        ) / current_atr
        selected["weak_side_gate"] = weak_side
        selected["extension_gate"] = extension_side
        selected["structure_gate"] = weak_side | extension_side
        pieces.append(selected.drop(columns=["decision_time"]))
        print(
            f"{name}: {len(selected):,} rungs; structure gate open {selected.structure_gate.mean():.1%}",
            flush=True,
        )
    return pd.concat(pieces, ignore_index=True)


def _periods(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }


def _summary(frame: pd.DataFrame, column: str) -> dict[str, object]:
    result: dict[str, object] = {
        name: metrics(group, column) for name, group in _periods(frame).items()
    }
    result["by_panel"] = {
        name: metrics(group, column) for name, group in frame.groupby("panel_name")
    }
    return result


def _paired(compared: pd.DataFrame, baseline: pd.DataFrame, compared_column: str) -> dict[str, object]:
    joined = baseline[["trade_id", "era", "year", "pnl_baseline_cost"]].merge(
        compared[["trade_id", compared_column]], on="trade_id", validate="one_to_one"
    )
    output: dict[str, object] = {}
    for name, group in _periods(joined).items():
        difference = group[compared_column].to_numpy(float) - group.pnl_baseline_cost.to_numpy(float)
        sd = float(difference.std(ddof=1))
        output[name] = {
            "trades": int(len(difference)),
            "changed_trades": int((np.abs(difference) > 1e-12).sum()),
            "net_atr": float(difference.sum()),
            "mean_atr": float(difference.mean()),
            "t_statistic": float(difference.mean() / sd * math.sqrt(len(difference))) if sd else 0.0,
        }
    return output


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    rungs = _attach_structure_gate(rungs)
    rejection = rungs.rsi_rejected == 1
    flags = {
        "baseline": rejection,
        "sma25_combined_gate": rejection & rungs.structure_gate,
        "below_or_above_sma25_only": rejection & rungs.weak_side_gate,
        "two_atr_extension_only": rejection & rungs.extension_gate,
    }
    outputs: dict[str, pd.DataFrame] = {}
    policies: dict[str, object] = {}
    for name, flag in flags.items():
        output = replay(rungs, trades, flag, name)
        output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
        outputs[name] = output
        first_exit = (
            rungs.assign(exit_flag=flag)
            .loc[lambda frame: frame.exit_flag]
            .sort_values(["trade_id", "rung"])
            .drop_duplicates("trade_id")
        )
        column = f"pnl_{name}_cost"
        policies[name] = {
            "summaries": _summary(output, column),
            "exited_trades": int(first_exit.trade_id.nunique()),
            "exit_rate": float(first_exit.trade_id.nunique() / len(trades)),
            "mean_exit_checkpoint_atr": float(first_exit.progress.mean()) if len(first_exit) else None,
        }

    baseline = outputs["baseline"]
    for name in flags:
        if name != "baseline":
            policies[name]["paired_vs_baseline"] = _paired(
                outputs[name], baseline, f"pnl_{name}_cost"
            )

    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "entry": "frozen Profile 5 H3 Bollinger breakout",
            "stop": "1.5 entry-H3 ATR",
            "checkpoint": "new +0.5 entry-H3 ATR rung",
            "sample_test": "latest 30 M15 directional RSI(14), HAC/Student upper bound below 60",
            "structure_data": "latest completed H3 bid SMA25 and current H3 ATR",
            "combined_gate": "BUY price < SMA25 or price >= SMA25 + 2 ATR; SELL mirrored",
            "timing": "strict checkpoint: a closed gate consumes that rung; reconsider at the next new rung",
            "execution": "bid close for BUY, ask close for SELL; stop has same-bar priority",
            "costs": "existing spread plus frozen per-trade slippage/financing proxy",
        },
        "gate_diagnostics": {
            "rung_records": int(len(rungs)),
            "weak_side_rate": float(rungs.weak_side_gate.mean()),
            "extension_rate": float(rungs.extension_gate.mean()),
            "combined_rate": float(rungs.structure_gate.mean()),
            "rsi_rejection_rate": float(rejection.mean()),
            "rejected_and_gate_open": int((rejection & rungs.structure_gate).sum()),
        },
        "policies": policies,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, policy in policies.items():
        print(f"\n{name}")
        for period in ("development_2015_2020", "recent_2021_2026", "modern_2015_2026", "pre2015_holdout"):
            value = policy["summaries"][period]
            print(
                f"  {period}: n={value['trades']} PF={value['pf']:.3f} "
                f"mean={value['mean']:+.3f} net={value['net']:+.1f} DD={value['max_dd']:.1f}"
            )
    print(f"\nsaved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
