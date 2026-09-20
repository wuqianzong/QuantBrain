"""Audit round-two outputs and produce a reproducible report and figure."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import ROOT, digest, dump, read_candles
from .round2 import GEOM, DYNAMIC, MODEL_NAMES, chronological_train, score


def independent_labels(sample, raw, cfg):
    """Separate scalar replay against raw M15 data, not the label function."""
    checked = 0
    for event in sample.itertuples():
        future = raw.loc[(raw.index >= event.decision_time) & (raw.index < event.label_end)]
        assert len(future) == cfg["required_future_h4"] * 16
        touch = None
        for k, candle in enumerate(future.iloc[:cfg["touch_h4_horizon"] * 16].itertuples()):
            if (event.side == 1 and candle.high >= event.level) or (event.side == -1 and candle.low <= event.level):
                touch = k
                break
        label, immediate = 0, False
        if touch is not None:
            label = 3
            for k, price in enumerate(future.close.iloc[touch:touch + cfg["post_touch_m15_closes"]]):
                displacement = event.side * (price - event.level) / event.atr
                if displacement >= cfg["response_distance_atr"]:
                    label, immediate = 1, k == 0
                    break
                if displacement <= -cfg["response_distance_atr"]:
                    label, immediate = 2, k == 0
                    break
        assert label == event.label, (event.event_id, label, event.label)
        assert (-1 if touch is None else touch) == event.touch_m15_offset
        assert immediate == event.immediate_response
        checked += 1
    return checked


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    cfg = json.loads((run / "config.json").read_text())
    source_cfg = json.loads((run / "feature_config.json").read_text())
    manifest = json.loads((run / "manifest.json").read_text())
    matched = json.loads((run / "matched_results.json").read_text())
    prediction = json.loads((run / "prediction_results.json").read_text())
    audit = json.loads((run / "data_audit.json").read_text())
    for name, expected in manifest["code_hashes"].items():
        assert digest(run / "source_snapshot" / name) == expected
    for name, expected in manifest["source_hashes"].items():
        assert digest(ROOT / source_cfg["source"] / name) == expected
    assert digest(run / "config.json") == manifest["config_hash"]
    events = pd.read_csv(run / "events.csv.gz", parse_dates=["decision_time", "label_end"])
    pred = pd.read_csv(run / "predictions.csv.gz", parse_dates=["decision_time", "label_end"])
    pairs = pd.read_csv(run / "matched_pairs.csv")
    assert not events.event_id.duplicated().any() and not pred.event_id.duplicated().any()
    assert np.isfinite(events[GEOM + DYNAMIC]).all().all()
    real = events[events.kind == "real"]
    assert len(pred) == len(real[real.year.between(cfg["first_test_year"], cfg["last_test_year"])])
    for fold in prediction["folds"]:
        train = chronological_train(real, fold["year"])
        assert len(train) == fold["train_n"]
        assert str(train.label_end.max()) == fold["train_label_end_max"]
    for name in MODEL_NAMES:
        p = pred[[f"{name}_{j}" for j in range(4)]].to_numpy()
        assert (p >= 0).all() and np.isfinite(p).all()
        np.testing.assert_allclose(p.sum(axis=1), 1, atol=1e-10)
        measured = score(pred.label.to_numpy(int), p)
        for metric in ["log_loss", "brier", "accuracy"]:
            np.testing.assert_allclose(measured[metric], prediction["overall"][name][metric], rtol=1e-10)
    lookup = events.set_index("event_id")
    r, c = lookup.loc[pairs.real_id].reset_index(drop=True), lookup.loc[pairs.control_id].reset_index(drop=True)
    assert not pairs.real_id.duplicated().any()
    assert r.kind.eq("real").all() and c.kind.eq("control").all()
    assert (r.bar_id != c.bar_id).all()
    for key in ["year", "block", "side"]:
        assert (r[key] == c[key]).all()
    for key, tolerance in cfg["match_calipers"].items():
        assert (r[key] - c[key]).abs().max() <= tolerance + 1e-8
    for frame, name in [(r, "real"), (c, "control")]:
        actual = float((frame.label == 2).sum() / (frame.label != 0).sum())
        np.testing.assert_allclose(actual, matched["metrics"]["conditional_rejection"][name])
    # Include every outcome and both level types, plus all rare immediate responses up to the cap.
    sample = events.groupby(["kind", "label"], group_keys=False).sample(n=50, random_state=cfg["seed"])
    immediate = events[events.immediate_response].head(30)
    sample = pd.concat([sample, immediate]).drop_duplicates("event_id")
    raw = read_candles(ROOT / source_cfg["source"] / "m15_bid.csv.gz")
    checked = independent_labels(sample, raw, cfg)
    touched_real = real[real.label != 0]
    verification = {"checks": ["frozen_source_and_data_hashes", "config_hash", "prediction_coverage", "purged_training_labels", "recomputed_probability_scores", "matching_group_and_calipers", "matching_different_decision_times", "recomputed_primary_rate", "independent_raw_m15_label_replay"],
                    "labels_replayed": checked, "immediate_real_responses": int(touched_real.immediate_response.sum()),
                    "touched_real_count": len(touched_real), "report_code_hash": digest(Path(__file__))}
    dump(run / "verification.json", verification)

    os.environ.setdefault("MPLCONFIGDIR", "/private/tmp/quantbrain-pond-mpl")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.8), constrained_layout=True)
    keys = ["touch_rate", "conditional_rejection", "conditional_continuation"]
    x = np.arange(3)
    for shift, key, label, color in [(-.18, "real", "Rolling high/low", "#276d9d"), (.18, "control", "Matched displaced level", "#d17e38")]:
        bars = axes[0].bar(x + shift, [matched["metrics"][m][key] * 100 for m in keys], .35, label=label, color=color)
        axes[0].bar_label(bars, fmt="%.1f", padding=3)
    axes[0].set(xticks=x, xticklabels=["Touch", "Reject | touch", "Continue | touch"], ylabel="Percent", ylim=(0, 65), title="Matched levels: observed event rates")
    axes[0].legend(fontsize=8)
    models = ["geometry_lr", "dynamic_lr", "geometry_hgb", "dynamic_hgb"]
    bars = axes[1].bar(np.arange(4), [prediction["overall"][n]["log_loss"] for n in models], color=["#276d9d", "#d17e38"] * 2)
    axes[1].bar_label(bars, fmt="%.3f", padding=3)
    axes[1].set(xticks=np.arange(4), xticklabels=["LR\ngeometry", "LR\n+ dynamics", "HGB\ngeometry", "HGB\n+ dynamics"], ylabel="Log loss (lower is better)", ylim=(0, 1.12), title="Four-outcome prediction")
    for j, kind in enumerate(["lr", "hgb"]):
        v = prediction["dynamic_increment"][kind]
        center = v["geometry_minus_dynamic_log_loss"]
        axes[2].errorbar(center, j, xerr=[[center - v["ci95"][0]], [v["ci95"][1] - center]], fmt="o", capsize=5, color="#276d9d" if j == 0 else "#d17e38")
    axes[2].axvline(0, color="black", linewidth=.8)
    axes[2].set(yticks=[0, 1], yticklabels=["Logistic", "Gradient boosting"], ylim=(-.6, 1.6), xlabel="Log-loss improvement; negative = worse", title="Added dynamics: 95% block intervals")
    fig.suptitle("EURUSD H4 round 2 | 2018–2026 exploratory walk-forward | no trading P&L", fontsize=13)
    fig.savefig(run / "summary.png", dpi=160)
    plt.close(fig)

    primary = matched["metrics"]["conditional_rejection"]
    mechanism = "本轮未检测到额外回退效应" if primary["ci95"][0] <= 0 <= primary["ci95"][1] else "本轮存在历史条件差异，仍需排除混杂"
    increment_text = []
    for kind, label in [("lr", "逻辑回归"), ("hgb", "浅层梯度提升")]:
        v = prediction["dynamic_increment"][kind]
        increment_text.append(f"- {label}：增加动态特征的 log-loss 改善 {v['geometry_minus_dynamic_log_loss']:.6f}，95% 块区间 [{v['ci95'][0]:.6f}, {v['ci95'][1]:.6f}]；{v['positive_years']}/{len(prediction['folds'])} 个年度改善。")
    rows = "\n".join(f"| {n} | {v['log_loss']:.4f} | {v['brier']:.4f} | {v['accuracy']:.2%} |" for n, v in prediction["overall"].items())
    match_rows = "\n".join(f"| {name} | {v['real']:.2%} | {v['control']:.2%} | {v['real_minus_control']*100:+.2f} | [{v['ci95'][0]*100:+.2f}, {v['ci95'][1]*100:+.2f}] |" for name, v in matched["metrics"].items())
    balance_rows = "\n".join(f"| {n} | {v['mean_absolute_difference']:.4f} | {v['standardized_mean_difference']:.4f} |" for n, v in matched["balance"].items())
    conditional_rows = "\n".join(f"| {n} | {v['conditional_log_loss']:.4f} |" for n, v in prediction["conditional_on_touch_descriptive"].items())
    text = f"""# 第二轮结果：滚动边界是否具有额外阻挡作用？

