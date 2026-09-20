"""Shared-bar P1/P2 research. No broker calls or production mutations.

Legacy arms reproduce historical accounting; corrected arms use next-open
market execution and bid-triggered sell limits with limit-price protection.
All positions use 1,000 units. Financing is explicit scenario analysis later.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide, Quote
from quantbrain.market.indicators import ema
import quantbrain.strategies.rule_based_trend as rbt
from quantbrain.strategies.rule_based_trend import (
    RuleBasedTrendEntries, RuleBasedTrendContext, RuleBasedEntryDecision,
    EntryOrderType, MacdCross, current_macd_cross, infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (
    UptrendExitFamily, DowntrendExitFamily, ExitFamilyContext, ManagedPosition,
)
from research.oanda_rule_based.backtest import (
    HistoricalSnapshots, Position, Pending, _prepare_scope, _scope_name,
)
from research.oanda_rule_based.review_threshold_variant import DATASETS
from research.oanda_profile5.timeframe_sweep import _frame, aggregate

OUT = Path('artifacts/p1p2_next_research')
UNITS = 1000.0


@dataclass(frozen=True)
class Spec:
    name: str
    entry: str = 'original'
    exit: str = 'family'
    legacy: bool = False
    roll: str = ''
    band: float = .5
    cancel_stale: bool = False
    reentry: bool = False
    market_expiry_minutes: float | None = None


SPECS = [
    Spec('legacy', legacy=True),
    Spec('legacy_roll', legacy=True, roll='all'),
    Spec('baseline'),
    Spec('roll_market', roll='market'),
    Spec('virtual_reset', roll='virtual'),
    Spec('refresh_protection', roll='protection'),
    Spec('relax_m5', entry='relax'),
    Spec('signal_reentry', reentry=True),
    Spec('cancel_stale', cancel_stale=True),
    Spec('original_atr', exit='atr'),
    Spec('breakout_family', entry='breakout'),
    Spec('breakout_atr', entry='breakout', exit='atr'),
    Spec('pullback_family', entry='pullback'),
    Spec('pullback_atr', entry='pullback', exit='atr'),
]


def relaxed_entry(context):
    """Exactly original entry conjunction except the M5 MACD-state clause."""
    for side, crosses, direction, recent in (
        (OrderSide.SELL, {MacdCross.DOWN, MacdCross.POTENTIAL_TOP}, rbt.TrendDirection.DOWNWARD, 'downtrend'),
        (OrderSide.BUY, {MacdCross.UP, MacdCross.POTENTIAL_BOTTOM}, rbt.TrendDirection.UPWARD, 'uptrend'),
    ):
        c = context.compared
        if ((context.compared_macd_cross or current_macd_cross(c)) in crosses
            and (context.recent_trend or infer_recent_trend(context.trade)) == recent
            and rbt._trend(c, 'sma_25_trend', 0) is direction
            and rbt._trend(c, 'histogram_trend', 0) is direction):
            sign = 1 if side is OrderSide.BUY else -1
            if (sign * (rbt._value(c, 'macd', -1) - rbt._value(c, 'macd_signal', -1)) > 0
                and sign * (rbt._value(c, 'ma_5', -1) - rbt._value(c, 'sma_25', -1)) > 0):
                return side
    return None


class Engine:
    def __init__(self, spec, slip):
        self.spec, self.slip = spec, slip
        self.pos = self.mgmt = self.pending = self.queued = None
        self.last = {}
        self.trades, self.equity, self.events = [], [], []
        self.cash = 0.0
        self.up, self.down = UptrendExitFamily(), DowntrendExitFamily()
        self.best = self.mfe = 0.0
        self.last_h4 = -1
        self.seq = self.chain = 0
        self.false_since_exit = set()
        self.exit_h4 = {}
        self.extra = {}
        self.order_type = ''
        self.exposure_hours = self.notional_hours = 0.0
        self.last_time = None

    def open(self, d, fill, t, h4, *, chain=None):
        risk = abs(d.stop_loss-fill)*UNITS
        sign = 1 if d.side is OrderSide.BUY else -1
        if not self.spec.legacy and (sign*(fill-d.stop_loss) <= 0 or risk <= 0):
            self.events.append(dict(time=t, event='invalid_fill_stop', profile=d.profile))
            return
        self.pos = Position(d.profile,d.side,t,h4,fill,d.stop_loss,d.take_profit,risk)
        self.mgmt = replace(self.pos)
        self.seq += 1
        self.chain = self.seq if chain is None else chain
        self.best, self.mfe = fill, 0.0
        self.order_type = d.order_type.value

    def pnl(self, price, management=False):
        p = self.mgmt if management else self.pos
        return (price-p.entry_price)*UNITS*(1 if p.side is OrderSide.BUY else -1)

    def close(self, t, price, reason, h4):
        p = self.pos
        net = self.pnl(price)
        self.cash += net
        self.trades.append(dict(trade_seq=self.seq, chain=self.chain, profile=p.profile,
            side=p.side.value, entry_time=p.entry_time, exit_time=t,
            entry_price=p.entry_price, exit_price=price, net_usd=net,
            net_r=net/p.initial_risk_usd, initial_risk_usd=p.initial_risk_usd,
            holding_hours=(t-p.entry_time).total_seconds()/3600,
            exit_reason=reason, order_type=self.order_type, mfe_r=self.mfe))
        self.last[p.profile] = h4
        self.exit_h4[p.profile] = h4
        self.false_since_exit.discard(p.profile)
        self.pos = self.mgmt = None

    def accept(self, d, t, h4, b, a):
        self.last[d.profile] = h4
        if d.order_type is EntryOrderType.LIMIT:
            self.pending = Pending(d,t,t+pd.Timedelta(minutes=d.expiration_minutes),h4)
        elif self.spec.legacy:
            self.open(d, a[3]+self.slip if d.side is OrderSide.BUY else b[3]-self.slip,t,h4)
        else:
            self.queued = ('open',d)

    def step(self, t, end, h4, hi, b, a, ctx, signals, stale, h4close, atr):
        legacy = self.spec.legacy
        stamp = t if legacy else end
        # A bar ending at an H4 boundary opened in the preceding H4 bar.
        open_h4 = h4
        if not legacy and ctx is not None and end == pd.Timestamp(ctx.trend['time'])+pd.Timedelta(hours=4):
            open_h4 = h4-1
        if (not legacy and self.queued is not None and self.queued[0] in ('open','roll')
            and self.spec.market_expiry_minutes is not None and self.last_time is not None
            and t-(self.last_time+pd.Timedelta(minutes=5))>pd.Timedelta(minutes=self.spec.market_expiry_minutes)):
            self.events.append(dict(time=t,event='market_intent_expired',profile=self.queued[1].profile))
            self.queued=None
        # Exposure financing basis integrates prior holdings through weekends.
        if self.last_time is not None and self.pos is not None:
            hours = max(0.,(t-max(self.last_time,self.pos.entry_time)).total_seconds()/3600)
            self.exposure_hours += hours
            self.notional_hours += hours*UNITS*self.pos.entry_price
        self.last_time = t
        # Resting protection has priority over an action queued for this open.
        if not legacy and self.pos is not None and self.queued is not None:
            buy=self.pos.side is OrderSide.BUY
            if (b[0]<=self.pos.stop_loss if buy else a[0]>=self.pos.stop_loss):
                self.close(t,b[0]-self.slip if buy else a[0]+self.slip,
                           'protective_stop:gap_before_action',open_h4)
                self.queued=None
        if self.queued is not None:
            action,d = self.queued
            self.queued = None
            chain = None
            if action in ('close','roll') and self.pos is not None:
                chain = self.chain
                price = b[0]-self.slip if self.pos.side is OrderSide.BUY else a[0]+self.slip
                self.close(t,price,'rolled' if action=='roll' else d,open_h4)
            if action in ('open','roll') and self.pos is None:
                fill = a[0]+self.slip if d.side is OrderSide.BUY else b[0]-self.slip
                self.open(d,fill,t,open_h4,chain=chain)
                self.last[d.profile]=open_h4
        if self.pending is not None:
            q=self.pending
            bar=a if legacy else b
            if t>=q.expiry_time:
                self.events.append(dict(time=t,event='expired',profile=2))
                self.pending=None
            elif bar[1]>=q.decision.entry_price:
                fill=max(bar[0],q.decision.entry_price)-self.slip
                if not legacy: fill=max(q.decision.entry_price,fill)
                self.open(q.decision,fill,t,open_h4)
                self.pending=None
        if self.pos is not None:
            p=self.pos
            buy=p.side is OrderSide.BUY
            z=b if buy else a
            if (z[2]<=p.stop_loss if buy else z[1]>=p.stop_loss):
                price=min(z[0],p.stop_loss)-self.slip if buy else max(z[0],p.stop_loss)+self.slip
                self.close(t,price,'protective_stop:'+p.last_protection_reason,open_h4)
            elif self.spec.exit=='family' and (z[1]>=p.take_profit if buy else z[2]<=p.take_profit):
                price=max(z[0],p.take_profit)-self.slip if buy else min(z[0],p.take_profit)+self.slip
                self.close(t,price,'take_profit',open_h4)
        current_r=float('nan')
        if self.pos is not None:
            p=self.pos
            buy=p.side is OrderSide.BUY
            executable=b[3] if buy else a[3]
            current_r=self.pnl(executable,True)/self.mgmt.initial_risk_usd
            self.mfe=max(self.mfe,self.pnl(executable)/p.initial_risk_usd)
            if self.spec.exit=='atr':
                if hi!=self.last_h4:
                    # Only H4 closes occurring after entry can update this stop.
                    if end>p.entry_time and hi>=p.entry_h4_index:
                        self.best=max(self.best,h4close) if buy else min(self.best,h4close)
                        candidate=self.best-3*atr if buy else self.best+3*atr
                        p.stop_loss=max(p.stop_loss,candidate) if buy else min(p.stop_loss,candidate)
                        p.last_protection_reason='h4_atr'
            else:
                m=self.mgmt
                ec=ExitFamilyContext(ctx.trade,ctx.compared,ctx.scope,ctx.trend)
                mp=ManagedPosition(str(self.seq),'EUR_USD',p.side,73834 if p.profile==1 else 63834,
                    m.entry_price,float(b[3]),self.pnl(executable,True),p.stop_loss,p.take_profit,
                    max(0,h4-m.entry_h4_index))
                if p.profile==1: decision=self.up.evaluate(mp,ec)
                else: decision,m.track=self.down.evaluate(mp,ec,m.track)
                if decision is not None:
                    if decision.close_immediately:
                        if legacy: self.close(t,executable-self.slip if buy else executable+self.slip,decision.reason,h4)
                        else: self.queued=('close',decision.reason)
                    else:
                        p.stop_loss,p.take_profit=decision.stop_loss,decision.take_profit
                        p.last_protection_reason=decision.reason
        self.last_h4=hi
        if self.pending is not None and self.spec.cancel_stale and stale:
            self.events.append(dict(time=end,event='cancel_stale',profile=2))
            self.pending=None
        ds=signals[self.spec.entry]
        if self.spec.reentry and self.pos is None:
            for profile in (1,2):
                if not any(d.profile==profile for d in ds): self.false_since_exit.add(profile)
        if self.pos is not None or self.pending is not None or self.queued is not None:
            if self.pos is not None and self.queued is None and self.spec.roll and abs(current_r)<=self.spec.band:
                d=next((d for d in ds if d.profile==self.pos.profile),None)
                if d is not None and self.last.get(d.profile)!=h4:
                    if self.spec.roll=='all' or d.order_type is EntryOrderType.MARKET:
                        self.events.append(dict(time=stamp,event=self.spec.roll,profile=d.profile))
                        self.last[d.profile]=h4
                        if self.spec.roll in ('virtual','protection'):
                            p=self.pos
                            p.stop_loss,p.take_profit=d.stop_loss,d.take_profit
                            p.last_protection_reason='signal_refresh'
                            if self.spec.roll=='virtual':
                                fill=a[3]+self.slip if d.side is OrderSide.BUY else b[3]-self.slip
                                self.mgmt=Position(d.profile,d.side,end,h4,fill,d.stop_loss,d.take_profit,abs(fill-d.stop_loss)*UNITS)
                        elif legacy:
                            chain=self.chain
                            price=b[3]-self.slip if self.pos.side is OrderSide.BUY else a[3]+self.slip
                            self.close(t,price,'rolled',h4)
                            self.accept(d,t,h4,b,a)
                            if self.pos is not None: self.chain=chain
                        else: self.queued=('roll',d)
        else:
            for d in ds:
                blocked=self.last.get(d.profile)==h4
                extra=(self.spec.reentry and self.exit_h4.get(d.profile)==h4
                    and d.profile in self.false_since_exit and self.extra.get(d.profile)!=h4)
                if blocked and not extra: continue
                if extra: self.extra[d.profile]=h4
                self.accept(d,stamp,h4,b,a)
                break
        marked=self.cash
        if self.pos is not None:
            marked+=self.pnl(b[3]-self.slip if self.pos.side is OrderSide.BUY else a[3]+self.slip)
        self.equity.append((end,marked,self.notional_hours,self.exposure_hours))


def custom_decision(kind,side,quote,atr):
    buy=side==1
    entry=quote.ask if buy else quote.bid
    return RuleBasedEntryDecision(1 if buy else 2,kind,OrderSide.BUY if buy else OrderSide.SELL,
        EntryOrderType.MARKET,entry,entry-1.5*atr if buy else entry+1.5*atr,
        entry+.05 if buy else entry-.02,73834 if buy else 63834,
        '73834' if buy else '63834',960,kind)


def run(dataset,names=None,slippage=.1,stop=None,tag='screen'):
    tic=time.monotonic()
    source_hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (
        Path(__file__),Path(__file__).with_name('next_research_structure.py'),
        Path('quantbrain/strategies/rule_based_trend.py'),
        Path('quantbrain/strategies/rule_based_trend_exits.py'))}
    cfg=DATASETS[dataset]
    start=pd.Timestamp(cfg['start'],tz='UTC')
    end=pd.Timestamp(stop or cfg['end'],tz='UTC')
    warm=start-pd.Timedelta(days=400)
    bid,ask=(_frame(cfg['m5']/f'm5_{side}.csv.gz') for side in ('bid','ask'))
    common=bid.index.intersection(ask.index)
    common=common[(common>=warm)&(common<end)]
    bid,ask=bid.loc[common],ask.loc[common]
    m15,h4=_frame(cfg['m15']),_frame(cfg['h4'])
    m30=aggregate(m15,30)
    m15,m30,h4=(f[(f.index>=warm)&(f.index<end)] for f in (m15,m30,h4))
    series={k:HistoricalSnapshots(f,k) for k,f in [('M5',bid),('M15',m15),('M30',m30),('H4',h4)]}
    _prepare_scope(series['M30'])
    engines=[Engine(s,slippage*.0001) for s in SPECS if names is None or s.name in names]
    needed={e.spec.entry for e in engines}
    ends=common+pd.Timedelta(minutes=5)
    ix15=m15.index.searchsorted(ends-pd.Timedelta(minutes=15),side='right')-1
    ix30=m30.index.searchsorted(ends-pd.Timedelta(minutes=30),side='right')-1
    ix4=h4.index.searchsorted(ends,side='right')-1
    ba=bid[['open','high','low','close']].to_numpy()
    aa=ask[['open','high','low','close']].to_numpy()
    e100=np.array(ema(h4.close.tolist(),100),dtype=float)
    e20=np.array(ema(m15.close.tolist(),20),dtype=float)
    upper=h4.high.rolling(20).max().to_numpy()
    lower=h4.low.rolling(20).min().to_numpy()
    hclose=h4.close.to_numpy()
    mclose,mhigh,mlow=(m15[k].to_numpy() for k in ('close','high','low'))
    entries=RuleBasedTrendEntries()
    cross5=cross15=MacdCross.UNCERTAIN
    prev15=prev4=-1
    armed={1:None,-1:None}
    first=max(260,int(common.searchsorted(start)))
    tape=[]
    for i in range(first,len(common)):
        j,k,ch=int(ix15[i]),int(ix30[i]),int(ix4[i]); hi=ch-1
        if min(j,k,hi)<259: continue
        t,finish=common[i],ends[i]
        scope=_scope_name(series['M30'],k)
        s5,s15,s4=series['M5'].snapshot(i),series['M15'].snapshot(j),series['H4'].snapshot(hi)
        ss=series['M30'].snapshot(k) if scope=='M30' else s4
        cross5=current_macd_cross(s5,cross5); cross15=current_macd_cross(s15,cross15)
        ctx=RuleBasedTrendContext(s5,s15,ss,s4,infer_recent_trend(s5),cross5,cross15)
        quote=Quote(cfg['instrument'],finish.isoformat(),float(ba[i,3]),float(aa[i,3]))
        orig=[d for f in (entries.profile1,entries.profile2) if (d:=f(ctx,quote)) is not None]
        signals={'original':orig}
        if 'relax' in needed:
            fn=rbt._identify_entry
            try:
                rbt._identify_entry=relaxed_entry
                signals['relax']=[d for f in (entries.profile1,entries.profile2) if (d:=f(ctx,quote)) is not None]
            finally: rbt._identify_entry=fn
        atr=float(s4['atr'][-1])
        for kind in ('breakout','pullback'): signals[kind]=[]
        if j!=prev15 and ({'breakout','pullback'}&needed):
            direction=1 if hclose[hi]>e100[hi] and e100[hi]>e100[hi-3] else -1 if hclose[hi]<e100[hi] and e100[hi]<e100[hi-3] else 0
            if direction:
                boundary=upper[hi] if direction==1 else lower[hi]
                if direction*(mclose[j]-boundary)>0 and direction*(mclose[j-1]-boundary)<=0:
                    signals['breakout']=[custom_decision('breakout',direction,quote,atr)]
            for side in (1,-1):
                if side!=direction: armed[side]=None; continue
                age=armed[side]
                if age is not None:
                    if j-age>4: armed[side]=None
                    elif j>age and (mclose[j]>mhigh[j-1] if side==1 else mclose[j]<mlow[j-1]):
                        signals['pullback']=[custom_decision('pullback',side,quote,atr)]
                        armed[side]=None
                elif (mclose[j-1]>e20[j-1] and mlow[j]<=e20[j] if side==1 else mclose[j-1]<e20[j-1] and mhigh[j]>=e20[j]):
                    armed[side]=j
        stale=hi!=prev4 and not (rbt._profile2_coarse(s4,quote.bid) and 32<=rbt._value(s4,'rsi',-1)<=75)
        for engine in engines: engine.step(t,finish,ch,hi,ba[i],aa[i],ctx,signals,stale,hclose[hi],atr)
        for kind,ds in signals.items():
            for d in ds: tape.append((finish,kind,d.profile,d.order_type.value,ch,d.entry_price,d.stop_loss))
        prev15,prev4=j,hi
        if (i-first)%50000==0:
            print(dataset,t,'bars',i-first,'seconds',round(time.monotonic()-tic),flush=True)
    root=OUT/tag/dataset
    root.mkdir(parents=True,exist_ok=True)
    reports={}
    for e in engines:
        if e.pos is not None:
            p=e.pos
            hours=max(0.,(ends[-1]-max(e.last_time,p.entry_time)).total_seconds()/3600)
            e.exposure_hours+=hours
            e.notional_hours+=hours*UNITS*p.entry_price
            price=ba[-1,3]-e.slip if p.side is OrderSide.BUY else aa[-1,3]+e.slip
            e.close(ends[-1],price,'end_of_test',int(ix4[-1]))
        trades=pd.DataFrame(e.trades)
        equity=pd.DataFrame(e.equity,columns=['time','equity_usd','notional_hours','exposure_hours']).set_index('time')
        if len(equity): equity.iloc[-1]=[e.cash,e.notional_hours,e.exposure_hours]
        trades.to_csv(root/f'{e.spec.name}_trades.csv.gz',index=False)
        equity.to_csv(root/f'{e.spec.name}_equity.csv.gz')
        pd.DataFrame(e.events).to_csv(root/f'{e.spec.name}_events.csv.gz',index=False)
        values=np.r_[0,equity.equity_usd.to_numpy()]
        dd=float(np.max(np.maximum.accumulate(values)-values))
        daily=equity.resample('1D').last().ffill()
        daily.to_csv(root/f'{e.spec.name}_daily.csv.gz')
        pnl=trades.net_usd if len(trades) else pd.Series(dtype=float)
        reports[e.spec.name]=dict(trades=len(trades),net_usd=float(pnl.sum()),
            pf=float(pnl[pnl>0].sum()/-pnl[pnl<0].sum()) if (pnl<0).any() else None,
            net_r=float(trades.net_r.sum()) if len(trades) else 0,
            mtm_dd_usd=dd,exposure_hours=e.exposure_hours,notional_hours=e.notional_hours,
            chains=int(trades.chain.nunique()) if len(trades) else 0,events=len(e.events))
        print(e.spec.name,json.dumps(reports[e.spec.name]),flush=True)
    pd.DataFrame(tape,columns=['time','entry','profile','order_type','h4','entry_price','stop']).to_csv(root/'signals.csv.gz',index=False)
    (root/'summary.json').write_text(json.dumps(reports,indent=2))
    (root/'manifest.json').write_text(json.dumps(dict(dataset=dataset,end=str(end),slippage=slippage,
        specs=[vars(e.spec) for e in engines],source_sha256=source_hashes,
        elapsed=time.monotonic()-tic,financing='excluded; scenario analysis uses notional_hours'),indent=2))
    return reports


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('dataset',choices=DATASETS)
    p.add_argument('--names',nargs='+')
    p.add_argument('--slippage',type=float,default=.1)
    p.add_argument('--stop')
    p.add_argument('--tag',default='screen')
    args=p.parse_args()
    run(args.dataset,args.names,args.slippage,args.stop,args.tag)
