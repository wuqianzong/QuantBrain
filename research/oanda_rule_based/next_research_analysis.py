"""Paired calendar-time economics for next_research outputs."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd

ROOT=Path('artifacts/p1p2_next_research')


def load_equity(path):
    frame=pd.read_csv(path,parse_dates=['time']).set_index('time')
    frame.index=pd.to_datetime(frame.index,utc=True)
    return frame


def dd(values):
    a=np.r_[0,np.asarray(values)]
    return float(np.max(np.maximum.accumulate(a)-a))


def bootstrap(delta,block,draws=2000):
    """Circular paired block bootstrap, fixed RNG, cumulative dollar effect."""
    a=np.asarray(delta,dtype=float)
    rng=np.random.default_rng(8162026+block)
    n=len(a); batches=[]
    for _ in range(draws):
        starts=rng.integers(n,size=int(np.ceil(n/block)))
        idx=((starts[:,None]+np.arange(block))%n).ravel()[:n]
        batches.append(float(a[idx].sum()))
    return [float(x) for x in np.quantile(batches,[.025,.5,.975])]


def analyze(tag):
    root=ROOT/tag
    tables=[]; daily_all={}; details={}; yearrows=[]; mtm_all={}; attribution=[]
    for dataset in ('eurusd_2015_2019','eurusd_2019_2026'):
        base=root/dataset
        if not (base/'summary.json').exists(): continue
        summaries=json.loads((base/'summary.json').read_text())
        benchmark=load_equity(base/'baseline_equity.csv.gz')
        bt=pd.read_csv(base/'baseline_trades.csv.gz',parse_dates=['entry_time','exit_time'])
        top=bt.nlargest(max(1,int(np.ceil(len(bt)*.05))),'net_usd')
        def window_capture(eq):
            s=eq.equity_usd
            total=0.
            for row in top.itertuples():
                start=pd.Timestamp(row.entry_time)-pd.Timedelta(seconds=1)
                end=pd.Timestamp(row.exit_time)+pd.Timedelta(minutes=5)
                prior=s.asof(start); after=s.asof(end)
                total+=float(after-(0 if pd.isna(prior) else prior))
            return total
        base_capture=window_capture(benchmark)
        for name,stats in summaries.items():
            eq=load_equity(base/f'{name}_equity.csv.gz')
            daily=eq.resample('1D').last().ffill()
            changes=daily.equity_usd.diff().fillna(daily.equity_usd.iloc[0])
            daily_all.setdefault(name,[]).append(changes)
            mtm_all.setdefault(name,[]).append(eq.equity_usd.to_numpy(copy=True))
            candidate=pd.read_csv(base/f'{name}_trades.csv.gz',parse_dates=['entry_time','exit_time'])
            matched=bt.merge(candidate,on=['entry_time','profile','side'],how='outer',suffixes=('_base','_candidate'),indicator=True)
            added=matched[matched._merge=='right_only']
            removed=matched[matched._merge=='left_only']
            shared=matched[matched._merge=='both']
            attribution.append(dict(dataset=dataset,name=name,shared=len(shared),added=len(added),removed=len(removed),
                added_pnl=float(added.net_usd_candidate.sum()),removed_pnl=float(removed.net_usd_base.sum()),
                shared_delta=float((shared.net_usd_candidate-shared.net_usd_base).sum())))
            for year,values in changes.groupby(changes.index.year):
                yearrows.append(dict(dataset=dataset,name=name,year=int(year),net_usd=float(values.sum())))
            carry=eq.notional_hours*.03/(365.25*24)
            stressed=eq.equity_usd-carry
            net6=float(eq.equity_usd.iloc[-1]-2*carry.iloc[-1])
            row=dict(dataset=dataset,name=name,**stats,
                net_3pct_carry=float(stressed.iloc[-1]),dd_3pct_carry=dd(stressed),
                net_6pct_carry=net6,tail_window_capture=window_capture(eq),
                tail_retention=window_capture(eq)/base_capture if base_capture else None)
            tables.append(row)
    table=pd.DataFrame(tables)
    table.to_csv(root/'comparison.csv',index=False)
    pd.DataFrame(attribution).to_csv(root/'entry_attribution.csv',index=False)
    pd.DataFrame(yearrows).to_csv(root/'yearly.csv',index=False)
    joined={name:pd.concat(frames).sort_index() for name,frames in daily_all.items()}
    if 'baseline' in joined:
        baseline=joined['baseline']
        for name,s in joined.items():
            if name.startswith('legacy'): continue
            delta=(s-baseline).dropna()
            # Keep calendar days, including carry/weekend exposure, in the paired series.
            details[name]=dict(delta_usd=float(delta.sum()),
                block20_ci=bootstrap(delta,20),block60_ci=bootstrap(delta,60))
            months=delta.resample('MS').sum().sort_values()
            pd.concat([months.head(5),months.tail(5)]).rename('incremental_usd').to_csv(root/f'{name}_extreme_months.csv')
    combined=[]
    for name,group in table.groupby('name',sort=False):
        offset=0.; pieces=[]
        for a in mtm_all[name]:
            pieces.append(a+offset); offset+=a[-1]
        curve=np.concatenate(pieces)
        combined.append(dict(name=name,trades=int(group.trades.sum()),net_usd=float(group.net_usd.sum()),
            mtm_dd_usd=dd(curve),net_3pct_carry=float(group.net_3pct_carry.sum()),
            tail_capture=float(group.tail_window_capture.sum()),
            net_6pct_carry=float(group.net_6pct_carry.sum())))
    pd.DataFrame(combined).to_csv(root/'combined.csv',index=False)
    (root/'paired_intervals.json').write_text(json.dumps(details,indent=2))
    print(table[['dataset','name','trades','net_usd','mtm_dd_usd','net_3pct_carry','tail_retention']].to_string(index=False))
    print(json.dumps(details,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--tag',default='screen')
    analyze(p.parse_args().tag)
