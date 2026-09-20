"""One predeclared 80/20 fixed-initial-risk sleeve allocation.

Both underlying sleeves retain their 1,000-unit virtual management state.
Economic sizing is .8 and .2 dollars initial risk, respectively. This is
research accounting, not a live netting/hedging adapter.
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from research.oanda_rule_based.next_research_analysis import dd, bootstrap


def main():
    root=Path('artifacts/p1p2_next_research/confirm')
    rows=[];curves={};daily=[]
    for ds in ('eurusd_2015_2019','eurusd_2019_2026'):
        data={n:pd.read_csv(root/ds/f'{n}_risk_equity.csv.gz',parse_dates=['time']).set_index('time').equity
              for n in ('baseline','relax_m5_clock15','m15_core_clock15')}
        data['portfolio80_20']=.8*data['relax_m5_clock15']+.2*data['m15_core_clock15']
        legs=[pd.read_csv(root/ds/f'{n}_trades.csv.gz') for n in ('relax_m5_clock15','m15_core_clock15')]
        unique=len(pd.concat(legs).drop_duplicates(['entry_time','profile','side']))
        for name in ('baseline','portfolio80_20'):
            s=data[name];curves.setdefault(name,[]).append(s.to_numpy())
            rows.append(dict(dataset=ds,name=name,net=float(s.iloc[-1]),mtm_dd=dd(s),
                distinct_admissions=unique if name=='portfolio80_20' else len(pd.read_csv(root/ds/'baseline_trades.csv.gz'))))
            if name=='portfolio80_20':s.to_csv(root/ds/'portfolio80_20_risk_equity.csv.gz')
        delta=(data['portfolio80_20']-data['baseline']).resample('1D').last().ffill()
        daily.append(delta.diff().fillna(delta.iloc[0]))
    for name,parts in curves.items():
        v=np.r_[parts[0],parts[1]+parts[0][-1]]
        rows.append(dict(dataset='combined',name=name,net=float(v[-1]),mtm_dd=dd(v)))
    result=pd.DataFrame(rows);result.to_csv(root/'portfolio80_20.csv',index=False)
    deltas=pd.concat(daily)
    (root/'portfolio80_20_intervals.json').write_text(json.dumps(dict(
        block20_ci=bootstrap(deltas,20),block60_ci=bootstrap(deltas,60)),indent=2))
    print(result.to_string(index=False))


if __name__=='__main__':main()
