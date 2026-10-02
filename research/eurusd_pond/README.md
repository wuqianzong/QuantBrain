# EURUSD 池塘、风场与果蝇回路研究

建立日期：2026-09-18。状态：已完成七轮 OANDA 历史验证；第七轮加入果蝇启发稀疏记忆智能体，尚未使用真实果蝇连接组。

第七轮将“试探—持有—撤退”做成离线做多/空仓任务，按年训练并评价 2022–2026 的 446 段行情。果蝇启发模型三个种子均亏损，未显示明确超越普通模型或去记忆版本的优势；成本和高入场频率是主要诊断线索。见[第七轮实验与结果](RESULTS_ROUND7.md)。

第六轮检验穿刺收回和触线反转：新趋势线的 H1 穿刺收回率 33.82%，历史 OHLC 随机对照 33.90%；形态后 1/3 小时未见明确额外内移，H4 形态补查亦近似。水平高低点有较小的触线反转差异，仍需新数据验证。见[第六轮结果](RESULTS_ROUND6.md)。

最新第五轮按用户修订：保留局部高低点 A，跳过相对原 A 的内包柱，以有效 B 的影线极值连线；上下行线可以同时围出三角。重算真实下一小时留存 76.35%，历史随机 75.55%；首次池塘差异区间跨零。见[新画法与第五轮结果](RESULTS_ROUND5.md)。

首轮发现：边界距离和宽度能改善区间退出概率预测，但完整池塘动态特征未进一步改善；简单交易诊断在点差与滑点后亏损。见 [首轮结果](RESULTS_ROUND1.md)。

第二轮发现：在 9,636 组匹配中，滚动高低点触碰后的回退率与普通价位近似，尚未检测到额外阻挡效应；线性与浅层非线性模型均没有稳定的池塘动态增益。见 [第二轮结果](RESULTS_ROUND2.md)。

用户随后澄清池塘应由 A 极值→B 实体边缘的 H4 斜线及前期水平高低点构成。第三轮按此重新实现、投影到 H1：多数下一小时收盘仍在池塘内，但走向大空间侧仅约 51%，首次池塘约 50.6%；空间耗尽才离开的假设尚未证实。见 [第三轮结果与图例](RESULTS_ROUND3.md)。前两轮结论不代表这套新结构。

## 研究动机

第四轮随机路径对照：真实下一小时留存 70.61%，过去片段对照 69.69%，相差 +0.92 个百分点；每个池塘首次观察时为 64.50% 对 64.54%，未见差异。模拟波动偏大，不能把约 70% 留存直接当作最省力原则的证据。见[第四轮结果](RESULTS_ROUND4.md)。

用户在 EURUSD H4 上观察到：价格像在池塘中游动，前期高低点、支撑阻力和均线像边界；价格在边界间移动，有时在空间收窄后突破，进入另一个区间。其他时间框架似乎也存在类似形态。

研究设想是将当时可观察的行情编码为动态“场”，再检验果蝇导航回路是否能够整合这些线索，预测区间退出方向。池塘和风场是建模类比，不是已证实的市场物理定律；不能把“无路可逃才突破”直接写成必然规则。

## 两个独立问题

1. 池塘表示：边界、区间压缩、触碰与回撤等特征，是否具有样本外预测力？
2. 果蝇增益：使用相同信息时，连接图谱或导航回路是否优于简单模型和随机网络？

先验证第一个问题。无论第二个问题结果如何，都单独保留第一阶段的结论。

## 初始范围

- 标的：EURUSD；主周期：H4；每根完整 H4 收盘后作出预测。
- 首要任务：未来 6 根 H4 内先退出上边界、先退出下边界，还是未退出的概率。
- 后续任务：区分首次穿越与持续突破；检验 D1 环境、H1 接近过程能否增加信息。
- 初始产物：事件概率及验证报告；精确路径预测和交易策略属于后续阶段。
- 果蝇候选：先研究可解释的导航子回路；完整脑模拟不是第一阶段前提。

