"""Sequential monitoring of live P1/P2 trades against their validated backtest.

A strategy is promoted because its frozen backtest showed an edge. Each closed
live trade is a new sample from that process, measured in R (profit divided by
the initial stop distance). These tests do not try to prove the edge again; they
ask whether live samples still look like the reference and escalate when they
materially do not. Every threshold is calibrated by bootstrapping the reference
itself, so a false alarm rate is stated rather than assumed.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np


REFERENCE_SCHEMA_VERSION = 1
HORIZON_TRADES = 200
WATCH_FALSE_ALARM = 0.25
DRIFT_FALSE_ALARM = 0.05
PERCENTILE_WATCH = 0.05
PERCENTILE_DRIFT = 0.01
CALIBRATION_PATHS = 20_000
PERCENTILE_PATHS = 10_000
DETECTION_PATHS = 4_000
DETECTION_CAP = 2_000
SEVERE_MEAN_R = -0.5
POOLED_KEY = "ALL"
STATUS_RANK = {"NO_DATA": 0, "OK": 0, "WATCH": 1, "DRIFT": 2}


@dataclass(frozen=True)
class DriftReference:
    key: str
    returns: tuple[float, ...]
    mean: float
    sd: float
    win_rate: float
    average_win: float
    average_loss: float
    cusum_allowance: float
    cusum_watch: float
    cusum_drift: float
    streak_watch: int
    streak_drift: int
    median_detection_trades: float | None
    median_detection_severe_trades: float | None

    @classmethod
    def calibrate(cls, key: str, returns: Sequence[float], seed: int = 20260930) -> "DriftReference":
        r = np.asarray(returns, dtype=float)
        if r.size < 30:
            raise ValueError(f"{key} reference needs at least 30 trades")
        mean = float(r.mean())
        if mean <= 0:
            raise ValueError(f"{key} reference has no positive edge to monitor")
        rng = np.random.default_rng(seed)
        allowance = mean / 2
        paths = rng.choice(r, size=(CALIBRATION_PATHS, HORIZON_TRADES))
        score = np.zeros(CALIBRATION_PATHS)
        peak = np.zeros(CALIBRATION_PATHS)
        run = np.zeros(CALIBRATION_PATHS, dtype=int)
        longest = np.zeros(CALIBRATION_PATHS, dtype=int)
        for column in paths.T:
            score = np.maximum(0.0, score + allowance - column)
            peak = np.maximum(peak, score)
            run = np.where(column <= 0, run + 1, 0)
            longest = np.maximum(longest, run)
        cusum_watch = float(np.quantile(peak, 1 - WATCH_FALSE_ALARM))
        cusum_drift = float(np.quantile(peak, 1 - DRIFT_FALSE_ALARM))
        return cls(
            key=key,
            returns=tuple(float(item) for item in r),
            mean=mean,
            sd=float(r.std(ddof=1)),
            win_rate=float((r > 0).mean()),
            average_win=float(r[r > 0].mean()),
            average_loss=float(r[r <= 0].mean()),
            cusum_allowance=allowance,
            cusum_watch=cusum_watch,
            cusum_drift=cusum_drift,
            streak_watch=_streak_threshold(longest, WATCH_FALSE_ALARM),
            streak_drift=_streak_threshold(longest, DRIFT_FALSE_ALARM),
            median_detection_trades=_median_detection(r - mean, allowance, cusum_drift, rng),
            median_detection_severe_trades=_median_detection(
                r - mean + SEVERE_MEAN_R, allowance, cusum_drift, rng
            ),
        )

    def evaluate(self, samples: Sequence[float]) -> dict[str, Any]:
        x = np.asarray(samples, dtype=float)
        n = int(x.size)
        reference = {
            "trades": len(self.returns),
            "win_rate": round(self.win_rate, 4),
            "mean_r": round(self.mean, 4),
            "average_win_r": round(self.average_win, 4),
            "average_loss_r": round(self.average_loss, 4),
        }
        if n == 0:
            return {
                "key": self.key,
                "status": "NO_DATA",
                "trades": 0,
                "live": None,
                "reference": reference,
                "tests": [],
                "median_detection_trades": self.median_detection_trades,
                "median_detection_severe_trades": self.median_detection_severe_trades,
            }
        score = 0.0
        peak = 0.0
        for value in x:
            score = max(0.0, score + self.cusum_allowance - float(value))
            peak = max(peak, score)
        streak = 0
        for value in x[::-1]:
            if value > 0:
                break
            streak += 1
        rng = np.random.default_rng(1_000_003 + n)
        simulated = rng.choice(np.asarray(self.returns), size=(PERCENTILE_PATHS, n)).sum(axis=1)
        percentile = float((simulated <= x.sum()).mean())
        tests = [
            {
                "name": "Edge decay (CUSUM)",
                "value": round(score, 3),
                "watch": round(self.cusum_watch, 3),
                "drift": round(self.cusum_drift, 3),
                "status": _level(score >= self.cusum_drift, score >= self.cusum_watch),
                "detail": (
                    f"Accumulated shortfall versus the backtest mean ({self.mean:+.2f}R per trade, "
                    f"allowing {self.cusum_allowance:.2f}R of noise). Peak so far {peak:.2f}."
                ),
            },
            {
                "name": "Cumulative R percentile",
                "value": round(percentile, 4),
                "watch": PERCENTILE_WATCH,
                "drift": PERCENTILE_DRIFT,
                "status": _level(percentile <= PERCENTILE_DRIFT, percentile <= PERCENTILE_WATCH),
                "detail": (
                    f"Live total {x.sum():+.2f}R over {n} trade{'s' if n != 1 else ''} beats "
                    f"{percentile:.0%} of simulated backtest runs of the same length."
                ),
            },
            {
                "name": "Current losing streak",
                "value": streak,
                "watch": self.streak_watch,
                "drift": self.streak_drift,
                "status": _level(streak >= self.streak_drift, streak >= self.streak_watch),
                "detail": (
                    f"{streak} consecutive loss{'es' if streak != 1 else ''}. A healthy strategy "
                    f"reaches {self.streak_watch} within {HORIZON_TRADES} trades "
                    f"{WATCH_FALSE_ALARM:.0%} of the time, {self.streak_drift} only "
                    f"{DRIFT_FALSE_ALARM:.0%} of the time."
                ),
            },
        ]
        wins = x[x > 0]
        losses = x[x <= 0]
        return {
            "key": self.key,
            "status": max((test["status"] for test in tests), key=STATUS_RANK.__getitem__),
            "trades": n,
            "live": {
                "win_rate": round(float((x > 0).mean()), 4),
                "mean_r": round(float(x.mean()), 4),
                "total_r": round(float(x.sum()), 4),
                "average_win_r": round(float(wins.mean()), 4) if wins.size else None,
                "average_loss_r": round(float(losses.mean()), 4) if losses.size else None,
            },
            "reference": reference,
            "tests": tests,
            "median_detection_trades": self.median_detection_trades,
            "median_detection_severe_trades": self.median_detection_severe_trades,
        }


class DriftMonitor:
    """Evaluate each production pair and the pooled portfolio."""

    def __init__(self, references: Mapping[str, Sequence[float]], provenance: Mapping[str, Any] | None = None) -> None:
        if not references:
            raise ValueError("drift monitor needs at least one reference")
        self.provenance = dict(provenance or {})
        self.references = {key: DriftReference.calibrate(key, values) for key, values in references.items()}
        if len(references) > 1:
            pooled = [value for values in references.values() for value in values]
            self.references[POOLED_KEY] = DriftReference.calibrate(POOLED_KEY, pooled)

    @classmethod
    def from_file(cls, path: str | Path) -> "DriftMonitor":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if payload.get("schema_version") != REFERENCE_SCHEMA_VERSION:
            raise ValueError("unsupported drift reference schema")
        references = {key: item["net_r"] for key, item in payload["references"].items()}
        provenance = {
            key: {name: value for name, value in item.items() if name != "net_r"}
            for key, item in payload["references"].items()
        }
        return cls(references, provenance)

    @property
    def instruments(self) -> set[str]:
        return {key for key in self.references if key != POOLED_KEY}

    def evaluate(self, samples: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        ordered = sorted(samples, key=lambda item: str(item.get("close_time") or ""))
        units = []
        keys = ([POOLED_KEY] if POOLED_KEY in self.references else []) + sorted(self.instruments)
        for key in keys:
            values = [
                float(item["r"])
                for item in ordered
                if key == POOLED_KEY or item.get("instrument") == key
            ]
            unit = self.references[key].evaluate(values)
            unit["label"] = "All pairs" if key == POOLED_KEY else key.replace("_", "/")
            units.append(unit)
        return {
            "status": max((unit["status"] for unit in units), key=STATUS_RANK.__getitem__),
            "units": units,
            "horizon_trades": HORIZON_TRADES,
            "false_alarm": {"watch": WATCH_FALSE_ALARM, "drift": DRIFT_FALSE_ALARM},
            "samples": [dict(item) for item in ordered],
        }


def trade_r(side: str, entry: float, close: float, initial_stop: float) -> float:
    risk = abs(initial_stop - entry)
    if risk <= 0:
        raise ValueError("initial stop must differ from entry")
    move = close - entry if side == "BUY" else entry - close
    return move / risk


def _level(drift: bool, watch: bool) -> str:
    return "DRIFT" if drift else "WATCH" if watch else "OK"


def _streak_threshold(longest: np.ndarray, false_alarm: float) -> int:
    for length in range(1, int(longest.max()) + 2):
        if (longest >= length).mean() <= false_alarm:
            return length
    return int(longest.max()) + 1


def _median_detection(
    shifted: np.ndarray, allowance: float, threshold: float, rng: np.random.Generator
) -> float | None:
    """Median trades until DRIFT fires when trades come from ``shifted``."""

    score = np.zeros(DETECTION_PATHS)
    fired = np.full(DETECTION_PATHS, np.nan)
    for step in range(1, DETECTION_CAP + 1):
        score = np.maximum(0.0, score + allowance - rng.choice(shifted, size=DETECTION_PATHS))
        newly = np.isnan(fired) & (score >= threshold)
        fired[newly] = step
        if not np.isnan(fired).any():
            break
    if np.isnan(fired).mean() > 0.5:
        return None
    return float(np.nanmedian(np.where(np.isnan(fired), DETECTION_CAP, fired)))


def build_reference(sources: Mapping[str, Sequence[str]], output: Path) -> dict[str, Any]:
    """Freeze backtest trade R values into a versioned reference file."""

    references: dict[str, Any] = {}
    for instrument, paths in sources.items():
        values: list[float] = []
        files = []
        for path in paths:
            raw = Path(path).read_bytes()
            text = gzip.decompress(raw).decode("utf-8") if path.endswith(".gz") else raw.decode("utf-8")
            rows = [float(row["net_r"]) for row in csv.DictReader(text.splitlines())]
            values.extend(rows)
            files.append({"path": path, "sha256": hashlib.sha256(raw).hexdigest(), "trades": len(rows)})
        references[instrument] = {"sources": files, "trades": len(values), "net_r": values}
    payload = {
        "schema_version": REFERENCE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "description": "Frozen backtest trade outcomes (net R) used as the live drift reference.",
        "references": references,
    }
    output.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Freeze the P1/P2 drift reference.")
    parser.add_argument("--output", default="config/strategy_drift_reference.json")
    parser.add_argument(
        "--source",
        action="append",
        required=True,
        help="INSTRUMENT=path.csv.gz (repeat per file)",
    )
    args = parser.parse_args()
    sources: dict[str, list[str]] = {}
    for item in args.source:
        instrument, _, path = item.partition("=")
        if not instrument or not path:
            raise SystemExit(f"invalid --source {item!r}")
        sources.setdefault(instrument, []).append(path)
    payload = build_reference(sources, Path(args.output))
    for instrument, item in payload["references"].items():
        print(f"{instrument}: {item['trades']} trades")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