运行 ID：`{run.name}`。{mechanism}。对照和预测结果只适用于当前二十柱滚动极值定义，不能外推到所有支撑阻力。

## 方法与样本

复用第一轮原生 OANDA H4、M15 数据和历史覆盖检查，2015 年起训练、2018–2026 按年测试。六根 H4 内触碰后，从该 M15 收盘起观察 64 个收盘，先向外到达 0.5 ATR 为延续，先向内到达 0.5 ATR 为回退，其余为未决；六柱内未触碰单列。冻结 ATR 和价位，预测在触碰前 H4 收盘作出。

共 {len(events):,} 条真实/普通价位事件，{len(real):,} 条真实边界候选，{len(pred):,} 条年度测试预测。未来覆盖排除：{audit['exclusions']}。因两侧候选和观察窗口重叠，条数不是独立样本数。

普通价位是真实边界内外移动 0.5 ATR 的价位。它们在不同候选时间上按方向、同年度同 28 日块、距离、近期定向收益和相对波动匹配。匹配只用当时已知变量；这是回顾性机制对照，不能作为实时控制器，也不构成严格因果试验。

## 匹配结果

保留 {matched['pairs']:,}/{matched['eligible_real']:,} 条测试真实候选（{matched['retention']:.2%}），使用 {matched['unique_controls']:,} 个唯一对照，最多复用 {matched['max_control_reuse']} 次。同块重采样保持对照复用及局部窗口重叠；区间不涵盖跨块的全部依赖或未测混杂。

