"""Descriptive fixed-horizon continuation after exits, not a trading policy."""
from pathlib import Path
import argparse
import pandas as pd
from research.oanda_rule_based.review_threshold_variant import DATASETS
from research.oanda_profile5.timeframe_sweep import _frame


def main(tag):
    root=Path('artifacts/p1p2_next_research')
    rows=[]
    for ds in ('eurusd_2015_2019','eurusd_2019_2026'):
        cfg=DATASETS[ds]
        trades=pd.read_csv(root/tag/ds/'baseline_trades.csv.gz',parse_dates=['exit_time'])
        bid,ask=(_frame(cfg['m5']/f'm5_{side}.csv.gz') for side in ('bid','ask'))
        h4=_frame(cfg['h4'])
        for r in trades.itertuples():
            # The 12th subsequent H4 boundary; skip incomplete horizons.
            j=h4.index.searchsorted(r.exit_time,side='right')+11
            if j>=len(h4): continue
            boundary=h4.index[j]
            z=bid if r.side=='BUY' else ask
            if boundary>z.index[-1]+pd.Timedelta(minutes=5): continue
            window=z[(z.index>r.exit_time)&(z.index+pd.Timedelta(minutes=5)<=boundary)]
            if window.empty: continue
            sign=1 if r.side=='BUY' else -1
            # Hypothetical continued holding: no new spread, same exit slippage.
            executable=float(window.close.iloc[-1])-sign*.00001
            ext=(executable-r.exit_price)*1000*sign
            rows.append(dict(dataset=ds,profile=r.profile,exit_time=r.exit_time,
                exit_reason=r.exit_reason,original_r=r.net_r,
                extension_usd=ext,extension_r=ext/r.initial_risk_usd))
    result=pd.DataFrame(rows)
    result.to_csv(root/tag/'post_exit_12h4.csv',index=False)
    print(result.groupby('dataset').extension_usd.agg(['count','sum','mean']))
    print('Originally profitable >1R:')
    print(result[result.original_r>1].groupby('dataset').extension_usd.agg(['count','sum','mean']))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--tag',default='screen')
    main(p.parse_args().tag)