## 文件导航

- [实验协议](PROTOCOL.md)：数据、边界、标签、对照与验证规则。
- [研究日志](RESEARCH_LOG.md)：决定、待办、运行记录和结论。
- [参考资料](REFERENCES.md)：市场机制、生物回路与既有原型。
- [首轮实施合同](ROUND1_SETUP.md)与 [配置](round1.json)：冻结的实现细节与协议补充。
- [首轮结果](RESULTS_ROUND1.md)：结论、限制与产物链接。
- [第二轮合同](ROUND2_SETUP.md)、[配置](round2.json)与[结果](RESULTS_ROUND2.md)：普通价位对照和触碰后行为。
- [第三轮合同](ROUND3_SETUP.md)、[配置](round3.json)、[补充合同](ROUND3_SUPPLEMENT.md)与[结果](RESULTS_ROUND3.md)：H4 斜线、H1 空间方向与池塘闭合。
- [第四轮合同](ROUND4_SETUP.md)、[配置](round4.json)与[结果](RESULTS_ROUND4.md)：同池塘随机路径、时间推进和价格移动。
- [第五轮合同](ROUND5_SETUP.md)与[结果](RESULTS_ROUND5.md)：有效 K 线、极值锚点与双趋势线三角。
- [第六轮合同](ROUND6_SETUP.md)与[结果](RESULTS_ROUND6.md)：M15 穿刺、H1 收回和后续方向，以及 H4 形态补查。
- [第七轮合同](ROUND7_SETUP.md)、[参数](round7.json)与[结果](RESULTS_ROUND7.md)：稀疏感知和时间记忆的离线行动智能体。

## 项目布局

研究说明和后续代码放在 `research/eurusd_pond/`。未来生成的数据、模型和报告统一放在项目已经忽略的 `artifacts/eurusd_pond/`，每次运行使用独立运行目录和清单。原始数据优先从项目现有数据中只读复用，实际路径和适用性需要审计后确定。

## 复现

从项目根目录，在具备 numpy、pandas、scipy、scikit-learn、matplotlib 的 Python 环境运行：

```bash
python -m unittest research.eurusd_pond.test_backtest -v
python -m research.eurusd_pond.backtest --run-id NEW_RUN_ID
python -m research.eurusd_pond.report artifacts/eurusd_pond/NEW_RUN_ID
```

`report.py` 是首轮固定合同的报告生成器，结论文本对应本次实验；设计后续实验时需一起更新。运行目录拒绝覆盖。输入路径在 `round1.json` 中配置；数据不会自动下载。现有交易策略和生产模型未改动。

本次安装 scikit-learn 的隔离环境位于 `/private/tmp/quantbrain-pond-venv/`，可用其中的 `bin/python` 执行以上命令。临时环境可能被系统清理；重建时版本见运行清单。

第二轮复现（使用新的运行 ID）：

```bash
python -m unittest research.eurusd_pond.test_round2 -v
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 python -m research.eurusd_pond.round2 --run-id NEW_ROUND2_ID
python -m research.eurusd_pond.report_round2 artifacts/eurusd_pond/NEW_ROUND2_ID
```

第三轮复现：

```bash
python -m unittest research.eurusd_pond.test_round3 -v
python -m research.eurusd_pond.round3 --run-id NEW_ROUND3_ID
python -m research.eurusd_pond.supplement_round3 artifacts/eurusd_pond/NEW_ROUND3_ID
python -m research.eurusd_pond.report_round3 artifacts/eurusd_pond/NEW_ROUND3_ID
```

第四轮复现（`round4.json` 指向已完成的第三轮数据）：

```bash
python -m unittest research.eurusd_pond.test_round4 -v
python -m research.eurusd_pond.round4 --run-id NEW_ROUND4_ID
python -m research.eurusd_pond.report_round4 artifacts/eurusd_pond/NEW_ROUND4_ID
```