| 指标 | 真实滚动边界 | 普通价位 | 差值，百分点 | 差值 95% 区间，百分点 |
|---|---:|---:|---:|---:|
{match_rows}

主指标是触碰条件下回退率：{primary['real']:.2%} 对 {primary['control']:.2%}，差 {primary['real_minus_control']*100:+.2f} 个百分点，区间 [{primary['ci95'][0]*100:+.2f}, {primary['ci95'][1]*100:+.2f}]。区间跨零只说明没有检测到差异，不等于证明完全相同。

| 匹配变量 | 平均绝对差 | 标准化均值差 |
|---|---:|---:|
{balance_rows}

匹配改善了可观测变量可比性，但条件回退率仍受是否触碰的选择影响，普通价位可能与其他结构重合，未匹配候选也不能外推。滚动极值和人工识别的结构高低点并非同一定义。

## 滚动预测

| 模型 | Log loss ↓ | Brier ↓ | 四分类准确率 |
|---|---:|---:|---:|
{rows}

geometry 使用距离、区间宽度和基础行情状态，dynamic 额外使用挤压、接近、触碰、停留与回撤。lr 为逻辑回归，hgb 为固定配置浅层梯度提升。训练只使用标签观察期已在当年开始前结束的事件；无参数搜索和随机早停。

{chr(10).join(increment_text)}

这里的准确率不是交易胜率。触碰后事件是另一种标签合同，其误差数值不能与第一轮三分类直接比较。真实已触碰事件中有 {verification['immediate_real_responses']} 条在触碰柱收盘即确认结果，占 {verification['immediate_real_responses']/verification['touched_real_count']:.2%}；不能假设事后看到这些结果还能在触碰价入场。

只在已发生触碰的测试样本中，将原先预测的延续/回退/未决概率重新归一化，不重新拟合，得到下面的描述性诊断。这不是在触碰时重新预测的模型，也不是独立实验：

| 模型 | 已触碰条件下 log loss ↓ |
|---|---:|
{conditional_rows}

此诊断帮助区分“预测是否会触碰”和“预测触碰后的响应”，避免仅由距离决定的触碰概率掩盖后一个任务的困难。

## 解释与下一步

当前应保留简单几何模型作为基线。没有稳定的动态增益，不能用本轮结果作为接入果蝇网络或部署交易的依据。本轮不运行交易 P&L，也没有下载果蝇连接图谱。

若继续，更有信息量的是改变边界定义并重新登记实验，例如只用已经确认的结构高低点、控制重复事件和边界年龄；也可以先对少量用户认为典型的图形做因果标注，检查滚动二十柱极值是否忠实表达其观察。不能根据这些历史结果反复改阈值，再声称获得独立证据。

## 验证、限制与复现

- 七项第二轮单元检查通过，覆盖事件次序、立即确认、窗口截止、方向对称、匹配与标签无关、卡尺及年度标签清除。
- 抽取各类别与两种价位、包含立即确认样本，共 {checked} 条标签，另用逐柱标量算法从原始 M15 独立回放，全部一致。
- 运行快照/数据哈希、预测覆盖、概率重算、训练分区和所有匹配约束通过核验，见 `verification.json`。
- 历史已在第一轮及其他研究中使用；此轮是探索性历史验证，不是全新样本。没有检验所有非线性模型、其他周期、均线边界或真实订单流。

```bash
python -m unittest research.eurusd_pond.test_round2 -v
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 python -m research.eurusd_pond.round2 --run-id NEW_ROUND2_ID
python -m research.eurusd_pond.report_round2 artifacts/eurusd_pond/NEW_ROUND2_ID
```

`source_snapshot/` 保留运行前的完整实现、测试及协议；`manifest.json` 记录依赖和数据哈希。运行目录拒绝覆盖。

![第二轮结果图](summary.png)
"""
    (run / "REPORT.md").write_text(text)
    print(f"Verified {checked} labels; wrote {run / 'REPORT.md'}")


if __name__ == "__main__":
    main()
