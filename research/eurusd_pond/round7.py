"""Offline finite-horizon long/flat agents; fly-inspired, not a connectome model."""
import argparse
import json
import pickle

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from .backtest import ROOT, HERE, dump, digest, load_data, wilder_atr
from .effective_trendlines import structures
from .round3 import aggregate_h1, value

FEATURES = ['distance', 'slope4', 'ret1', 'ret3', 'range', 'body', 'upper_wick', 'lower_wick',
            'touch4', 'retreat4', 'age', 'spread', 'hour_sin', 'hour_cos']


def build_data(h, m, cfg):
    line_cfg = json.loads((HERE / 'round3.json').read_text())
    snapshots, _ = structures(h, line_cfg)
    h1 = aggregate_h1(m)
    atr = wilder_atr(h, 14)
    coverage = h.full.rolling(21).sum().eq(21).to_numpy()
    h4pos = h.decision_time.searchsorted(h1.decision_time, side='right') - 1
    x, mids, fees, scales, meta = [], [], [], [], []
    audit = {'near_line_candidates': 0, 'future_coverage_excluded': 0, 'past_coverage_excluded': 0}
    busy_until = pd.Timestamp('2000-01-01', tz='UTC')
    horizon, context = cfg['horizon'], cfg['context']
    for j in range(context + 3, len(h1) - horizon):
        t = h1.decision_time.iloc[j]
        if t.year < 2016 or not 7 <= t.hour <= 12 or t <= busy_until:
            continue
        k = h4pos[j]
        if k < 200 or not coverage[k] or not h1.full.iloc[j] or not np.isfinite(atr.iloc[k]):
            continue
        line = next((v for v in snapshots[k][1] if v['kind'] == 'trend'), None)
        if line is None:
            continue
        scale = float(atr.iloc[k])
        distance = (value(line, t) - h1.close.iloc[j]) / scale
        if not 0 < distance <= cfg['near_atr']:
            continue
        audit['near_line_candidates'] += 1
        past = h1.iloc[j - context - 3:j + 1]
        if not past.full.all() or not (past.decision_time.diff().dropna() == pd.Timedelta(hours=1)).all():
            audit['past_coverage_excluded'] += 1
            continue
        future = h1.iloc[j:j + horizon + 1]
        times = pd.date_range(t, periods=horizon + 1, freq='1h')
        exec_times = times + pd.Timedelta(minutes=15)
        locs = m.index.get_indexer(exec_times)
        if (locs < 0).any() or not future.full.all() or not np.array_equal(future.decision_time.to_numpy(), times.to_numpy()) or times[-1].year != t.year:
            audit['future_coverage_excluded'] += 1
            continue
        seq = []
        for z in range(j - context, j + horizon):
            c = h1.iloc[z]
            history = h1.iloc[z - 3:z + 1]
            walls = np.array([value(line, when) for when in history.decision_time])
            # These historical geometric readings use only prices already observed
            # at the task start; the line is then held fixed for this task.
            hit = history.high.to_numpy() >= walls - .02 * scale
            q = m.iloc[m.index.get_loc(c.decision_time - pd.Timedelta(minutes=15))]
            seq.append([(value(line, c.decision_time) - c.close) / scale, line['slope'] * 4 / scale,
                        (c.close - h1.close.iloc[z - 1]) / scale, (c.close - h1.close.iloc[z - 3]) / scale,
                        (c.high - c.low) / scale, (c.close - c.open) / scale,
                        (c.high - max(c.open, c.close)) / scale, (min(c.open, c.close) - c.low) / scale,
                        hit.mean(), float(np.mean(np.where(hit, (history.high - history.close) / scale, 0))),
                        min(20, (c.decision_time - pd.Timestamp(line['born_time'])).total_seconds() / 86400),
                        (q.a_close - q.b_close) / scale, np.sin(2 * np.pi * c.decision_time.hour / 24), np.cos(2 * np.pi * c.decision_time.hour / 24)])
        execution = m.iloc[locs]
        mid = (execution.a_open.to_numpy() + execution.b_open.to_numpy()) / 2
        cost = (execution.a_open.to_numpy() - execution.b_open.to_numpy()) / 2 + cfg['slippage_pips_per_unit'] * .0001
        x.append(seq); mids.append(mid); fees.append(cost); scales.append(scale)
        meta.append({'episode': len(meta), 'time': str(t), 'end': str(exec_times[-1]), 'year': t.year,
                     'line_id': line['id'], 'line_born': line['born_time'], 'h1_bar': j,
                     'block': int((t - pd.Timestamp('2015-01-01', tz='UTC')).total_seconds() // (28 * 86400))})
        busy_until = exec_times[-1]
    arrays = dict(x=np.array(x), mid=np.array(mids), fee=np.array(fees), atr=np.array(scales))
    assert np.isfinite(arrays['x']).all()
    return arrays, pd.DataFrame(meta), audit


def encode(x, kind, seed, cfg):
    if kind == 'linear_memory':
        response = x
    else:
        rng = np.random.default_rng(seed)
        n = cfg['units']; dim = x.shape[-1]
        if kind.startswith('fly'):
            weights = np.zeros((dim, n))
            for i in range(n):
                indices = rng.choice(dim, cfg['fan_in'], replace=False)
                weights[indices, i] = rng.normal(size=cfg['fan_in']) / np.sqrt(cfg['fan_in'])
            drive = x @ weights
            winners = np.argpartition(drive, -cfg['winners'], axis=-1)[..., -cfg['winners']:]
            response = np.zeros_like(drive)
            np.put_along_axis(response, winners, np.sqrt(n / cfg['winners']), axis=-1)
        else:
            response = np.tanh(x @ (rng.normal(size=(dim, n)) / np.sqrt(dim)))
    trace = np.zeros_like(response)
    for step in range(response.shape[1]):
        trace[:, step] = (cfg['trace_decay'] * trace[:, step - 1] if step else 0) + (1 - cfg['trace_decay']) * response[:, step]
    output = response if kind == 'fly_no_memory' else np.concatenate([response, trace], axis=-1)
    return output[:, cfg['context']:]


def immediate(mid, fee, scale, step, cfg):
    positions = np.array(cfg['positions'])
    movement = (mid[:, step + 1] - mid[:, step]) / scale
    reward = positions[None, None, :] * movement[:, None, None] - fee[:, step, None, None] / scale[:, None, None] * np.abs(positions[:, None] - positions[None, :])[None]
    reward -= cfg['holding_penalty'] * positions[None, None, :] ** 2
    if step == cfg['horizon'] - 1:
        reward -= fee[:, step + 1, None, None] / scale[:, None, None] * positions[None, None, :]
    return reward


def fit_agent(data, train, kind, seed, cfg):
    scaler = StandardScaler().fit(data['x'][train].reshape(-1, len(FEATURES)))
    standardized = np.clip(scaler.transform(data['x'].reshape(-1, len(FEATURES))).reshape(data['x'].shape), -5, 5)
    z = encode(standardized, kind, seed, cfg)
    encoded_scaler = StandardScaler().fit(z[train].reshape(-1, z.shape[-1]))
    z = encoded_scaler.transform(z.reshape(-1, z.shape[-1])).reshape(z.shape)
    models = [None] * cfg['horizon']
    future_value = np.zeros((len(train), len(cfg['positions'])))
    for step in reversed(range(cfg['horizon'])):
        target = immediate(data['mid'][train], data['fee'][train], data['atr'][train], step, cfg)
        target += future_value[:, None, :]
        model = Ridge(alpha=cfg['ridge_alpha']).fit(z[train, step], target.reshape(len(train), -1))
        models[step] = model
        future_value = model.predict(z[train, step]).reshape(len(train), 3, 3).max(axis=2)
    return z, {'models': models, 'input_scaler': scaler, 'encoded_scaler': encoded_scaler, 'kind': kind, 'seed': seed}


def rollout(data, meta, indices, name, cfg, z=None, fitted=None):
    records, steps = [], []
    positions = np.array(cfg['positions'])
    for i in indices:
        state = 0; total = 0.; cost_total = 0.; entries = 0; turnover = 0.; hold = 0.
        for step in range(cfg['horizon']):
            if fitted is not None:
                values = fitted['models'][step].predict(z[i:i + 1, step]).reshape(3, 3)
                action = int(np.argmax(values[state]))
            elif name == 'flat': action = 0
            elif name == 'probe_hold': action = 1
            else:
                obs = data['x'][i, cfg['context'] + step]
                action = 1 if obs[2] > 0 and (obs[0] > 0 or state > 0) else 0
            old, new = positions[state], positions[action]
            change = abs(new - old)
            cost = change * data['fee'][i, step]
            if step == cfg['horizon'] - 1:
                cost += new * data['fee'][i, step + 1]
            pnl = new * (data['mid'][i, step + 1] - data['mid'][i, step]) - cost
            entries += int(new > 0 and old == 0); turnover += change
            hold += new; total += pnl; cost_total += cost
            steps.append({'model': name, 'episode': int(i), 'step': step, 'previous': old, 'target': new,
                          'pnl_pips': pnl / .0001, 'cost_pips': cost / .0001})
            state = action
        turnover += positions[state]
        records.append({'model': name, 'episode': int(i), 'year': int(meta.year.iloc[i]), 'block': int(meta.block.iloc[i]),
                        'pnl_pips': total / .0001, 'cost_pips': cost_total / .0001, 'reward': total / data['atr'][i] - cfg['holding_penalty'] * sum(s['target'] ** 2 for s in steps[-cfg['horizon']:]),
                        'entries': entries, 'turnover': turnover, 'position_hours': hold})
    return records, steps


def metrics(d, steps):
    curve = steps.pnl_pips.cumsum().to_numpy()
    peaks = np.maximum.accumulate(np.r_[0., curve])[1:]
    return {'episodes': len(d), 'net_pips': float(d.pnl_pips.sum()), 'cost_pips': float(d.cost_pips.sum()),
            'gross_pips': float((d.pnl_pips + d.cost_pips).sum()), 'mean_pips': float(d.pnl_pips.mean()),
            'max_drawdown_pips_hourly_mid': float(np.max(peaks - curve)), 'entries': int(d.entries.sum()),
            'participation': float((d.entries > 0).mean()), 'position_hours': float(d.position_hours.sum()),
            'mean_learning_reward': float(d.reward.mean())}


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--run-id', required=True); args = parser.parse_args()
    cfg = json.loads((HERE / 'round7.json').read_text())
    out = ROOT / 'artifacts/eurusd_pond' / args.run_id; out.mkdir(parents=True, exist_ok=False)
    dump(out / 'config.json', cfg); (out / 'source_snapshot').mkdir(); (out / 'models').mkdir()
    files = [HERE / n for n in ['round7.py','round7.json','ROUND7_SETUP.md','test_round7.py','effective_trendlines.py','round3.py','round3.json','backtest.py']]
    for f in files: (out / 'source_snapshot' / f.name).write_bytes(f.read_bytes())
    h, m, audit = load_data(ROOT / cfg['source'])
    data, meta, coverage = build_data(h, m, cfg)
    np.savez_compressed(out / 'episodes.npz', **data); meta.to_csv(out / 'episodes.csv', index=False)
    dump(out / 'data_audit.json', {'raw': audit, 'coverage': coverage, 'episodes_by_year': {str(k): int(v) for k,v in meta.groupby('year').size().items()}, 'features': FEATURES})
    records, steps, folds = [], [], []
    kinds = ['linear_memory','fly_sparse_memory','dense_memory','fly_no_memory']
    for year in cfg['test_years']:
        train = np.flatnonzero(meta.year.to_numpy() < year); test = np.flatnonzero(meta.year.to_numpy() == year)
        assert pd.to_datetime(meta.end.iloc[train], utc=True).max() < pd.Timestamp(f'{year}-01-01', tz='UTC')
        folds.append({'year': year, 'train': len(train), 'test': len(test), 'train_end': meta.end.iloc[train[-1]], 'test_start': meta.time.iloc[test[0]]})
        for kind in kinds:
            for seed in (cfg['seeds'] if kind != 'linear_memory' else [0]):
                name = f'{kind}_{seed}'
                z, fitted = fit_agent(data, train, kind, seed, cfg)
                with (out / 'models' / f'{name}_{year}.pkl').open('wb') as file: pickle.dump(fitted, file)
                a,b = rollout(data, meta, test, name, cfg, z, fitted); records.extend(a); steps.extend(b)
        for name in ['flat','probe_hold','momentum_probe']:
            a,b = rollout(data, meta, test, name, cfg); records.extend(a); steps.extend(b)
        print(f'Completed {year}: train={len(train)}, test={len(test)}', flush=True)
    d, s = pd.DataFrame(records), pd.DataFrame(steps)
    d.to_csv(out / 'rewards.csv.gz', index=False); s.to_csv(out / 'actions.csv.gz', index=False)
    results = {name: metrics(g, s[s.model == name]) for name,g in d.groupby('model')}
    annual = {name: {str(y): metrics(g, s[(s.model == name) & s.episode.isin(g.episode)]) for y,g in group.groupby('year')} for name,group in d.groupby('model')}
    dump(out / 'results.json', results); dump(out / 'annual.json', annual); dump(out / 'folds.json', folds)
    dump(out / 'manifest.json', {'source_hashes': audit['source_hashes'], 'code_hashes': {f.name:digest(f) for f in files}, 'created_utc':str(pd.Timestamp.now(tz='UTC'))})
    print(json.dumps(results, indent=2))


if __name__ == '__main__': main()
