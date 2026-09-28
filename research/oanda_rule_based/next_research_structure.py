"""Second, explicitly exploratory batch: retain H4 context, simplify timing.

Frozen after first early-period screen: two entry simplifications and two
exit-decision clocks. This is not an untouched validation exercise.
"""
import argparse
import pandas as pd
import quantbrain.strategies.rule_based_trend as rbt
from quantbrain.domain import Quote, OrderSide
from research.oanda_rule_based import next_research as nr


def m15_only(context):
    side = OrderSide.BUY if context.compared_macd_cross in {rbt.MacdCross.UP,rbt.MacdCross.POTENTIAL_BOTTOM} else OrderSide.SELL
    # Supply the M15-implied recent trend; relaxed_entry already removes M5 MACD.
    return nr.relaxed_entry(nr.replace(context,recent_trend='uptrend' if side is OrderSide.BUY else 'downtrend'))


def m15_core(context):
    c=context.compared
    for sign,side in ((1,OrderSide.BUY),(-1,OrderSide.SELL)):
        if (sign*(rbt._value(c,'macd',-1)-rbt._value(c,'macd_signal',-1))>0
            and sign*(rbt._value(c,'ma_5',-1)-rbt._value(c,'sma_25',-1))>0):
            return side
    return None


class Clock:
    def __init__(self,family,minutes,down=False,phase=0):
        self.family,self.minutes,self.down,self.phase=family,minutes,down,phase

    def evaluate(self,p,ctx,track=None):
        stamp=pd.Timestamp(ctx.trade['time'])+pd.Timedelta(minutes=5)
        # H4 OANDA alignment changes with New York daylight saving. Detect a
        # just-completed H4 candle from its own timestamp, not UTC modulo 4.
        eligible=(stamp==pd.Timestamp(ctx.trend['time'])+pd.Timedelta(hours=4)) if self.minutes==240 else stamp.minute%self.minutes==self.phase
        if not eligible:
            return (None,track.observe(p.profit_account_currency,ctx.threshold_scale)) if self.down else None
        return self.family.evaluate(p,ctx,track) if self.down else self.family.evaluate(p,ctx)


class StructuralEngine(nr.Engine):
    def __init__(self,spec,slip):
        super().__init__(spec,slip)
        minutes=15 if 'clock15' in spec.name else 30 if 'clock30' in spec.name else 240 if 'clockh4' in spec.name else None
        phase=5 if 'phase5' in spec.name else 10 if 'phase10' in spec.name else 0
        if minutes:
            self.up=Clock(self.up,minutes,phase=phase)
            self.down=Clock(self.down,minutes,True,phase=phase)
        if 'consistent' in spec.name:
            self.up=RiskReference(self.up,self)
            self.down=RiskReference(self.down,self,True)

    def step(self,t,end,h4,hi,b,a,ctx,signals,stale,h4close,atr):
        kind=self.spec.entry
        if kind not in signals:
            fn=rbt._identify_entry
            try:
                if kind.startswith('adaptive'):
                    threshold=float(kind.removeprefix('adaptive'))*.0001
                    # A causal entry switch only; no changes to open positions.
                    rbt._identify_entry=m15_core if float(ctx.trend['atr'][-1])>=threshold else nr.relaxed_entry
                else:
                    rbt._identify_entry=m15_only if kind=='m15_only' else m15_core
                entries=rbt.RuleBasedTrendEntries()
                quote=Quote('EUR_USD',end.isoformat(),b[3],a[3])
                signals[kind]=[d for f in (entries.profile1,entries.profile2) if (d:=f(ctx,quote)) is not None]
            finally: rbt._identify_entry=fn
        super().step(t,end,h4,hi,b,a,ctx,signals,stale,h4close,atr)


class RiskReference:
    """Normalize every currency-profit input together, including P2 tracking.

    4.25 is the previously studied reference initial-risk USD, not tuned here.
    The exit multiplier stays 1, so normalized maximum and current profit use
    the same units in SellProfitTrack.discount(). Economic P&L is untouched.
    """
    def __init__(self,family,engine,down=False):
        self.family,self.engine,self.down=family,engine,down

    def evaluate(self,p,ctx,track=None):
        p=nr.replace(p,profit_account_currency=p.profit_account_currency*4.25/self.engine.mgmt.initial_risk_usd)
        return self.family.evaluate(p,ctx,track) if self.down else self.family.evaluate(p,ctx)


def main():
    p=argparse.ArgumentParser(); p.add_argument('dataset',choices=nr.DATASETS)
    p.add_argument('--tag',default='structure'); p.add_argument('--slippage',type=float,default=.1)
    p.add_argument('--names',nargs='+')
    p.add_argument('--expire-markets',action='store_true')
    args=p.parse_args()
    nr.Engine=StructuralEngine
    nr.SPECS=[nr.Spec('baseline'),nr.Spec('cancel_stale',cancel_stale=True),
        nr.Spec('m15_only',entry='m15_only'),nr.Spec('m15_core',entry='m15_core'),
        nr.Spec('clock15'),nr.Spec('clockh4'),
        nr.Spec('m15_only_clock15',entry='m15_only'),
        nr.Spec('m15_core_clock15',entry='m15_core'),
        nr.Spec('relax_m5_clock15',entry='relax'),
        nr.Spec('m15_core_clock15_phase5',entry='m15_core'),
        nr.Spec('m15_core_clock15_phase10',entry='m15_core'),
        nr.Spec('m15_core_clock30',entry='m15_core'),
        nr.Spec('adaptive20_clock15',entry='adaptive20'),
        nr.Spec('adaptive18_clock15',entry='adaptive18'),
        nr.Spec('adaptive22_clock15',entry='adaptive22'),
        nr.Spec('baseline_consistent'),
        nr.Spec('relax_consistent_clock15',entry='relax'),
        nr.Spec('core_consistent_clock15',entry='m15_core')]
    if args.expire_markets:
        nr.SPECS=[nr.replace(s,market_expiry_minutes=5) for s in nr.SPECS]
    nr.run(args.dataset,args.names,args.slippage,tag=args.tag)


if __name__=='__main__': main()
