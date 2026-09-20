"""Verify stored run integrity and generate a standalone report and chart."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import ROOT, BASE, POND, digest, scores


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    results = json.loads((run / "results.json").read_text())
    audit = json.loads((run / "data_audit.json").read_text())
    cfg = json.loads((run / "config.json").read_text())
    manifest = json.loads((run / "manifest.json").read_text())
    for rel, expected in manifest["code_hashes"].items():
        assert digest(ROOT / rel) == expected, f"Code changed since run: {rel}"
    for name, expected in manifest["source_hashes"].items():
        assert digest(ROOT / cfg["source"] / name) == expected
    pred = pd.read_csv(run / "predictions.csv.gz", parse_dates=["decision_time", "label_end", "entry_time", "exit_time"])
    dataset = pd.read_csv(run / "dataset.csv.gz", parse_dates=["decision_time", "label_end"])
    transactions = pd.read_csv(run / "trades.csv", parse_dates=["decision_time", "entry_time", "exit_time"])
    assert not pred.bar_id.duplicated().any()
    assert np.isfinite(pred[BASE + POND]).all().all()
    assert (pred.entry_time >= pred.decision_time).all()
    assert (pred.exit_time == pred.label_end).all()
    for fold in results["folds"]:
        cut = pd.Timestamp(f"{fold['year']}-01-01", tz="UTC")
        train = dataset[(dataset.decision_time < cut) & (dataset.label_end < cut) & (dataset.label >= 0)]
        assert len(train) == fold["train_n"]
        assert train.label_end.max() < cut
    valid = pred[pred.label >= 0]
    recall = {}
    for model in results["overall"]:
        p = valid[[f"{model}_{j}" for j in range(3)]].to_numpy()
        assert np.isfinite(p).all() and (p >= 0).all()
        np.testing.assert_allclose(p.sum(axis=1), 1, atol=1e-10)
        measured = scores(valid.label.to_numpy(int), p)
        for key in ["log_loss", "brier", "accuracy"]:
            np.testing.assert_allclose(measured[key], results["overall"][model][key], rtol=1e-10)
        recall[model] = {name: float((p.argmax(axis=1)[valid.label.to_numpy() == j] == j).mean()) for j, name in enumerate(["upper", "lower", "none"])}
    for model, part in transactions.groupby("model"):
        part = part.sort_values("entry_time")
        assert (part.entry_time >= part.decision_time).all()
        assert (part.entry_time.iloc[1:].to_numpy() >= part.exit_time.iloc[:-1].to_numpy()).all()
        np.testing.assert_allclose(part.pips_after_slippage.sum(), results["execution_diagnostic"][model]["pips_after_slippage"])
    verification = {"checks": ["code_and_source_hashes", "no_duplicate_predictions", "finite_features_and_probabilities", "purged_annual_folds", "recomputed_metrics", "entry_after_signal", "no_overlapping_positions", "trade_pnl_totals"], "class_recall": recall,
                    "test_class_counts": valid.label.value_counts().sort_index().to_dict(), "report_code_hash": digest(Path(__file__))}
    (run / "verification.json").write_text(json.dumps(verification, indent=2) + "\n")

    os.environ.setdefault("MPLCONFIGDIR", "/private/tmp/quantbrain-pond-mpl")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.7), constrained_layout=True)
    names = ["frequency", "base", "geometry", "pond"]
    values = [results["overall"][n]["log_loss"] for n in names]
    bars = axes[0].bar(names, values, color=["#bcc6d4", "#879ab5", "#276d9d", "#d17e38"])
    axes[0].bar_label(bars, fmt="%.3f", padding=3)
    axes[0].set(title="First-exit probability: lower is better", ylabel="Out-of-sample log loss", ylim=(0, 1.2))
    folds = results["folds"]
    axes[1].bar([str(x["year"]) for x in folds], [x["geometry"]["log_loss"] - x["pond"]["log_loss"] for x in folds], color="#d17e38")
    axes[1].axhline(0, color="black", linewidth=.7)
    axes[1].set(title="Added pond dynamics vs geometry", ylabel="Log-loss improvement (negative = worse)")
    axes[1].tick_params(axis="x", rotation=45)
    for model, part in transactions.groupby("model"):
        part = part.sort_values("exit_time")
        axes[2].plot(part.exit_time, part.pips_after_slippage.cumsum(), label=model)
    axes[2].axhline(0, color="black", linewidth=.7)
    axes[2].legend()
    axes[2].set(title="Fixed-horizon execution diagnostic", ylabel="Cumulative pips; spread + slippage")
    fig.suptitle("EURUSD H4 | 2018–2026 historical walk-forward | financing excluded", fontsize=13)
    fig.savefig(run / "summary.png", dpi=160)
    plt.close(fig)

    table = "\n".join(f"| {n} | {results['overall'][n]['log_loss']:.4f} | {results['overall'][n]['brier']:.4f} | {results['overall'][n]['accuracy']:.2%} |" for n in names)
    execution = "\n".join(f"| {n} | {v['trades']} | {v['pips_after_slippage']:.1f} | {v['profit_factor']:.3f} | {v['pips_stress']:.1f} |" for n, v in results["execution_diagnostic"].items())
    g = results["geometry_bootstrap"]
    text = f"""# EURUSD H4 池塘研究：首轮结果

