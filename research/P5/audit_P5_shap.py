import os
import json
import pandas as pd
import numpy as np
import xgboost as xgb
import shap
import matplotlib.pyplot as plt

# 假设你的工程目录结构，复用之前写好的数据加载模块
from train_trend_following_engine import load_and_engineer_data, HYPERPARAMS

# --- 1. PHASE 2 SHAP CONFIGURATION ---
# 严格限定为最新的 9 维精简版特征库
FEATURE_WHITELIST = [
    #'Flow_Alignment',
    'H4_ADX_Main',
    'H4_DI_Cap',
    'H1_Vol_Change',
    'H1_IBB_Breach',
    'MTF_Spatial_Deviation',
    'H4_Trend_Persistence',
    'H1_Spatiotemporal_Efficiency',
    'H1_Momentum_Acceleration'
]

# SHAP OOS 验证集时间起点
OOS_START_YEAR = 2023

def run_shap_audit():
    print("=== QUANTBRAIN MODEL - SHAP FEATURE AUDIT (PHASE 2) ===")
    
    # ---------------------------------------------------------
    # 步骤 A: 加载数据并实施白名单过滤
    # ---------------------------------------------------------
    df = load_and_engineer_data()
    if df.empty:
        print("❌ 错误: 无法加载训练数据集。")
        return
        
    print(f"[+] 原始数据集载入完成: {len(df)} 行 (涵盖 {df['Year'].min()} - {df['Year'].max()})")
    
    # 确保所需特征存在
    missing_cols = [col for col in FEATURE_WHITELIST if col not in df.columns]
    if missing_cols:
        print(f"❌ 严重错误: 数据集缺失白名单特征 {missing_cols}，请检查数据提取逻辑。")
        return
        
    # ---------------------------------------------------------
    # 步骤 B: 划分 In-Sample (训练) 和 Out-of-Sample (验证) 
    # ---------------------------------------------------------
    # 训练集: < 2023
    train_mask = df['Year'] < OOS_START_YEAR
    # SHAP验证集: >= 2023 (真实 OOS 评估)
    oos_mask = df['Year'] >= OOS_START_YEAR
    
    if not oos_mask.any():
        print(f"❌ 错误: 没有找到 >= {OOS_START_YEAR} 的 OOS 数据，无法执行无偏 SHAP 审计。")
        return
        
    X_train = df.loc[train_mask, FEATURE_WHITELIST]
    y_train = df.loc[train_mask, 'LABEL']
    
    X_oos = df.loc[oos_mask, FEATURE_WHITELIST]
    y_oos = df.loc[oos_mask, 'LABEL']
    
    print(f"[*] In-Sample (Training) Size  : {len(X_train)} samples")
    print(f"[*] Out-of-Sample (SHAP) Size  : {len(X_oos)} samples")
    
    # ---------------------------------------------------------
    # 步骤 C: 快速训练基准模型 (Master Brain)
    # ---------------------------------------------------------
    print("[*] 正在基于 In-Sample 数据训练基准树模型...")
    ratio = float(np.sum(y_train == 0)) / np.sum(y_train == 1) if np.sum(y_train == 1) > 0 else 1.0
    
    shap_params = HYPERPARAMS.copy()
    shap_params.pop("early_stopping_rounds", None)
    
    model = xgb.XGBClassifier(
        eval_metric='logloss',
        scale_pos_weight=ratio,
        **shap_params
    )
    model.fit(X_train, y_train, verbose=False)
    print("[+] 基准模型训练完成。")
    
    # ---------------------------------------------------------
    # 步骤 D: 运行 SHAP 分析 (核心交付物)
    # ---------------------------------------------------------
    print("[*] Initializing SHAP TreeExplainer...")
    explainer = shap.TreeExplainer(model)
    
    print("[*] Calculating SHAP values for Out-of-Sample data (this may take a moment)...")
    # 为了避免样本过大导致内存溢出或计算极慢，若 OOS 超过 5000 行，进行均匀采样
    if len(X_oos) > 5000:
        print(f"[*] OOS 样本 ({len(X_oos)}) 较大，随机抽取 5000 个样本计算 SHAP 以保证效率。")
        X_val_sample = X_oos.sample(n=5000, random_state=42)
    else:
        X_val_sample = X_oos
        
    shap_values = explainer.shap_values(X_val_sample)
    
    # 如果输出是二分类，获取正类(做多成功)的 SHAP 值
    if isinstance(shap_values, list):
        shap_values = shap_values[1]
        
    # --- 交付物 1: SHAP Summary Bar Plot (全局绝对重要性) ---
    print("[*] 正在生成 SHAP Global Importance Bar Plot...")
    plt.figure(figsize=(10, 6))
    shap.summary_plot(shap_values, X_val_sample, plot_type="bar", show=False)
    plt.title("SHAP Global Feature Importance (OOS Validation)")
    plt.tight_layout()
    plt.savefig("shap_importance_bar.png", dpi=300, bbox_inches='tight')
    plt.close()
    
    # --- 交付物 2: SHAP Summary Bee Swarm Plot (特征方向与分布) ---
    print("[*] 正在生成 SHAP Bee Swarm Plot...")
    plt.figure(figsize=(10, 6))
    shap.summary_plot(shap_values, X_val_sample, show=False)
    plt.title("SHAP Bee Swarm Plot - Directional Impact (OOS Validation)")
    plt.tight_layout()
    plt.savefig("shap_bee_swarm.png", dpi=300, bbox_inches='tight')
    plt.close()
    
    print("\n[+] SHAP 分析全部完成！")
    print("[+] 输出文件: 'shap_importance_bar.png'")
    print("[+] 输出文件: 'shap_bee_swarm.png'")
    print(">>> 请将上述两张图片回传给 Director 进行白盒审查。")

if __name__ == "__main__":
    run_shap_audit()