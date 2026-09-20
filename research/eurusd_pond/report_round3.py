"""Audit and visualize the H4-line/H1-pond study, including fixed-date examples."""
import argparse
import json
import os

import numpy as np
import pandas as pd

from .backtest import ROOT, HERE, digest, dump, read_candles
from .round3 import hours, summarize


def verify(events, h4, h1, cfg):
    assert not events.event_id.duplicated().any()
    assert (events.upper > events.price).all() and (events.lower < events.price).all()
    for side in ["upper", "lower"]:
        assert (events[f"{side}_born_bar"] <= events.h4_bar).all()
    sample = events.sample(n=min(300, len(events)), random_state=cfg["seed"])
    for e in sample.itertuples():
        start = hours(e.decision_time)
        for side in ["upper", "lower"]:
            ident = getattr(e, f"{side}_id")
            a = int(ident.split("_")[1])
            is_high = ident.split("_")[0].endswith("1") and "-" not in ident.split("_")[0]
            pa = h4.high.iloc[a] if is_high else h4.low.iloc[a]
            assert h4.decision_time.iloc[a + 1] <= e.decision_time
            if ident[0] == "T":
                pb = max(h4.open.iloc[a + 1], h4.close.iloc[a + 1]) if is_high else min(h4.open.iloc[a + 1], h4.close.iloc[a + 1])
                slope = (pb - pa) / (hours(h4.decision_time.iloc[a + 1]) - hours(h4.decision_time.iloc[a]))
                expected = pb + slope * (start - hours(h4.decision_time.iloc[a + 1]))
            else:
                expected = pa
            np.testing.assert_allclose(expected, getattr(e, side), atol=1e-12, rtol=0)
        # Independently replay the H4 close contract using stored initial geometry.
        for prefix, moving in [("dynamic", True), ("frozen", False)]:
            up_count = low_count = 0
            label, driven = "none", False
            for j in range(e.h4_bar + 1, e.h4_bar + cfg["forecast_h4"] + 1):
                dt = hours(h4.decision_time.iloc[j]) - start
                up = e.upper + (e.upper_slope * dt if moving else 0)
                lo = e.lower + (e.lower_slope * dt if moving else 0)
                close = h4.close.iloc[j]
                if lo >= up:
                    label = "collapse"
                    break
                up_count = up_count + 1 if close > up else 0
                low_count = low_count + 1 if close < lo else 0
                if up_count >= 2 or low_count >= 2:
                    sign = 1 if up_count >= 2 else -1
                    label = "upper" if sign == 1 else "lower"
                    driven = sign * (close - e.price) / e.atr >= cfg["price_driven_min_atr"]
                    break
            assert label == getattr(e, f"{prefix}_label")
            assert driven == getattr(e, f"{prefix}_price_driven")
        if e.next_h1_available:
            nxt = h1.iloc[e.h1_bar + 1]
            assert nxt.decision_time - e.decision_time == pd.Timedelta(hours=1)
            np.testing.assert_allclose((nxt.close - e.price) / e.atr, e.next_move_atr, atol=1e-12)
    return len(sample)