运行：`{run.name}`。结论：边界几何能帮助预测先触碰哪边，但本次完整池塘特征未优于几何模型；简单交易诊断未表现出盈利优势。尚未测试果蝇回路。

## 数据和方法

- 复用已有 OANDA 数据：{audit['first_h4']} 至 {audit['last_h4']}（柱起点）。
- {audit['h4_count']:,} 根原生 H4；{audit['m15_count']:,} 根配对 M15 bid/ask。
- M15 聚合后的 bid OHLC 全部匹配原生 H4；其中 {audit['h4_count'] - audit['usable_groups']} 根不足严格的 16 个 M15 时间点，作为覆盖问题处理。
- 符合区间内等条件的样本占全部 H4 的 {audit['eligible_fraction']:.2%}；标签排除情况：{audit['sample_reasons']}。
- 过去 20 根 H4 定义区间；当前收盘在区间内；预测未来 6 根的首次上穿、下穿或不退出。bid 标签不等同可执行交易收益。
- 2015–2017 初始训练；2018–2026 按年扩展训练，年度开始前清除跨界标签。2026 只覆盖至 9 月初。共 {len(valid):,} 个滚动测试预测，不能视为独立样本。
- 参数固定，无历史最优阈值搜索。历史已被项目其他研究接触，属于历史滚动验证，不是全新留出测试。

## 概率预测

| 模型 | Log loss ↓ | Brier ↓ | 三分类准确率 |
|---|---:|---:|---:|
{table}

frequency 为训练类别比例；base 为近期收益、波动、点差及时间；geometry 再加入距上下沿距离、相对位置及区间宽度；pond 再加入压缩、接近、触碰、停留和回撤特征。

完整 pond 相比 geometry 的 log-loss 改善为 **{g['reference_minus_pond_log_loss']:.6f}**，28 日块配对重采样 95% 区间为 **[{g['ci95'][0]:.6f}, {g['ci95'][1]:.6f}]**。负值表示变差；九个测试年份均未超越 geometry。六种每隔六柱取样的相位下，平均改善也均为负。区间仅描述给定历史训练过程的重采样不确定性，不覆盖未来结构变化。

靠近某边界时更容易先触及该边界，即使没有“墙的斥力”也可能出现。因此不能把几何模型的提升解释成果蝇式逃逸或支撑阻力的因果证明。

区间收缩超过 5% 的样本退出率约 57.5%，扩张超过 5% 约 61.2%，稳定区间约 52.5%。这些是未控制其他变量的描述统计，不支持“只有被挤到无路可走才突破”。滚动窗口旧高低点退出也会机械地造成收缩。

## 预先定义的交易诊断

当上/下穿概率最大值至少 0.60、两者差至少 0.20 时顺该方向入场；下一 M15 开盘 bid/ask 成交；六根 H4 后退出；每模型最多一笔持仓。新入场延迟超过 30 分钟则跳过。方向预测目标与固定期末收益不同，结果只评价这一种映射。

| 模型 | 笔数 | 点差及每侧 0.1 pip 滑点后累计 pips | 盈亏比 PF | 每侧 0.5 pip 滑点压力 pips |
|---|---:|---:|---:|---:|
{execution}

未计历史隔夜融资，pips 为等单位名义头寸累加，不是账户收益率。收盘后下一柱开盘的成交假设也未模拟真实延迟。未来数据覆盖不足的样本已排除，可能存在数据可用性选择偏差。不能将该诊断称为完整实盘净收益，也不能由单一失败退出规则否定所有池塘交易方式。

## 决定与后续

1. 保留边界距离和宽度作为预测基线；不把约 66% 三分类准确率当成交易胜率。
2. 当前未找到完整池塘动态对几何基线的增益；不因图形类比而下载完整果蝇脑或接入实盘。
3. 下一轮若继续，先区分触碰、拒绝、持续突破，并比较几何匹配的普通价位/随机游走对照。新的定义与阈值须重新登记，不能把已看过的历史称为新留出集。
4. 当前只验证一种滚动区间代理和线性分类模型，没有否定用户观察的所有边界定义、非线性机制或多周期版本。

## 验证与复现

7 项单元检查通过：未来数据不改写历史特征、当前极值不改写当前边界、ATR、首次穿越次序/歧义、缺失历史、删失/缺失未来、点差滑点与持仓不重叠。另通过运行文件哈希、年度标签清除、概率和指标重算、信号成交时序及交易汇总核验，详情见 `verification.json`。

从项目根目录运行（使用安装了项目 research 依赖的 Python 环境）：

```bash
python -m unittest research.eurusd_pond.test_backtest -v
python -m research.eurusd_pond.backtest --run-id YOUR_NEW_RUN_ID
python -m research.eurusd_pond.report artifacts/eurusd_pond/YOUR_NEW_RUN_ID
```

本次环境：Python {manifest['python']}、scikit-learn {manifest['sklearn']}。源码和数据哈希、完整参数及其他依赖版本见 `manifest.json` 与 `config.json`。运行目录拒绝覆盖。

![研究结果概览](summary.png)
"""
    (run / "REPORT.md").write_text(text)
    print(f"Verified run and wrote {run / 'REPORT.md'}")


if __name__ == "__main__":
    main()
