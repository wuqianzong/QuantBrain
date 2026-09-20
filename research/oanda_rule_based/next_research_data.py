"""Frozen exploratory activity/spread experiment; no production or broker writes.

Activity = completed M5 quote count / median of previous 20 observations in
the same New York clock slot (minimum 10). Spread uses matched candle closes,
an approximation to instantaneous spread, not a historical tick reconstruction.
No result-dependent thresholds or fitted outcomes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from research.oanda_rule_based import next_research as nr
from research.oanda_rule_based.next_research_structure import StructuralEngine, m15_core
from quantbrain.domain import Quote, OrderSide
import quantbrain.strategies.rule_based_trend as rbt


def features(bid, ask):
    clock = bid.index.tz_convert('America/New_York')
    slot = clock.hour * 60 + clock.minute
    def past_median(s):
        return s.groupby(slot).transform(lambda x: x.shift().rolling(20, min_periods=10).median())
    activity = bid.volume / past_median(bid.volume).replace(0, np.nan)
    spread = (ask.close.reindex(bid.index) - bid.close) / .0001
    relative = spread / past_median(spread).replace(0, np.nan)
    return pd.DataFrame(dict(activity=activity, spread_pips=spread, spread_relative=relative), index=bid.index)


class ActivityExit:
    """Defer an immediate profitable exit once, by at most one M15 decision.

    A prior deferral forces the next family decision to be honored; resting
    stops and protective updates are untouched. P2 peak tracking always runs.
    """
    def __init__(self, family, engine, down=False):
        self.family, self.engine, self.down = family, engine, down
        self.used_seq = None

    def evaluate(self, p, ctx, track=None):
        result = self.family.evaluate(p, ctx, track) if self.down else self.family.evaluate(p, ctx)
        decision = result[0] if self.down else result
        e = self.engine
        if (decision is not None and decision.close_immediately and p.profit_account_currency > 0
            and self.used_seq != e.seq and e.activity >= 2 and e.directional):
            self.used_seq = e.seq
            e.events.append(dict(time=e.stamp, event='activity_exit_defer', profile=e.pos.profile))
            # Queue original close for next M15 boundary even if the family
            # would no longer request it then. This bounds discretionary delay.
            e.deferred = (e.seq, e.stamp + pd.Timedelta(minutes=15), decision.reason)
            return (None, result[1]) if self.down else None
        return result


class DataEngine(StructuralEngine):
    lookup = {}

    def __init__(self, spec, slip):
        super().__init__(spec, slip)
        self.deferred = None
        if 'hold' in spec.name:
            self.up = ActivityExit(self.up, self)
            self.down = ActivityExit(self.down, self, True)

    def step(self,t,end,h4,hi,b,a,ctx,signals,stale,h4close,atr):
        self.activity, spread, relative = self.lookup.get(t, (np.nan, np.nan, np.nan))
        self.stamp = end
        self.directional = self.pos is not None and (b[3]-b[0]) * (1 if self.pos.side is OrderSide.BUY else -1) > 0
        if self.deferred is not None:
            seq, deadline, reason = self.deferred
            if self.pos is None or self.seq != seq:
                self.deferred = None
            elif t >= deadline:
                self.queued = ('close', 'activity_deferred:' + reason)
                self.deferred = None
        kind=self.spec.entry
        if kind.startswith('data_'):
            if 'data_core' not in signals:
                fn=rbt._identify_entry
                try:
                    rbt._identify_entry=m15_core
                    entries=rbt.RuleBasedTrendEntries()
                    quote=Quote('EUR_USD',end.isoformat(),b[3],a[3])
                    signals['data_core']=[d for f in (entries.profile1,entries.profile2) if (d:=f(ctx,quote)) is not None]
                finally:
                    rbt._identify_entry=fn
            active=np.isfinite(self.activity) and self.activity >= 1
            liquid=np.isfinite(relative) and 0 <= spread <= 2 and relative <= 1.5
            broad = active if kind=='data_activity' else liquid if kind=='data_spread' else active and liquid
            # Broaden only under favorable data; otherwise retain conservative
            # signals. This is a frequency expansion, not an entry veto.
            signals[kind]=signals['data_core'] if broad else signals['relax']
        super().step(t,end,h4,hi,b,a,ctx,signals,stale,h4close,atr)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('dataset',choices=nr.DATASETS)
    ap.add_argument('--tag',default='new_data'); ap.add_argument('--slippage',type=float,default=.1)
    args=ap.parse_args();cfg=nr.DATASETS[args.dataset]
    bid,ask=(nr._frame(cfg['m5']/f'm5_{s}.csv.gz') for s in ('bid','ask'))
    f=features(bid,ask)
    DataEngine.lookup=dict(zip(f.index,map(tuple,f.to_numpy())))
    nr.Engine=DataEngine
    nr.SPECS=[nr.Spec('baseline'), nr.Spec('relax_m5_clock15',entry='relax'),
        nr.Spec('m15_core_clock15',entry='m15_core'),
        nr.Spec('activity_clock15',entry='data_activity'),
        nr.Spec('spread_clock15',entry='data_spread'),
        nr.Spec('activity_spread_clock15',entry='data_both'),
        nr.Spec('activity_hold_clock15',entry='relax')]
    nr.SPECS=[nr.replace(s,market_expiry_minutes=5) for s in nr.SPECS]
    root=nr.OUT/args.tag/args.dataset;root.mkdir(parents=True,exist_ok=True)
    source=Path(__file__).read_bytes();(root/'data_source.py').write_bytes(source)
    (root/'data_manifest.json').write_text(json.dumps(dict(source_sha256=hashlib.sha256(source).hexdigest(),
        hypotheses=__doc__,rows=len(f),valid_activity=int(f.activity.notna().sum()),
        valid_spread=int(f.spread_relative.notna().sum()),slippage=args.slippage),indent=2))
    nr.run(args.dataset,slippage=args.slippage,tag=args.tag)


if __name__=='__main__': main()
