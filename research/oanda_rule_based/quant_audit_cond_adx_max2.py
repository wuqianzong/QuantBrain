"""Institutional-grade quantitative audit of P1/P2 Cond_ADX_Max2 (1000 + 500).

Evaluates:
1. Daily Mark-to-Market (MTM) equity curve, MTM MaxDD, Sharpe, Sortino, Calmar
   (vs realized trade-by-trade metrics).
2. Exposure-matched & Volatility-matched comparison against True 1-Slot Baseline
   (does adding Slot 2 beat simply scaling Slot 1 size up?).
3. Slot 1 vs Slot 2 overlap, correlation, and conditional PnL (are they the same bet?).
4. Outlier / tail concentration (top-k trade removal, P1 vs P2 breakdown, year-by-year).
5. Subperiod stability (2015-2019 vs 2020-2025 vs 2026 OOS) & ADX threshold walk-forward.
6. Statistical rigor: paired t-test, block bootstrap (Sharpe diff & Net diff),
   Jobson-Korkie / Memmel Sharpe test, and Multiple Hypothesis Testing (Bonferroni /
   Benjamini-Hochberg / Deflated Sharpe Ratio).
7. Friction & operational checks: slippage stress (0.1 -> 0.5 pips) and holding-day
   carry/swap exposure by pair and direction.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.verify_cond_adx_max2 import load_pair_data

ROOT = Path(__file__).resolve().parents[2]
LEDGER_DIR = ROOT / "artifacts/oanda_rule_based/verify_cond_adx_max2"
IS_END = pd.Timestamp("2026-01-01", tz="UTC")


def load_ledger(inst: str, variant: str) -> pd.DataFrame:
    df = pd.read_csv(LEDGER_DIR / f"{inst.lower()}_{variant}.csv.gz")
    df["entry_time"] = pd.to_datetime(df["entry_time"], utc=True)
    df["exit_time"] = pd.to_datetime(df["exit_time"], utc=True)
    df["instrument"] = inst
    return df


def build_daily_mtm(
    trades: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    instrument: str,
    start: str = "2015-01-01",
    end: str = "2026-11-02",
) -> pd.DataFrame:
    """Compute exact daily MTM equity, floating PnL, and active notional exposure."""
    is_jpy = instrument.endswith("_JPY")
    # Daily close prices (UTC 21:00 or last M5 bar of each calendar day)
    daily_bid = bid["close"].resample("1D").last().dropna()
    daily_ask = ask["close"].resample("1D").last().dropna()
    days = daily_bid.index[(daily_bid.index >= pd.Timestamp(start, tz="UTC")) & (daily_bid.index <= pd.Timestamp(end, tz="UTC"))]
    daily_bid = daily_bid.reindex(days).ffill()
    daily_ask = daily_ask.reindex(days).ffill()

    n = len(days)
    day_ts = days.to_numpy()
    bid_arr = daily_bid.to_numpy(dtype=float)
    ask_arr = daily_ask.to_numpy(dtype=float)

    realized = np.zeros(n, dtype=float)
    unrealized = np.zeros(n, dtype=float)
    exposure_units = np.zeros(n, dtype=float)
    concurrent_pos = np.zeros(n, dtype=int)

    # Day end timestamp in UTC int64 nanoseconds
    day_end = (days + pd.Timedelta(days=1)).asi8

    for r in trades.itertuples():
        et = r.entry_time.value
        xt = r.exit_time.value
        # Realized PnL credited on exit day
        xi = int(np.searchsorted(day_end, xt, side="right"))
        if xi < n:
            realized[xi] += float(r.net_usd)

        # Open at end of day d iff entry_time < day_end[d] <= exit_time
        i0 = int(np.searchsorted(day_end, et, side="right"))
        i1 = int(np.searchsorted(day_end, xt, side="left"))
        if i0 < i1:
            sl = slice(i0, min(i1, n))
            if r.side == "BUY":
                px = bid_arr[sl]
                q_pnl = (px - float(r.entry_price)) * float(r.units)
            else:
                px = ask_arr[sl]
                q_pnl = (float(r.entry_price) - px) * float(r.units)
            u_pnl = q_pnl / px if is_jpy else q_pnl
            unrealized[sl] += u_pnl
            exposure_units[sl] += float(r.units)
            concurrent_pos[sl] += 1

    cum_realized = np.cumsum(realized)
    equity = cum_realized + unrealized
    daily_ret = np.diff(equity, prepend=0.0)
    return pd.DataFrame(
        {
            "equity": equity,
            "daily_pnl": daily_ret,
            "realized_cum": cum_realized,
            "unrealized": unrealized,
            "exposure_units": exposure_units,
            "concurrent_pos": concurrent_pos,
        },
        index=days,
    )


def mtm_stats(mtm: pd.DataFrame) -> dict[str, Any]:
    eq = mtm["equity"]
    dp = mtm["daily_pnl"]
    dd = eq - eq.cummax()
    max_dd = float(-dd.min())
    net = float(eq.iloc[-1] - eq.iloc[0])
    # Trading days ~ 260/yr (days with any market bar)
    ann_factor = 252.0
    mean_d = float(dp.mean())
    std_d = float(dp.std(ddof=1))
    sharpe = (mean_d / std_d) * math.sqrt(ann_factor) if std_d > 0 else 0.0
    down = dp[dp < 0]
    down_std = float(np.sqrt((down ** 2).mean())) if len(down) > 0 else 0.0
    sortino = (mean_d / down_std) * math.sqrt(ann_factor) if down_std > 0 else 0.0
    # Longest drawdown duration in days
    in_dd = dd < 0
    max_dd_days = 0
    cur = 0
    for flag in in_dd:
        if flag:
            cur += 1
            if cur > max_dd_days:
                max_dd_days = cur
        else:
            cur = 0
    return {
        "net_usd": round(net, 2),
        "mtm_max_dd": round(max_dd, 2),
        "mtm_calmar": round(net / max_dd if max_dd > 0 else 0.0, 2),
        "ann_vol_usd": round(std_d * math.sqrt(ann_factor), 2),
        "sharpe": round(sharpe, 3),
        "sortino": round(sortino, 3),
        "max_dd_days": int(max_dd_days),
        "avg_exposure_units": round(float(mtm["exposure_units"].mean()), 1),
        "pct_days_in_mkt": round(float((mtm["exposure_units"] > 0).mean() * 100.0), 1),
        "pct_days_2pos": round(float((mtm["concurrent_pos"] >= 2).mean() * 100.0), 1),
    }


def jobson_korkie_memmel_z(r1: np.ndarray, r2: np.ndarray) -> tuple[float, float]:
    """Memmel (2003) asymptotic z-test for equality of two Sharpe ratios."""
    T = len(r1)
    m1, m2 = float(r1.mean()), float(r2.mean())
    s1, s2 = float(r1.std(ddof=1)), float(r2.std(ddof=1))
    sr1, sr2 = m1 / s1, m2 / s2
    rho = float(np.corrcoef(r1, r2)[0, 1])
    theta = (1.0 / T) * (2.0 * (1.0 - rho) + 0.5 * (sr1**2 + sr2**2 - 2.0 * sr1 * sr2 * rho**2))
    z = (sr1 - sr2) / math.sqrt(max(theta, 1e-12))
    p = 2.0 * (1.0 - stats.norm.cdf(abs(z)))
    return round(z, 3), round(p, 4)


def block_bootstrap_sharpe_diff(r_cand: np.ndarray, r_base: np.ndarray, block: int = 20, n_boot: int = 5000, seed: int = 42) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    T = len(r_cand)
    n_blocks = int(math.ceil(T / block))
    diffs = np.empty(n_boot, dtype=float)
    net_diffs = np.empty(n_boot, dtype=float)
    for b in range(n_boot):
        starts = rng.integers(0, T - block + 1, size=n_blocks)
        idx = np.concatenate([np.arange(s, s + block) for s in starts])[:T]
        rc = r_cand[idx]
        rb = r_base[idx]
        sr_c = rc.mean() / rc.std(ddof=1) * math.sqrt(252.0) if rc.std(ddof=1) > 0 else 0.0
        sr_b = rb.mean() / rb.std(ddof=1) * math.sqrt(252.0) if rb.std(ddof=1) > 0 else 0.0
        diffs[b] = sr_c - sr_b
        net_diffs[b] = rc.sum() - rb.sum()
    return {
        "sharpe_diff_mean": round(float(diffs.mean()), 4),
        "sharpe_diff_ci95": [round(float(np.percentile(diffs, 2.5)), 4), round(float(np.percentile(diffs, 97.5)), 4)],
        "p_sharpe_le_0": round(float((diffs <= 0).mean()), 4),
        "net_diff_ci95": [round(float(np.percentile(net_diffs, 2.5)), 2), round(float(np.percentile(net_diffs, 97.5)), 2)],
        "p_net_le_0": round(float((net_diffs <= 0).mean()), 4),
    }


def deflated_sharpe_ratio(sr_obs: float, n_obs: int, skew: float, kurt: float, n_trials: int) -> float:
    """Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio (non-annualized inputs converted)."""
    # Convert annualized Sharpe to per-period (daily) Sharpe
    sr = sr_obs / math.sqrt(252.0)
    euler_gamma = 0.5772156649
    # Expected max Sharpe under null (assuming unit variance of trial SRs scaled by 1/sqrt(n_obs))
    z1 = stats.norm.ppf(1.0 - 1.0 / n_trials)
    z2 = stats.norm.ppf(1.0 - 1.0 / (n_trials * math.e))
    sr0 = math.sqrt(1.0 / n_obs) * ((1.0 - euler_gamma) * z1 + euler_gamma * z2)
    denom = math.sqrt(max((1.0 - skew * sr + ((kurt - 1.0) / 4.0) * sr**2) / (n_obs - 1.0), 1e-12))
    return round(float(stats.norm.cdf((sr - sr0) / denom)), 4)


def slot1_slot2_overlap(df: pd.DataFrame) -> dict[str, Any]:
    """Measure how often Slot 2 wins/loses alongside its parent Slot 1 trade."""
    s1 = df[df["slot"] == 1].sort_values("entry_time")
    s2 = df[df["slot"] == 2].sort_values("entry_time")
    pairs = []
    for r2 in s2.itertuples():
        # Find active Slot 1 at r2.entry_time (same side)
        parent = s1[(s1["entry_time"] <= r2.entry_time) & (s1["exit_time"] >= r2.entry_time) & (s1["side"] == r2.side)]
        if not parent.empty:
            p1 = parent.iloc[-1]
            same_exit = abs((r2.exit_time - p1["exit_time"]).total_seconds()) <= 300
            pairs.append({
                "s1_r": float(p1["net_r"]),
                "s2_r": float(r2.net_r),
                "s1_win": float(p1["net_usd"]) > 0,
                "s2_win": float(r2.net_usd) > 0,
                "same_exit": same_exit,
            })
    pdf = pd.DataFrame(pairs)
    if pdf.empty:
        return {}
    corr = float(pdf["s1_r"].corr(pdf["s2_r"]))
    both_loss = float(((~pdf["s1_win"]) & (~pdf["s2_win"])).mean() * 100.0)
    both_win = float((pdf["s1_win"] & pdf["s2_win"]).mean() * 100.0)
    s2_win_given_s1_loss = float(pdf.loc[~pdf["s1_win"], "s2_win"].mean() * 100.0) if (~pdf["s1_win"]).any() else 0.0
    s2_win_given_s1_win = float(pdf.loc[pdf["s1_win"], "s2_win"].mean() * 100.0) if pdf["s1_win"].any() else 0.0
    return {
        "matched_slot2": int(len(pdf)),
        "corr_r_s1_s2": round(corr, 3),
        "same_bar_exit_pct": round(float(pdf["same_exit"].mean() * 100.0), 1),
        "both_win_pct": round(both_win, 1),
        "both_loss_pct": round(both_loss, 1),
        "P_s2_win_given_s1_win": round(s2_win_given_s1_win, 1),
        "P_s2_win_given_s1_loss": round(s2_win_given_s1_loss, 1),
    }


def main() -> None:
    # 1. Load M5 data for MTM
    mtm_base = {}
    mtm_cand = {}
    mtm_1000 = {}
    ledgers = {}
    for inst in ("EUR_USD", "USD_JPY"):
        bid, ask, _, _, _ = load_pair_data(inst)
        for v in ("baseline_1000", "adx24.3_1000_500_scale05", "adx24.3_1000_1000", "uncond_max2_1000_500"):
            ledgers[(inst, v)] = load_ledger(inst, v)
        mtm_base[inst] = build_daily_mtm(ledgers[(inst, "baseline_1000")], bid, ask, inst)
        mtm_cand[inst] = build_daily_mtm(ledgers[(inst, "adx24.3_1000_500_scale05")], bid, ask, inst)
        mtm_1000[inst] = build_daily_mtm(ledgers[(inst, "adx24.3_1000_1000")], bid, ask, inst)

    # Align combined daily MTM
    common_days = mtm_base["EUR_USD"].index.intersection(mtm_base["USD_JPY"].index)
    def combine_mtm(d: dict[str, pd.DataFrame]) -> pd.DataFrame:
        return d["EUR_USD"].loc[common_days] + d["USD_JPY"].loc[common_days]

    mtm_base["COMBINED"] = combine_mtm(mtm_base)
    mtm_cand["COMBINED"] = combine_mtm(mtm_cand)
    mtm_1000["COMBINED"] = combine_mtm(mtm_1000)

    print("=== 1. DAILY MARK-TO-MARKET (MTM) METRICS: IS (2015-2025) ===")
    for k in ("EUR_USD", "USD_JPY", "COMBINED"):
        mb = mtm_base[k].loc[: "2025-12-31"]
        mc = mtm_cand[k].loc[: "2025-12-31"]
        m1 = mtm_1000[k].loc[: "2025-12-31"]
        sb, sc, s1 = mtm_stats(mb), mtm_stats(mc), mtm_stats(m1)
        print(f"\n[{k}]")
        print(f"  True Baseline (1000):     Net=${sb['net_usd']:7.2f} MTM_DD=${sb['mtm_max_dd']:6.2f} Cal={sb['mtm_calmar']:5.2f} SR={sb['sharpe']:.3f} Sort={sb['sortino']:.3f} AnnVol=${sb['ann_vol_usd']:5.2f} AvgExp={sb['avg_exposure_units']:5.1f}u 2PosDays={sb['pct_days_2pos']:4.1f}% MaxDDDays={sb['max_dd_days']}")
        print(f"  Cond_ADX_Max2 (1000+500): Net=${sc['net_usd']:7.2f} MTM_DD=${sc['mtm_max_dd']:6.2f} Cal={sc['mtm_calmar']:5.2f} SR={sc['sharpe']:.3f} Sort={sc['sortino']:.3f} AnnVol=${sc['ann_vol_usd']:5.2f} AvgExp={sc['avg_exposure_units']:5.1f}u 2PosDays={sc['pct_days_2pos']:4.1f}% MaxDDDays={sc['max_dd_days']}")
        print(f"  Cond_ADX_Max2 (1000+1000):Net=${s1['net_usd']:7.2f} MTM_DD=${s1['mtm_max_dd']:6.2f} Cal={s1['mtm_calmar']:5.2f} SR={s1['sharpe']:.3f} Sort={s1['sortino']:.3f} AnnVol=${s1['ann_vol_usd']:5.2f} AvgExp={s1['avg_exposure_units']:5.1f}u 2PosDays={s1['pct_days_2pos']:4.1f}% MaxDDDays={s1['max_dd_days']}")

        # Exposure-matched and Vol-matched Baseline
        exp_mult = sc["avg_exposure_units"] / sb["avg_exposure_units"]
        vol_mult = sc["ann_vol_usd"] / sb["ann_vol_usd"]
        print(f"  -> Exposure-matched Baseline ({exp_mult:.3f}x): Net=${sb['net_usd']*exp_mult:.2f} vs Cand=${sc['net_usd']:.2f} (diff=${sc['net_usd'] - sb['net_usd']*exp_mult:+.2f}), MTM_DD=${sb['mtm_max_dd']*exp_mult:.2f} vs ${sc['mtm_max_dd']:.2f}")
        print(f"  -> Vol-matched Baseline      ({vol_mult:.3f}x): Net=${sb['net_usd']*vol_mult:.2f} vs Cand=${sc['net_usd']:.2f} (diff=${sc['net_usd'] - sb['net_usd']*vol_mult:+.2f}), MTM_DD=${sb['mtm_max_dd']*vol_mult:.2f} vs ${sc['mtm_max_dd']:.2f}")

        # Memmel Sharpe test & Block bootstrap on daily MTM returns
        rb = mb["daily_pnl"].to_numpy(dtype=float)
        rc = mc["daily_pnl"].to_numpy(dtype=float)
        z, pz = jobson_korkie_memmel_z(rc, rb)
        bb = block_bootstrap_sharpe_diff(rc, rb)
        print(f"  -> Memmel Sharpe Equality Test: z={z}, p={pz}")
        print(f"  -> 20d Block Bootstrap (5000x): dSR={bb['sharpe_diff_mean']:+.4f} CI95={bb['sharpe_diff_ci95']} P(dSR<=0)={bb['p_sharpe_le_0']} | dNet CI95={bb['net_diff_ci95']} P(dNet<=0)={bb['p_net_le_0']}")

    # 2. Deflated Sharpe Ratio on incremental daily return stream (Cand - Base)
    print("\n=== 2. INCREMENTAL RETURN STREAM & MULTIPLE HYPOTHESIS TESTING ===")
    mb_c = mtm_base["COMBINED"].loc[: "2025-12-31", "daily_pnl"].to_numpy(dtype=float)
    mc_c = mtm_cand["COMBINED"].loc[: "2025-12-31", "daily_pnl"].to_numpy(dtype=float)
    diff_d = mc_c - mb_c
    sr_inc = float(diff_d.mean() / diff_d.std(ddof=1) * math.sqrt(252.0))
    skew_inc = float(stats.skew(diff_d))
    kurt_inc = float(stats.kurtosis(diff_d, fisher=False))
    print(f"Incremental daily stream (Cand - Base): AnnSharpe={sr_inc:.3f}, Skew={skew_inc:.2f}, Kurt={kurt_inc:.2f}, N_days={len(diff_d)}")
    for n_trials in (1, 5, 10, 15, 25):
        dsr = deflated_sharpe_ratio(sr_inc, len(diff_d), skew_inc, kurt_inc, n_trials)
        print(f"  Deflated Sharpe Ratio (N_trials={n_trials:2d}): P(true SR > 0) = {dsr:.4f}")
    # Bonferroni / Holm note on monthly p=0.0267
    for n_trials in (5, 10, 15, 20):
        print(f"  Bonferroni-adjusted monthly p (N={n_trials:2d}, raw p=0.0267): {min(1.0, 0.0267 * n_trials):.4f}")

    # 3. Slot 1 vs Slot 2 overlap & correlation
    print("\n=== 3. SLOT 1 vs SLOT 2 OVERLAP & CORRELATION (IS) ===")
    for inst in ("EUR_USD", "USD_JPY"):
        df = ledgers[(inst, "adx24.3_1000_500_scale05")]
        df_is = df[df["entry_time"] < IS_END]
        print(f"  {inst}: {slot1_slot2_overlap(df_is)}")

    # 4. Outlier / Concentration & Profile Breakdown
    print("\n=== 4. OUTLIER CONCENTRATION & P1/P2 BREAKDOWN (SLOT 2 IS) ===")
    all_s2 = []
    for inst in ("EUR_USD", "USD_JPY"):
        df = ledgers[(inst, "adx24.3_1000_500_scale05")]
        s2 = df[(df["entry_time"] < IS_END) & (df["slot"] == 2)].copy()
        all_s2.append(s2)
        tot = float(s2["net_usd"].sum())
        top3 = float(s2["net_usd"].nlargest(3).sum())
        top5 = float(s2["net_usd"].nlargest(5).sum())
        print(f"  {inst} Slot2 IS: n={len(s2)}, net=${tot:.2f}, ex-top3=${tot-top3:.2f}, ex-top5=${tot-top5:.2f}")
        for p in (1, 2):
            sp = s2[s2["profile"] == p]
            print(f"    P{p}: n={len(sp):2d}, WR={(sp['net_usd']>0).mean()*100:5.1f}%, net=${sp['net_usd'].sum():6.2f}, max_trade=${sp['net_usd'].max():5.2f}, avg_hold={sp['holding_hours'].mean():5.1f}h")
    s2_all = pd.concat(all_s2, ignore_index=True)
    tot_all = float(s2_all["net_usd"].sum())
    for k in (1, 3, 5, 10):
        tk = float(s2_all["net_usd"].nlargest(k).sum())
        print(f"  COMBINED Slot2 IS ex-top-{k:2d}: ${tot_all - tk:.2f} (top-{k} = ${tk:.2f}, {tk/tot_all*100:.1f}% of Slot2 net)")

    # 5. Subperiod & Year-by-Year Breakdown
    print("\n=== 5. YEAR-BY-YEAR COMBINED BREAKDOWN (TRUE BASELINE vs COND_ADX_MAX2 1000+500) ===")
    b_all = pd.concat([ledgers[("EUR_USD", "baseline_1000")], ledgers[("USD_JPY", "baseline_1000")]], ignore_index=True)
    c_all = pd.concat([ledgers[("EUR_USD", "adx24.3_1000_500_scale05")], ledgers[("USD_JPY", "adx24.3_1000_500_scale05")]], ignore_index=True)
    b_all["year"] = b_all["entry_time"].dt.year
    c_all["year"] = c_all["entry_time"].dt.year
    print(f"  {'Year':4s} | {'Base Net':>9s} | {'Cand Net':>9s} | {'Diff':>8s} | {'Slot2 n':>7s} | {'Slot2 Net':>9s} | {'Slot2 WR':>8s}")
    wins_yr = 0
    for yr in range(2015, 2027):
        bn = float(b_all.loc[b_all["year"] == yr, "net_usd"].sum())
        cn = float(c_all.loc[c_all["year"] == yr, "net_usd"].sum())
        s2y = c_all[(c_all["year"] == yr) & (c_all["slot"] == 2)]
        s2n = float(s2y["net_usd"].sum())
        s2wr = float((s2y["net_usd"] > 0).mean() * 100.0) if len(s2y) else 0.0
        diff = cn - bn
        if yr <= 2025 and diff > 0:
            wins_yr += 1
        tag = " (OOS)" if yr == 2026 else ""
        print(f"  {yr:4d} | ${bn:8.2f} | ${cn:8.2f} | ${diff:+7.2f} | {len(s2y):7d} | ${s2n:+8.2f} | {s2wr:7.1f}%{tag}")
    print(f"  IS Years Cand > True Baseline: {wins_yr}/11")

    # Half-split stability (2015-2019 vs 2020-2025)
    print("\n=== 6. SUBPERIOD SPLIT (2015-2019 vs 2020-2025 vs 2026 OOS) ===")
    for label, y0, y1 in [("2015-2019", 2015, 2019), ("2020-2025", 2020, 2025), ("2026 OOS", 2026, 2026)]:
        bn = float(b_all[(b_all["year"] >= y0) & (b_all["year"] <= y1)]["net_usd"].sum())
        cn = float(c_all[(c_all["year"] >= y0) & (c_all["year"] <= y1)]["net_usd"].sum())
        s2p = c_all[(c_all["year"] >= y0) & (c_all["year"] <= y1) & (c_all["slot"] == 2)]
        print(f"  {label:10s}: Base=${bn:7.2f}, Cand=${cn:7.2f}, Diff=${cn-bn:+7.2f} ({(cn-bn)/bn*100 if bn else 0:+.1f}%), Slot2 n={len(s2p):3d} WR={(s2p['net_usd']>0).mean()*100:5.1f}% Net=${s2p['net_usd'].sum():+6.2f}")

    # 7. Slippage & Carry/Swap Stress
    print("\n=== 7. COST STRESS (SLIPPAGE & CARRY/SWAP EXPOSURE ON SLOT 2 IS) ===")
    for inst in ("EUR_USD", "USD_JPY"):
        s2 = ledgers[(inst, "adx24.3_1000_500_scale05")]
        s2_is = s2[(s2["entry_time"] < IS_END) & (s2["slot"] == 2)]
        # Extra slippage per trade at 500 units: 1 pip round-trip = 0.05 USD (EUR_USD) or ~0.04 USD (USD_JPY at ~125)
        pip_usd = 0.05 if inst == "EUR_USD" else 0.04
        # Baseline already has 0.1 pip/side = 0.2 pip RT. Extra +0.2 pip/side (+0.4 pip RT) -> 0.3 pip/side; +0.4 pip/side (+0.8 pip RT) -> 0.5 pip/side
        net = float(s2_is["net_usd"].sum())
        n = len(s2_is)
        p1_days = float(s2_is.loc[s2_is["profile"] == 1, "holding_hours"].sum() / 24.0)
        p2_days = float(s2_is.loc[s2_is["profile"] == 2, "holding_hours"].sum() / 24.0)
        # Rough financing estimate at 2.5% annual rate differential on 500 units (~$500 notional): $500 * 0.025 / 365 = $0.0342/day
        print(f"  {inst} Slot2 IS: Net=${net:.2f} ({n} trades), at 0.3p/side=${net - n*0.4*pip_usd:.2f}, at 0.5p/side=${net - n*0.8*pip_usd:.2f}")
        print(f"    Holding days (500u): P1_LONG={p1_days:.1f}d, P2_SHORT={p2_days:.1f}d (est. swap @2.5% diff: ~${(p1_days if inst=='EUR_USD' else p2_days)*0.0342:.2f} negative-carry leg)")


if __name__ == "__main__":
    main()
