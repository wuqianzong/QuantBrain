"""Entry lab batch 1 -- pre-registered 2026-09-30, written before any result.

Base: the actual P1 (long) and P2 (short) discovery entries on seven pairs,
scored by entry_lab's exit-free triple barrier (2015-04-01 .. 2020-12-31).
Every feature is read at the last completed H4 bar before the entry.

Candidate filters (one pre-declared version each, direction-aware, d = +1 long
/ -1 short):

  htf_agree     daily-scale trend agrees: d * (SMA120 now - SMA120 six bars ago) > 0
                (SMA120 on H4 ~ a 20-day average; six H4 bars ~ one day)
  pullback      not stretched: d * (close - SMA25) / ATR14 <= 1.0
  compressed    quiet volatility: ATR14 < its own 100-bar SMA

Each filter splits a profile's entries into kept / rejected (entries with an
undefined feature are dropped from both). 3 filters x 2 profiles = 6 primary
tests. A filter PASSES only if all hold:
  1. kept vs rejected mean excess R, Welch t >= 2.64 (5% after Bonferroni /6)
  2. kept excess > 0 on >= 5 of 7 pairs
  3. kept excess > 0 in >= 4 of 6 years
  4. kept share of trades >= 40%

The P2 diagnosis at the end is descriptive only: it compares entry features on
pairs where P2 works (EUR/USD, GBP/USD) with pairs where it fails (USD/JPY,
AUD/JPY, USD/CHF, AUD/USD). It generates hypotheses; nothing is adopted from it.

Run: python -m research.oanda_rule_based.entry_lab_batch1
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.entry_lab import OUT, Pair, evaluate, ledger_entries, load_pairs

T_BAR = 2.64


def _cond_htf(p: Pair, bars: np.ndarray, d: int):
    sma120 = pd.Series(p.close).rolling(120).mean().to_numpy()
    prev = np.where(bars >= 6, bars - 6, 0)
    slope = sma120[bars] - sma120[prev]
    return np.isfinite(slope) & (bars >= 6), d * slope > 0


def _cond_pullback(p: Pair, bars: np.ndarray, d: int):
    dist = d * (p.f.close.to_numpy()[bars] - p.f.sma25.to_numpy()[bars]) / p.f.atr.to_numpy()[bars]
    return np.isfinite(dist), dist <= 1.0


def _cond_compressed(p: Pair, bars: np.ndarray, d: int):
    atr_v = p.f.atr.to_numpy()
    base = pd.Series(atr_v).rolling(100).mean().to_numpy()
    ratio = atr_v[bars] / base[bars]
    return np.isfinite(ratio), ratio < 1.0


CANDIDATES = {"htf_agree": _cond_htf, "pullback": _cond_pullback, "compressed": _cond_compressed}


def _split(profile: int, cond, keep: bool):
    base = ledger_entries(profile)
    d = 1 if profile == 1 else -1

    def build(p: Pair) -> pd.DataFrame:
        ev = base(p)
        valid, c = cond(p, ev.bar.to_numpy(), d)
        mask = valid & (c if keep else ~c)
        return ev[mask]
    return build


def _p2_diagnosis(pairs: dict[str, Pair]) -> None:
    ref = evaluate("diag_reference_p2", ledger_entries(2), pairs, declump=False,
                   note="descriptive P2 reference for diagnosis", log=False)["_frame"]
    rows = []
    for r in ref.itertuples(index=False):
        p = pairs[r.pair]
        b, f = int(r.bar), p.f
        sma120 = pd.Series(p.close).rolling(120).mean().to_numpy()
        atr_base = pd.Series(f.atr.to_numpy()).rolling(100).mean().to_numpy()
        rows.append(dict(
            pair=r.pair, excess=r.excess,
            rsi=f.rsi.iat[b], adx=f.adx.iat[b], di_spread_short=f.mdi.iat[b] - f.pdi.iat[b],
            stretch_sma25=-(f.close.iat[b] - f.sma25.iat[b]) / f.atr.iat[b],
            stretch_ema200=-(f.close.iat[b] - f.ema200.iat[b]) / f.atr.iat[b],
            atr_ratio=f.atr.iat[b] / atr_base[b],
            htf_down=float(b >= 6 and sma120[b] - sma120[b - 6] < 0),
            macd_hist_short=-f.macd_hist.iat[b] / f.atr.iat[b],
        ))
    d = pd.DataFrame(rows)
    works = d.pair.isin(["EUR_USD", "GBP_USD"])
    fails = d.pair.isin(["USD_JPY", "AUD_JPY", "USD_CHF", "AUD_USD"])
    feats = [c for c in d.columns if c not in ("pair", "excess")]
    out = []
    for c in feats:
        rho, pv = stats.spearmanr(d[c], d.excess, nan_policy="omit")
        out.append(dict(feature=c, median_where_works=round(d.loc[works, c].median(), 3),
                        median_where_fails=round(d.loc[fails, c].median(), 3),
                        spearman_vs_excess_all=round(rho, 3), p=round(pv, 4)))
    print("\n=== P2 diagnosis (descriptive only) ===")
    print(pd.DataFrame(out).to_string(index=False))


def main() -> None:
    pairs = load_pairs()
    summary = []
    for name, cond in CANDIDATES.items():
        for profile in (1, 2):
            kept = evaluate(f"b1_{name}_p{profile}_kept", _split(profile, cond, True), pairs,
                            declump=False, note="batch1 primary")
            rej = evaluate(f"b1_{name}_p{profile}_rejected", _split(profile, cond, False), pairs,
                           declump=False, note="batch1 complement")
            kf, rf = kept["_frame"], rej["_frame"]
            t, pv = stats.ttest_ind(kf.excess, rf.excess, equal_var=False)
            share = len(kf) / (len(kf) + len(rf))
            pairs_pos = int((kf.groupby("pair").excess.mean() > 0).sum())
            years_pos = int((kf.groupby("year").excess.mean() > 0).sum())
            n_years = kf.year.nunique()
            passed = t >= T_BAR and pairs_pos >= 5 and years_pos >= 4 and share >= 0.40
            summary.append(dict(filter=name, profile=profile, kept_n=len(kf), kept_share=round(share, 2),
                                kept_excess=round(kf.excess.mean(), 3), rejected_excess=round(rf.excess.mean(), 3),
                                welch_t=round(float(t), 2), pairs_pos=f"{pairs_pos}/7",
                                years_pos=f"{years_pos}/{n_years}", PASS=passed))
    s = pd.DataFrame(summary)
    s.to_csv(OUT / "batch1_summary.csv", index=False)
    print("\n=== BATCH 1 SUMMARY (pre-registered bar: t>=2.64, pairs>=5/7, years>=4/6, share>=40%) ===")
    print(s.to_string(index=False))
    _p2_diagnosis(pairs)


if __name__ == "__main__":
    main()
