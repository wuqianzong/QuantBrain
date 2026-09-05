import pandas as pd
import numpy as np
import json
# 导入训练脚本中的数据加载函数，确保数据源完全对齐
from train_trend_following_engine import load_and_engineer_data

# --- PHASE 2 AUDIT CONFIGURATION ---
EXISTING_FEATURES = [
    'H1_IBB_Breach', 'H1_Vol_Change', 'H1_Trend_Start', 
    'H1_Hist_Velocity', 'H4_DI_Cap', 'H4_ADX_Main', 'Flow_Alignment'
]

NEW_FEATURES = [
    'MTF_Spatial_Deviation', 'H4_Trend_Persistence', 
    'H1_Spatiotemporal_Efficiency', 'H1_Momentum_Acceleration'
]

ALL_FEATURES = EXISTING_FEATURES + NEW_FEATURES

IC_THRESHOLD = 0.20
CORR_THRESHOLD = 0.75

def run_factor_audit():
    print("=== 开始执行 Profile 5 Phase 2 特征正交性与有效性审计 ===")
    
    # 1. 加载并清洗特征数据
    df = load_and_engineer_data()
    if df.empty:
        print("❌ 错误: 无法加载训练数据集。")
        return
    
    print(f"[+] 成功载入数据样本: {len(df)} 行")
    
    # 2. 计算各个特征的 IC (Information Coefficient) 
    # 这里使用 Spearman 秩相关系数作为特征与方向标签的相关性度量
    ic_results = {}
    for feat in ALL_FEATURES:
        if feat in df.columns:
            ic_val = df[feat].corr(df['LABEL'], method='spearman')
            ic_results[feat] = ic_val
        else:
            ic_results[feat] = 0.0

    # 3. 执行红线 1 校验: 新特征有效性检查
    print("\n--- 检查红线 1: 新特征有效性 (目标: 至少2个特征 IC > 0.20) ---")
    pass_ic_count = 0
    new_feat_summary = []
    
    for feat in NEW_FEATURES:
        ic = ic_results.get(feat, 0.0)
        abs_ic = abs(ic)
        status = "PASS" if abs_ic >= IC_THRESHOLD else "FAIL"
        if abs_ic >= IC_THRESHOLD:
            pass_ic_count += 1
        new_feat_summary.append(f"    * {feat:<30} | IC: {ic :+0.3f} | 状态: {status}")
        
    for line in new_feat_summary:
        print(line)
        
    ic_verdict = pass_ic_count >= 2
    print(f"--> 红线 1 结论: {'✅ 通过' if ic_verdict else '❌ 失败'} (满足条件的新特征数量: {pass_ic_count}/2)")

    # 4. 执行红线 2 校验: 冗余性与共线性检查
    print(f"\n--- 检查红线 2: 冗余性检查 (共线性阈值: {CORR_THRESHOLD}) ---")
    corr_matrix = df[ALL_FEATURES].corr(method='pearson')
    
    collinearity_alerts = []
    for i in range(len(ALL_FEATURES)):
        for j in range(i + 1, len(ALL_FEATURES)):
            feat_a = ALL_FEATURES[i]
            feat_b = ALL_FEATURES[j]
            corr_val = corr_matrix.loc[feat_a, feat_b]
            
            # 如果涉及新特征，且相关性绝对值超过阈值，记录警报
            if (feat_a in NEW_FEATURES or feat_b in NEW_FEATURES) and abs(corr_val) > CORR_THRESHOLD:
                collinearity_alerts.append((feat_a, feat_b, corr_val))

    if collinearity_alerts:
        print("⚠️ 警告: 发现以下特征间存在高度共线性，可能导致模型过拟合:")
        for fa, fb, cv in collinearity_alerts:
            print(f"    [!] {fa} 与 {fb} 相关性过高: {cv:+0.3f}")
        corr_verdict = False
    else:
        print("    ✅ 未发现高共线性风险，新旧特征间正交性良好。")
        corr_verdict = True
        
    print(f"--> 红线 2 结论: {'✅ 通过' if corr_verdict else '❌ 失败'}")

    # 5. 综合总审计评级 (Global Verdict)
    print("\n" + "="*60)
    if ic_verdict and corr_verdict:
        print("🏆 AUDIT RESULT: PASS (特征通过全量正交审计，授权进入下一步训练)")
    else:
        print("⛔ AUDIT RESULT: FAIL (未满足PRD红线约束，严禁打包上线)")
    print("="*60)

if __name__ == "__main__":
    run_factor_audit()