def candles(ax, d, width_hours):
    import matplotlib.dates as md
    from matplotlib.patches import Rectangle
    for c in d.itertuples():
        x = md.date2num(c.decision_time)
        color = "#149c86" if c.close >= c.open else "#d95555"
        ax.plot([x, x], [c.low, c.high], color=color, linewidth=.8)
        ax.add_patch(Rectangle((x - width_hours / 48 * .7, min(c.open, c.close)), width_hours / 24 * .7,
                               max(abs(c.open - c.close), .000005), color=color, linewidth=.5))
    ax.xaxis_date()
    ax.xaxis.set_major_formatter(md.DateFormatter("%m-%d %Hh", tz=pd.Timestamp("2020-01-01", tz="UTC").tz))
    ax.grid(alpha=.2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    args = parser.parse_args()
    run = ROOT / args.run
    cfg = json.loads((run / "config.json").read_text())
    r = json.loads((run / "results.json").read_text())
    s = json.loads((run / "supplement_results.json").read_text())
    manifest = json.loads((run / "manifest.json").read_text())
    for name, expected in manifest["code_hashes"].items():
        assert digest(run / "source_snapshot" / name) == expected
    for name, expected in manifest["source_hashes"].items():
        assert digest(ROOT / cfg["source"] / name) == expected
    events = pd.read_csv(run / "events.csv.gz", parse_dates=["decision_time", "label_end"], float_precision="round_trip")
    h1 = pd.read_csv(run / "h1.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    h4 = read_candles(ROOT / cfg["source"] / "h4_bid.csv.gz")
    h4["decision_time"] = h4.index + pd.Timedelta(hours=4)
    checked = verify(events, h4, h1, cfg)
    mixed = events[events.kind != "horizontal_only"]
    continuous = events[(events.label_end - events.decision_time) <= pd.Timedelta(hours=24)]
    continuous_results = summarize(continuous, cfg)
    dump(run / "no_session_gap_sensitivity.json", continuous_results)
    qualified = mixed[(mixed.larger_side != 0) & (mixed.move_side != 0)]
    np.testing.assert_allclose((qualified.larger_side == qualified.move_side).mean(), r["room"]["toward_larger_room"]["mean"])
    dump(run / "verification.json", {"events_checked": checked, "checks": ["source_snapshot_hashes", "data_hashes", "unique_candidates", "inside_at_origin", "H4_anchor_availability", "independent_line_projection", "independent_H4_outcomes", "next_H1_moves", "direction_rate_recomputed"], "report_hash": digest(HERE / "report_round3.py")})

    os.environ.setdefault("MPLCONFIGDIR", "/private/tmp/quantbrain-pond-mpl")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.8), constrained_layout=True)
    direction = r["room"]["toward_larger_room"]
    unique = r["unique_pond_room"]["toward_larger_room"]
    selected = r["room"]["conditional_still_inside"]
    for i, v in enumerate([direction, unique, selected]):
        axes[0].bar(i, v["mean"] * 100, color="#d17e38" if i == 2 else "#276d9d")
        axes[0].errorbar(i, v["mean"] * 100, yerr=[[(v["mean"] - v["ci95"][0]) * 100], [(v["ci95"][1] - v["mean"]) * 100]], color="black", capsize=4)
    axes[0].axhline(50, color="gray", linestyle="--")
    axes[0].set(xticks=[0, 1, 2], xticklabels=["All eligible", "First per pond", "Still inside\n(future-conditioned)"], ylim=(0, 85), ylabel="Next H1 moves toward larger room (%)", title="Small unconditional directional tendency")
    groups = [r["crowding"][k] for k in ["crowded", "not_crowded"]]
    bottom = np.zeros(2)
    for name, vals, color in [("Price-driven exit", [g["price_driven_exit_rate"] for g in groups], "#276d9d"),
                              ("Other confirmed exit", [g["confirmed_exit_rate"] - g["price_driven_exit_rate"] for g in groups], "#96b6c7"),
                              ("Geometric collapse", [g["collapse_rate"] for g in groups], "#d17e38"),
                              ("No event", [g["no_event_rate"] for g in groups], "#d5d5d5")]:
        values = np.array(vals) * 100
        axes[1].bar([0, 1], values, bottom=bottom, label=name, color=color)
        bottom += values
    axes[1].set(xticks=[0, 1], xticklabels=["Crowded", "Not crowded"], ylabel="Percent of starting states", title="H4 confirmation competes with collapse")
    axes[1].legend(fontsize=7)
    for i, key in enumerate(["crowded", "not_crowded"]):
        axes[2].bar(i - .18, s[key]["first_departure_rate"] * 100, .35, color="#96b6c7", label="Any first departure" if i == 0 else None)
        axes[2].bar(i + .18, s[key]["price_driven_first_departure_rate"] * 100, .35, color="#276d9d", label="With price movement" if i == 0 else None)
    axes[2].set(xticks=[0, 1], xticklabels=["Crowded", "Not crowded"], ylim=(0, 105), ylabel="Percent", title="H1 first departure (post-result diagnostic)")
    axes[2].legend(fontsize=8)
    fig.suptitle("EURUSD | H4 trendline + pivot ponds observed on H1 | historical mechanism study", fontsize=13)
    fig.savefig(run / "summary.png", dpi=160)
    plt.close(fig)

    examples = []
    for day in cfg["example_dates"]:
        start_day = pd.Timestamp(day, tz="UTC")
        candidates = mixed[(mixed.decision_time >= start_day) & (mixed.decision_time < start_day + pd.Timedelta(days=1))]
        if candidates.empty:
            examples.append({"date": day, "status": "no eligible mixed pond on specified date"})
            continue
        e = candidates.iloc[-1]
        t = e.decision_time
        left, right = t - pd.Timedelta(hours=96), e.label_end
        fig, axs = plt.subplots(2, 1, figsize=(13, 8), sharex=True, constrained_layout=True)
        for ax, data, duration, title in [(axs[0], h4, 4, "H4: anchors known by the yellow decision line"), (axs[1], h1, 1, "H1: same lines projected using UTC elapsed time")]:
            view = data[(data.decision_time >= left) & (data.decision_time <= right)]
            candles(ax, view, duration)
            for side, color in [("upper", "#d02e2e"), ("lower", "#276d9d")]:
                ident = e[f"{side}_id"]
                pivot = int(ident.split("_")[1])
                first = max(left, h4.decision_time.iloc[pivot])
                grid = pd.date_range(first, right, freq="1h")
                values = e[side] + e[f"{side}_slope"] * np.array([hours(x) - hours(t) for x in grid])
                ax.plot(grid, values, color=color, linewidth=1.7, label=f"{side}: {ident}")
                if ident[0] == "T":
                    pa = h4.high.iloc[pivot] if side == "upper" else h4.low.iloc[pivot]
                    pb = e[f"{side}_anchor_price"]
                    ax.scatter([h4.decision_time.iloc[pivot], h4.decision_time.iloc[pivot + 1]], [pa, pb], color=color, s=25, zorder=5)
                    for label, tm, price in [("A", h4.decision_time.iloc[pivot], pa), ("B", h4.decision_time.iloc[pivot + 1], pb)]:
                        ax.annotate(label, (tm, price), xytext=(4, 5), textcoords="offset points", color=color)
            ax.axvline(t, color="#ba9600", linestyle="--", label="Decision; future on right")
            ax.scatter([t], [e.price], color="black", s=22, zorder=5)
            pad = max((view.high.max() - view.low.min()) * .12, .0005)
            ax.set(ylim=(view.low.min() - pad, view.high.max() + pad), title=title, ylabel="EURUSD bid")
            ax.legend(fontsize=8, loc="upper left")
        fig.suptitle(f"Fixed-date example {day} | event {e.event_id} | UTC calendar projection, weekend gaps retained", fontsize=11)
        fig.savefig(run / f"example_{day}.png", dpi=160)
        plt.close(fig)
        examples.append({"date": day, "status": "plotted", "event_id": int(e.event_id), "decision_time": str(t), "upper_id": e.upper_id, "lower_id": e.lower_id, "file": f"example_{day}.png"})
    dump(run / "examples.json", examples)
    links = "\n".join(f"- [{x['date']} 图例]({x['file']})：候选 {x['event_id']}，{x['decision_time']}。" if x["status"] == "plotted" else f"- {x['date']}：当天无合格混合池塘。" for x in examples)
    text = f"""# 第三轮：价格会向池塘内的大空间移动吗？

运行 `{run.name}`，探索性历史机制研究，无交易收益或果蝇模型。将局部 H4 极值与下一根 K 线实体边缘连接，再与已确认水平高低点组成池塘，投影到 H1。具体操作化见研究目录 `ROUND3_SETUP.md`。

## 样本与方向

2018–2026 年（2026 至九月初）共 {r['mixed']['n']:,} 个至少含一条斜线的池塘时点，{r['unique_ponds']['n']:,} 个不同上下边界组合。初始价格在池塘内是入选条件，本身不是支持假设的证据。

- 空间差和下一小时运动达到预设阈值的 {direction['n']:,} 条记录，占混合候选 {r['room']['qualified_fraction']:.2%}。
- 走向空间较大一侧：**{direction['mean']:.2%}**，28 日块 95% 区间 [{direction['ci95'][0]:.2%}, {direction['ci95'][1]:.2%}]。
- 同块无关联边际参考为 {r['room']['independent_marginals_reference']:.2%}，超过参考 {r['room']['excess_over_reference']['mean']*100:.2f} 个百分点。该参考是描述统计，不是实时模型。
- 每个池塘组合只取第一次：**{unique['mean']:.2%}**，区间 [{unique['ci95'][0]:.2%}, {unique['ci95'][1]:.2%}]；额外优势的区间跨零。
- 如果事后只挑下一小时仍在池塘里的记录，比例升到 **{selected['mean']:.2%}**。这包含未来筛选偏差，不能作为事前预测能力，可能解释肉眼看图时觉得多数路径都在寻找空间。

最多看到很弱的均值回归式方向倾向，无法据此断言“价格通常主动寻找最大逃生空间”。重复候选不是独立样本。

## 拥挤、离开与几何闭合

拥挤预定义为宽度 ≤1 ATR、按已有斜率四小时后宽度减半或更小。边界身份与斜率在候选建立时固定，未来新线不回写；这研究的是当前池塘的前景，不是完整模拟不断换线后的跨池塘路径。

- 拥挤时点 {r['crowding']['crowded']['n']:,} 个，其中 {r['crowding']['crowded']['collapse_rate']:.2%} 在两根 H4 确认离开前，先发生两边界交叉。
- 拥挤意味着几何闭合时间最多八小时，两次 H4 确认也可能需要接近八小时。因此主实验的拥挤确认率受竞争事件严重影响，**不能用其低确认率直接反驳“被挤压后先离开”**。
- 全部混合样本：H4 确认离开 {r['mixed']['confirmed_exit_rate']:.2%}，伴随至少 0.25 ATR 同向位移的离开 {r['mixed']['price_driven_exit_rate']:.2%}，几何闭合 {r['mixed']['collapse_rate']:.2%}。

为排查确认延迟，在主结果已知后登记补充合同 `ROUND3_SUPPLEMENT.md`，使用同一候选检查第一次 H1 收盘离开，仍不使 H4 线失效：

| 初始状态 | H1 首次离开率 | 伴随 ≥0.25 ATR 位移的首次离开率 |
|---|---:|---:|
| 拥挤 | {s['crowded']['first_departure_rate']:.2%} | {s['crowded']['price_driven_first_departure_rate']:.2%} |
| 非拥挤 | {s['not_crowded']['first_departure_rate']:.2%} | {s['not_crowded']['price_driven_first_departure_rate']:.2%} |

初始不拥挤不代表离开时不拥挤。检查伴随位移的第一次 H1 离开之前一个 H1 收盘，仍有 **{s['all']['fraction_price_departures_not_crowded_immediately_before']:.2%}** 不满足这套拥挤条件；其当时宽度中位数 {s['all']['median_predeparture_width_atr']:.2f} ATR。这不支持把“先耗尽空间”作为当前定义下的必要条件，但仍不能观察离开前一小时内的精细过程。

同时，冻结初始上下边界、使斜率为零后，全样本 H1 首次离开率为 {s['all']['frozen_first_departure_rate']:.2%}，动态边界为 {s['all']['first_departure_rate']:.2%}。不能把移动边界产生的越线自动解释为市场受到压力。

## 留在池塘与穿刺

补充统计中，紧接下一小时的收盘留在原动态池塘内为 {s['all']['next_h1_inside_rate']:.2%}；每个池塘只取第一次为 {s['unique_ponds']['next_h1_inside_rate']:.2%}。两者不证明边界有因果阻挡。

按 H1 收盘横坐标处的线判断该柱 high/low 穿刺，{s['all']['next_h1_pierces']:,} 条发生穿刺，其中收盘回到池塘的比例为 {s['all']['close_inside_given_pierce']:.2%}。这是图表近似，小时内线在移动，不能据此推断逐笔触线先后，也不是针对同一根线连续测试的完整策略。

## 实现假设与限制

“最近局部高点”本轮用严格的一左一右确认；新同向高低点立即替换同向旧斜线，旧线不复活。水平位每侧最多 20 个、250 根 H4 寿命。这些操作化可能比用户人工选点更频繁、线更陡，也使很多池塘迅速交叉。应先核对图例，不将统计推广到所有手绘结构。

均线尚未加入，本轮按用户这次要求只用趋势线和前期高低点。没有参数搜索。全部历史已在此前研究中查看；区间是历史块重采样而非未来保证。H4 的两根收盘确认与 H1 首次离开在报告中严格分开。

本实现按 UTC 日历时间延伸斜线，停盘期间仍移动；若用户的平台把周末压缩，画线投影可能不同。事后增加仅包含未来六根 H4 在 24 小时内结束的日内连续窗口敏感性检查，保留 {continuous_results['mixed']['n']:,} 个混合时点：大空间方向比例为 {continuous_results['room']['toward_larger_room']['mean']:.2%}，只取每个池塘第一次为 {continuous_results['unique_pond_room']['toward_larger_room']['mean']:.2%}，拥挤样本先几何闭合仍占 {continuous_results['crowding']['crowded']['collapse_rate']:.2%}。见 `no_session_gap_sensitivity.json`。这不替代对画线时钟的进一步确认。

## 图例与核验

以下日期在主运行前固定，各取当天最后一个合格混合池塘；图上仅展示该候选的上下两条边界、A/B 锚点和真实 K 线。未来部分延伸的是决策时已知投影，不宣称之后仍然是最新有效线。

三个固定日期都是周五。首次绘图的未来 24 日历小时窗口恰好没有开市 K 线，检查后保持日期与候选不变，将显示范围扩至标签窗口末，展示随后六根实际 H4，并保留周末空白。

{links}

七项主实验测试通过；补充首次离开时序检查通过。随机 {checked} 个候选从原始 H4 独立重算锚点、时间投影、动态/冻结标签，并核对 H1 下一步运动，全部一致。运行前代码与协议已快照，见 `verification.json`、`manifest.json`、`source_snapshot/`。

```bash
python -m unittest research.eurusd_pond.test_round3 -v
python -m research.eurusd_pond.round3 --run-id NEW_ROUND3_ID
python -m research.eurusd_pond.supplement_round3 artifacts/eurusd_pond/NEW_ROUND3_ID
python -m research.eurusd_pond.report_round3 artifacts/eurusd_pond/NEW_ROUND3_ID
```

![汇总](summary.png)
"""
    (run / "REPORT.md").write_text(text)
    print(f"Verified {checked} candidates and generated summary plus {len([x for x in examples if x['status']=='plotted'])} fixed-date examples.")


if __name__ == "__main__":
    main()
