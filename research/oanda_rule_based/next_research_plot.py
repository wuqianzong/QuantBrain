"""Standalone research equity/drawdown figure; use environment with matplotlib."""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main():
    root=Path('artifacts/p1p2_next_research/confirm')
    fig,axes=plt.subplots(3,1,figsize=(12,10),gridspec_kw={'height_ratios':[2,1,1.5]})
    curves={}
    for name,label,color in [('baseline','Original P1/P2','#607080'),
        ('m15_core_clock15','M15 entry + M15 exit updates','#007c78')]:
        pieces=[];offset=0.
        for ds in ('eurusd_2015_2019','eurusd_2019_2026'):
            f=pd.read_csv(root/ds/f'{name}_daily.csv.gz',parse_dates=['time']).set_index('time')
            s=f.equity_usd+offset;offset=float(s.iloc[-1]);pieces.append(s)
        curve=pd.concat(pieces)
        curves[label]=curve
        axes[0].plot(curve.index,curve,label=label,color=color,lw=1.5)
        peak=np.maximum.accumulate(np.r_[0,curve.to_numpy()])[1:]
        axes[1].plot(curve.index,curve-peak,color=color,lw=1)
    years={label:curve.diff().fillna(curve.iloc[0]).groupby(curve.index.year).sum()
        for label,curve in curves.items()}
    yearly=pd.DataFrame(years)
    yearly.plot.bar(ax=axes[2],color=['#607080','#007c78'],width=.8)
    axes[0].set_title('P1/P2 research candidate — historical, not forward validated',loc='left',fontweight='bold')
    axes[0].set_ylabel('Cumulative net USD')
    axes[0].legend(loc='upper left',frameon=False)
    axes[1].set_ylabel('Daily-close drawdown, USD')
    axes[2].set_ylabel('Annual net USD')
    axes[2].set_xlabel('Year (2015 and 2026 partial)')
    axes[2].get_legend().remove()
    for ax in axes:
        ax.axhline(0,color='#888888',lw=.7)
        ax.grid(axis='y',alpha=.2)
        ax.spines[['top','right']].set_visible(False)
    fig.text(.08,.01,'1,000 units • historical bid/ask spread • 0.1 pip slippage per side • financing excluded\nDrawdown in the report uses M5 marks; this chart displays daily closing equity.',fontsize=9,color='#555555')
    fig.tight_layout(rect=(0,.045,1,1))
    fig.savefig(root/'candidate_equity.png',dpi=160)
    fig.savefig(root/'candidate_equity.pdf')


if __name__=='__main__':main()
