"""Audit cost accounting, test isolation, paired seed-mean comparisons and plots."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest import ROOT, dump, digest, read_candles
from .round7 import fit_agent


def paired(values, blocks, cfg):
    table=pd.DataFrame({'v':values,'block':blocks}).groupby('block').v.agg(['sum','count'])
    rng=np.random.default_rng(cfg['bootstrap_seed'])
    ix=rng.integers(len(table),size=(cfg['bootstrap_replicates'],len(table)))
    draws=table['sum'].to_numpy()[ix].sum(axis=1)/table['count'].to_numpy()[ix].sum(axis=1)
    return {'n':len(values),'mean_pips_per_episode':float(np.mean(values)), 'ci95':np.quantile(draws,[.025,.975]).tolist(), 'blocks':len(table)}


def main():
    out=Path(sys.argv[1]).resolve(); cfg=json.loads((out/'config.json').read_text())
    meta=pd.read_csv(out/'episodes.csv',parse_dates=['time','end','line_born'])
    data=dict(np.load(out/'episodes.npz'))
    d=pd.read_csv(out/'rewards.csv.gz',float_precision='round_trip')
    s=pd.read_csv(out/'actions.csv.gz',float_precision='round_trip')
    manifest=json.loads((out/'manifest.json').read_text())
    for name,hashed in manifest['code_hashes'].items(): assert digest(out/'source_snapshot'/name)==hashed
    for name,hashed in manifest['source_hashes'].items(): assert digest(ROOT/cfg['source']/name)==hashed
    assert (meta.line_born<=meta.time).all()
    assert (meta.time.iloc[1:].reset_index(drop=True)>meta.end.iloc[:-1].reset_index(drop=True)).all()
    assert meta.end.dt.hour.max()<20
    assert set(s.target.unique()).issubset(set(cfg['positions']))
    # All stored actions replayed against independent buy/sell cashflows.
    i=s.episode.to_numpy(int); k=s.step.to_numpy(int)
    old=s.previous.to_numpy(); new=s.target.to_numpy()
    delta=new-old
    cash=-delta*data['mid'][i,k]-np.abs(delta)*data['fee'][i,k]
    cash+=new*data['mid'][i,k+1]-old*data['mid'][i,k]
    terminal=k==cfg['horizon']-1
    cash[terminal]-=new[terminal]*data['fee'][i[terminal],k[terminal]+1]
    np.testing.assert_allclose(cash/.0001,s.pnl_pips,atol=2e-12,rtol=1e-10)
    sums=s.groupby(['model','episode']).pnl_pips.sum()
    saved=d.set_index(['model','episode']).pnl_pips
    np.testing.assert_allclose(sums.loc[saved.index],saved,atol=1e-10)
    # Independently recover execution quotes and causal return features.
    bid=read_candles(ROOT/cfg['source']/'m15_bid.csv.gz')
    ask=read_candles(ROOT/cfg['source']/'m15_ask.csv.gz')
    sample=meta.sample(min(160,len(meta)),random_state=cfg['bootstrap_seed'])
    for e in sample.itertuples():
        times=pd.date_range(e.time+pd.Timedelta(minutes=15),periods=7,freq='1h')
        b=bid.loc[times].open.to_numpy(); a=ask.loc[times].open.to_numpy()
        np.testing.assert_allclose(data['mid'][e.episode],(a+b)/2,atol=1e-14)
        np.testing.assert_allclose(data['fee'][e.episode],(a-b)/2+.0001*cfg['slippage_pips_per_unit'],atol=1e-14)
        for step in range(6):
            t=e.time+pd.Timedelta(hours=step)
            now=bid.close.loc[t-pd.Timedelta(minutes=15)]
            previous=bid.close.loc[t-pd.Timedelta(hours=1,minutes=15)]
            np.testing.assert_allclose(data['x'][e.episode,cfg['context']+step,2],(now-previous)/data['atr'][e.episode],atol=1e-12)
    # Perturb held-out prices/features in a small reproduction. Training readouts
    # and preprocessing must remain bit-identical for all learned architectures.
    small={key:arr[:30].copy() for key,arr in data.items()}; train=np.arange(24)
    altered={key:arr.copy() for key,arr in small.items()}
    altered['x'][24:]*=100; altered['mid'][24:]*=2; altered['fee'][24:]*=3
    for kind in ['linear_memory','fly_sparse_memory','dense_memory','fly_no_memory']:
        za,fa=fit_agent(small,train,kind,17,cfg); zb,fb=fit_agent(altered,train,kind,17,cfg)
        np.testing.assert_array_equal(za[train],zb[train])
        for ma,mb in zip(fa['models'],fb['models']):
            np.testing.assert_array_equal(ma.coef_,mb.coef_)
            np.testing.assert_array_equal(ma.intercept_,mb.intercept_)
    matrix=d.pivot(index='episode',columns='model',values='pnl_pips').sort_index()
    families=pd.DataFrame(index=matrix.index)
    for family in ['fly_sparse_memory','dense_memory','fly_no_memory']:
        families[family]=matrix[[f'{family}_{seed}' for seed in cfg['seeds']]].mean(axis=1)
    for name in ['linear_memory_0','flat','probe_hold','momentum_probe']: families[name]=matrix[name]
    blocks=meta.set_index('episode').loc[families.index].block.to_numpy()
    comparisons={}
    for name in families.columns:
        if name!='fly_sparse_memory': comparisons[name]=paired((families.fly_sparse_memory-families[name]).to_numpy(),blocks,cfg)
    totals={}
    for family in ['fly_sparse_memory','dense_memory','fly_no_memory']:
        individual=[float(matrix[f'{family}_{seed}'].sum()) for seed in cfg['seeds']]
        totals[family]={'mean_net_pips':float(np.mean(individual)),'individual_net_pips':individual,'min':min(individual),'max':max(individual)}
    for name in ['linear_memory_0','flat','probe_hold','momentum_probe']:totals[name]={'mean_net_pips':float(matrix[name].sum())}
    dump(out/'comparison.json',{'seed_mean_is_descriptive_not_a_selected_policy':True,'family_totals':totals,'fly_minus_comparator':comparisons})
    # Same saved actions, one additional 0.1 pip per unit turnover.
    stress=d.assign(stress_pips=d.pnl_pips-.1*d.turnover).groupby('model').stress_pips.sum().to_dict()
    dump(out/'cost_sensitivity.json',{'status':'post-run diagnostic; same actions, double per-unit slippage, no retraining','net_pips':stress})
    fig,axes=plt.subplots(1,2,figsize=(13,5),layout='constrained')
    times=meta.set_index('episode').loc[families.index].time
    for name in ['fly_sparse_memory','dense_memory','fly_no_memory','linear_memory_0','momentum_probe','probe_hold']:
        axes[0].plot(times,families[name].cumsum(),label=name.replace('_',' '),lw=1.2)
    axes[0].axhline(0,color='gray',lw=.8)
    axes[0].set(title='Forward-year replay: cumulative net outcome',ylabel='Position-weighted pips (not account return)')
    axes[0].legend(fontsize=7)
    names=list(comparisons)
    means=np.array([comparisons[n]['mean_pips_per_episode'] for n in names])
    ci=np.array([comparisons[n]['ci95'] for n in names])
    axes[1].errorbar(means,np.arange(len(names)),xerr=[means-ci[:,0],ci[:,1]-means],fmt='o',capsize=3)
    axes[1].axvline(0,color='gray',lw=.8)
    axes[1].set(yticks=np.arange(len(names)),yticklabels=[n.replace('_',' ') for n in names],title='Fly seed mean minus comparator: 95% interval',xlabel='Net pips per episode')
    fig.suptitle('Offline long/flat agents | annual training cutoffs | sparse fly-inspired prototype')
    fig.savefig(out/'summary.png',dpi=150);plt.close(fig)
    dump(out/'verification.json',{'all_action_cashflows_replayed':len(s),'independent_raw_quote_episodes':len(sample),
                                  'test_data_perturbation_training_invariance_architectures':4,'nonoverlap_and_line_causality':True,
                                  'source_and_snapshot_hashes_match':True,'unit_tests_passed':5,'report_sha256':digest(Path(__file__))})
    (out/'source_snapshot'/Path(__file__).name).write_bytes(Path(__file__).read_bytes())
    print(json.dumps({'totals':totals,'comparisons':comparisons},indent=2))


if __name__=='__main__':main()
