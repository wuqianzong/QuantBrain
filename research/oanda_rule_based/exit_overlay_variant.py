"""Run one predeclared exit overlay on one dataset: python -m research.oanda_rule_based.exit_overlay_variant VARIANT DATASET"""
import sys, json, time
from pathlib import Path
from research.oanda_rule_based.exit_overlay_harness import Overlay, simulate, metrics
VARIANTS = {
    "baseline": Overlay("baseline"),
    "mql_integer_bar_division": Overlay(
        "mql_integer_bar_division",
        mql_integer_bar_division=True,
    ),
    "never_loosen": Overlay("never_loosen", never_loosen=True),
    "initial_stop_cap": Overlay("initial_stop_cap", initial_stop_cap=True),
    "time_stop_12h4": Overlay("time_stop_12h4", time_stop_h4_bars=12),
    "breakeven_2r": Overlay("breakeven_2r", breakeven_at_r=2.0),
    "trail_2atr_from_3r": Overlay("trail_2atr_from_3r", trail_atr=2.0, trail_from_r=3.0),
    "giveback_50_from_6r": Overlay("giveback_50_from_6r", giveback_from_r=6.0, giveback_keep=0.5),
    "protective_combo": Overlay("protective_combo", never_loosen=True, breakeven_at_r=2.0, trail_atr=2.0, trail_from_r=3.0),
    "entry_only_fixed": Overlay("entry_only_fixed"),
}
name, ds = sys.argv[1], sys.argv[2]
t0 = time.time()
trades, _ = simulate(ds, VARIANTS[name], use_dynamic_exits=(name != "entry_only_fixed"))
out = Path(__file__).resolve().parents[2] / "artifacts" / "oanda_rule_based_oos" / "reports" / "exit_overlay_study"; out.mkdir(parents=True, exist_ok=True)
trades.to_csv(out / f"{name}_{ds}.csv.gz", index=False, compression="gzip")
m = metrics(trades); m["variant"], m["dataset"], m["seconds"] = name, ds, round(time.time() - t0)
(out / f"{name}_{ds}.json").write_text(json.dumps(m))
print(json.dumps(m))
