"""Economic unit-scaling audit with a fixed reference-size exit engine.

Reconstructs every M5 equity mark from fills and bid/ask bars, first at 1,000
units to verify parity, then at $1 initial stop risk per trade. No roll arms.
"""
from pathlib import Path
import argparse
import json
import numpy as np
import pandas as pd
from research.oanda_rule_based.review_threshold_variant import DATASETS
from research.oanda_profile5.timeframe_sweep import _frame
from research.oanda_rule_based.next_research_analysis import dd


def reconstruct(trades,index,bid,ask,normalize,slip=.00001):
    realized=np.zeros(len(index));marked=np.zeros(len(index))
    for r in trades.itertuples():
        start=int(index.searchsorted(r.entry_time,side='right'))
        end=min(len(index)-1,int(index.searchsorted(r.exit_time,side='right')))
        weight=1/float(r.initial_risk_usd) if normalize else 1.
        realized[end]+=float(r.net_usd)*weight
        if end>start:
            price=(bid[start:end]-slip) if r.side=='BUY' else (ask[start:end]+slip)
            marked[start:end]+=(price-r.entry_price)*(1 if r.side=='BUY' else -1)*1000*weight
    return np.cumsum(realized)+marked


def main(tag='confirm',names=None):
    root=Path('artifacts/p1p2_next_research')/tag;rows=[];all_curves={}
    names=names or ('baseline','m15_core_clock15','relax_m5_clock15')
    for ds in ('eurusd_2015_2019','eurusd_2019_2026'):
        cfg=DATASETS[ds]
        bid,ask=(_frame(cfg['m5']/f'm5_{side}.csv.gz') for side in ('bid','ask'))
        slip=json.loads((root/ds/'manifest.json').read_text())['slippage']*.0001
        for name in names:
            eq=pd.read_csv(root/ds/f'{name}_equity.csv.gz',parse_dates=['time']).set_index('time')
            trades=pd.read_csv(root/ds/f'{name}_trades.csv.gz',parse_dates=['entry_time','exit_time'])
            times=eq.index-pd.Timedelta(minutes=5)
            bc,ac=bid.close.reindex(times).to_numpy(),ask.close.reindex(times).to_numpy()
            assert np.isfinite(bc).all() and np.isfinite(ac).all()
            fixed=reconstruct(trades,eq.index,bc,ac,False,slip)
            error=float(np.max(abs(fixed-eq.equity_usd.to_numpy())))
            if error>1e-7: raise AssertionError((ds,name,error))
            curve=reconstruct(trades,eq.index,bc,ac,True,slip)
            all_curves.setdefault(name,[]).append(curve)
            rows.append(dict(dataset=ds,name=name,parity_max_error=error,
                             net_per_dollar_risk=float(curve[-1]),mtm_dd_per_dollar_risk=dd(curve)))
            pd.DataFrame({'time':eq.index,'equity':curve}).to_csv(root/ds/f'{name}_risk_equity.csv.gz',index=False)
    for name,curves in all_curves.items():
        joined=np.r_[curves[0],curves[1]+curves[0][-1]]
        rows.append(dict(dataset='combined',name=name,net_per_dollar_risk=float(joined[-1]),mtm_dd_per_dollar_risk=dd(joined)))
    result=pd.DataFrame(rows)
    result.to_csv(root/'constant_risk_audit.csv',index=False)
    print(result.to_string(index=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--tag',default='confirm');p.add_argument('--names',nargs='+')
    args=p.parse_args();main(args.tag,args.names)
