"""Audit the distributional assumptions of the P5 30-M15 RSI mean test."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import kurtosis, shapiro, skew

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.timeframe_sweep import _frame


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "rsi_distribution_diagnostic.json"
)
WINDOW = 30
REFERENCE_LEVEL = 60.0
T_CRITICAL = 1.6991270265334972
NORMAL_CRITICAL = 1.6448536269514722
HAC_LAGS = (3, 5, 10, 15, 29)
RANDOM_SEED = 20260908


def _hac_se(windows: np.ndarray, maximum_lag: int) -> np.ndarray:
    means = windows.mean(axis=1)
    centered = windows - means[:, None]
    long_run_variance = np.mean(centered * centered, axis=1)
    for lag in range(1, maximum_lag + 1):
        weight = 1.0 - lag / (maximum_lag + 1.0)
        covariance = np.sum(centered[:, lag:] * centered[:, :-lag], axis=1) / WINDOW
        long_run_variance += 2.0 * weight * covariance
    return np.sqrt(np.maximum(long_run_variance, 1e-12) / WINDOW)


def _attach_windows(rungs: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray]:
    pieces: list[pd.DataFrame] = []
    window_pieces: list[np.ndarray] = []
    for name in MODERN + PRE:
        selected = rungs[rungs.panel_name == name].copy()
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz",
            usecols=["signal_time", "decision_time"],
            parse_dates=["signal_time", "decision_time"],
        ).drop_duplicates("signal_time")
        selected = selected.merge(panel, on="signal_time", how="left", validate="many_to_one")
        bid = _frame(ROOT / INSTRUMENTS[name][0] / "raw" / "m15_bid.csv.gz")
        values = np.asarray(
            [np.nan if value is None else value for value in rsi(bid.close.to_list(), 14)],
            dtype=float,
        )
        starts = bid.index.get_indexer(selected.decision_time)
        positions = starts + selected.bars.to_numpy(int) - 1
        if (starts < 0).any() or (positions < WINDOW - 1).any() or (positions >= len(values)).any():
            raise ValueError(f"{name}: invalid checkpoint alignment")
        indices = positions[:, None] + np.arange(-WINDOW + 1, 1)
        windows = values[indices]
        if np.isnan(windows).any():
            raise ValueError(f"{name}: incomplete RSI window")
        is_buy = selected.side.to_numpy() == "BUY"
        directional = np.where(is_buy[:, None], windows, 100.0 - windows)
        means = directional.mean(axis=1)
        if not np.allclose(means, selected.rsi_mean.to_numpy(float), atol=1e-10):
            raise AssertionError(f"{name}: directional RSI mean parity failed")
        selected["se_iid"] = directional.std(axis=1, ddof=1) / np.sqrt(WINDOW)
        for lag in HAC_LAGS:
            selected[f"se_hac{lag}"] = _hac_se(directional, lag)
        pieces.append(selected.drop(columns=["decision_time"]))
        window_pieces.append(directional)
        print(f"prepared {name}: {len(selected):,} windows", flush=True)
    return pd.concat(pieces, ignore_index=True), np.vstack(window_pieces)


def _acf_summary(windows: np.ndarray) -> dict[str, dict[str, float]]:
    centered = windows - windows.mean(axis=1, keepdims=True)
    result = {}
    for lag in (1, 3, 5, 10, 15):
        left, right = centered[:, :-lag], centered[:, lag:]
        denominator = np.sqrt(np.sum(left * left, axis=1) * np.sum(right * right, axis=1))
        correlation = np.divide(
            np.sum(left * right, axis=1),
            denominator,
            out=np.zeros(len(windows)),
            where=denominator > 0,
        )
        result[str(lag)] = {
            "median": float(np.median(correlation)),
            "p10": float(np.quantile(correlation, 0.10)),
            "p90": float(np.quantile(correlation, 0.90)),
        }
    rho1 = np.clip(
        np.sum(centered[:, :-1] * centered[:, 1:], axis=1)
        / np.sqrt(
            np.sum(centered[:, :-1] ** 2, axis=1)
            * np.sum(centered[:, 1:] ** 2, axis=1)
        ),
        -0.99,
        0.99,
    )
    effective_n = WINDOW * (1.0 - rho1) / (1.0 + rho1)
    result["ar1_effective_sample_size"] = {
        "median": float(np.median(effective_n)),
        "p10": float(np.quantile(effective_n, 0.10)),
        "p90": float(np.quantile(effective_n, 0.90)),
    }
    return result


def _normality_summary(windows: np.ndarray, rng: np.random.Generator) -> dict:
    count = min(5000, len(windows))
    sample = windows[rng.choice(len(windows), size=count, replace=False)]
    p_values = np.asarray([shapiro(window).pvalue for window in sample])
    return {
        "sampled_windows": count,
        "shapiro_rejection_rate_5pct": float((p_values < 0.05).mean()),
        "median_window_skew": float(np.median(skew(sample, axis=1, bias=False))),
        "median_window_excess_kurtosis": float(
            np.median(kurtosis(sample, axis=1, fisher=True, bias=False))
        ),
        "pooled_skew": float(skew(sample.ravel(), bias=False)),
        "pooled_excess_kurtosis": float(kurtosis(sample.ravel(), fisher=True, bias=False)),
    }


def _block_bootstrap_summary(windows: np.ndarray, rng: np.random.Generator) -> dict:
    count = min(2000, len(windows))
    sample = windows[rng.choice(len(windows), size=count, replace=False)]
    result = {"sampled_windows": count, "replicates": 300}
    for block in (5, 10):
        estimates = np.empty(count)
        blocks_needed = int(np.ceil(WINDOW / block))
        offsets = np.arange(block)
        for index, window in enumerate(sample):
            starts = rng.integers(0, WINDOW, size=(300, blocks_needed))
            indices = (starts[:, :, None] + offsets) % WINDOW
            draws = window[indices.reshape(300, -1)[:, :WINDOW]]
            estimates[index] = draws.mean(axis=1).std(ddof=1)
        result[f"circular_block_{block}_se"] = {
            "median": float(np.median(estimates)),
            "p10": float(np.quantile(estimates, 0.10)),
            "p90": float(np.quantile(estimates, 0.90)),
        }
    return result


def _period_summaries(frame: pd.DataFrame, column: str) -> dict[str, dict]:
    periods = {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }
    return {name: metrics(group, column) for name, group in periods.items()}


def main() -> None:
    rng = np.random.default_rng(RANDOM_SEED)
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    rungs, windows = _attach_windows(rungs)

    estimators = {"iid_student": (rungs.se_iid, T_CRITICAL)}
    for lag in HAC_LAGS:
        estimators[f"hac{lag}_student"] = (rungs[f"se_hac{lag}"], T_CRITICAL)
    estimators["hac3_normal"] = (rungs.se_hac3, NORMAL_CRITICAL)
    exit_results = {}
    for name, (standard_error, critical) in estimators.items():
        flag = rungs.rsi_mean + critical * standard_error < REFERENCE_LEVEL
        output = replay(rungs, trades, flag, name)
        exit_results[name] = {
            "rejection_rate_at_checkpoints": float(flag.mean()),
            "exited_trades": int(rungs.loc[flag, "trade_id"].nunique()),
            "decision_agreement_with_hac3_student": float(
                (flag == (rungs.rsi_rejected == 1)).mean()
            ),
            "performance": _period_summaries(output, f"pnl_{name}_cost"),
        }

    standard_errors = {
        "iid": {
            "median": float(rungs.se_iid.median()),
            "p10": float(rungs.se_iid.quantile(0.10)),
            "p90": float(rungs.se_iid.quantile(0.90)),
        }
    }
    for lag in HAC_LAGS:
        series = rungs[f"se_hac{lag}"]
        standard_errors[f"hac{lag}"] = {
            "median": float(series.median()),
            "p10": float(series.quantile(0.10)),
            "p90": float(series.quantile(0.90)),
        }

    current_parity_mismatches = int(
        (
            (rungs.rsi_mean + T_CRITICAL * rungs.se_hac3 < REFERENCE_LEVEL)
            != (rungs.rsi_rejected == 1)
        ).sum()
    )
    if current_parity_mismatches:
        raise AssertionError(f"current HAC3 policy parity failed: {current_parity_mismatches}")

    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "question": "Do the distributional assumptions of the 30-M15 RSI mean test hold?",
        "assumptions_audited": [
            "approximately normal sampling distribution at n=30",
            "weak local stationarity",
            "serial dependence sufficiently represented by Bartlett HAC lag 3",
            "Student-t critical value remains meaningful with a HAC standard error",
        ],
        "checkpoint_windows": int(len(windows)),
        "current_policy_parity_mismatches": current_parity_mismatches,
        "normality": _normality_summary(windows, rng),
        "serial_dependence": _acf_summary(windows),
        "standard_errors": standard_errors,
        "block_bootstrap": _block_bootstrap_summary(windows, rng),
        "estimator_sensitivity": exit_results,
        "limitations": [
            "Checkpoint windows overlap heavily and are selected after favorable price movement.",
            "Shapiro tests diagnose window shape but themselves assume independent observations.",
            "A block bootstrap with 30 observations cannot identify very long memory or regime shifts.",
            "The historical process has no observable fixed population mean, so exact Type-I error cannot be measured directly.",
        ],
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("normality", report["normality"])
    print("dependence", report["serial_dependence"])
    print("standard errors", standard_errors)
    print("block bootstrap", report["block_bootstrap"])
    for name, value in exit_results.items():
        recent = value["performance"]["recent_2021_2026"]
        pre = value["performance"]["pre2015_holdout"]
        print(
            f"{name}: reject={value['rejection_rate_at_checkpoints']:.1%} "
            f"agree={value['decision_agreement_with_hac3_student']:.1%}; "
            f"recent PF={recent['pf']:.3f} net={recent['net']:+.1f}; "
            f"pre PF={pre['pf']:.3f} net={pre['net']:+.1f}"
        )
    print(f"saved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
