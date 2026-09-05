import pandas as pd
import numpy as np
import xgboost as xgb
import optuna
from optuna.samplers import TPESampler
import json
import warnings

# 忽略 XGBoost 运行时的常规警告
warnings.filterwarnings("ignore")

# 引入原有系统的数据加载与评估模块
# 注意：你需要确保 FEATURE_WHITELIST 已经更新为最新的 8 因子列表
from train_trend_following_engine import (
    load_and_engineer_data,
    calculate_institutional_weights,
    calculate_year_metrics,
    audit_master_brain_performance
)

# 强制覆盖为最新实际输出的 8 因子白名单
FEATURE_WHITELIST = [
    'H1_IBB_Breach', 
    'H1_Vol_Change', 
    'H4_DI_Cap', 
    'H4_ADX_Main', 
    'MTF_Spatial_Deviation', 
    'H4_Trend_Persistence', 
    'H1_Spatiotemporal_Efficiency', 
    'H1_Momentum_Acceleration'
]

# --- 改造后的 WFA 函数 (静默模式，专为 Optuna 设计) ---
def run_wfa_for_optuna(df, params, start_test_year=2021):
    years = sorted(df['Year'].unique())
    if max(years) < start_test_year: return False, 0.0

    cumulative_pnl_stream = []
    
    for test_year in range(start_test_year, max(years) + 1):
        train_mask = df['Year'] < test_year
        test_mask = df['Year'] == test_year
        if not test_mask.any(): continue

        df_test_sorted = df[test_mask].sort_values('raw_date', ascending=True)
        
        X_train_full = df[train_mask][FEATURE_WHITELIST]
        y_train_full = df.loc[train_mask, 'LABEL']
        dates_train = df.loc[train_mask, 'raw_date']
        
        X_test = df_test_sorted[FEATURE_WHITELIST]
        y_test = df_test_sorted['LABEL']
        
        weights_train = calculate_institutional_weights(dates_train)

        val_size = int(len(X_train_full) * 0.15)
        train_size = len(X_train_full) - val_size
        
        X_t_sub = X_train_full.iloc[:train_size]
        X_val   = X_train_full.iloc[train_size:]
        y_t_sub = y_train_full.iloc[:train_size]
        y_val   = y_train_full.iloc[train_size:]
        w_t_sub = weights_train.iloc[:train_size]
        w_val   = weights_train.iloc[train_size:]

        ratio = float(np.sum(y_t_sub == 0)) / np.sum(y_t_sub == 1) if np.sum(y_t_sub == 1) > 0 else 1.0

        model = xgb.XGBClassifier(
            eval_metric='logloss',
            scale_pos_weight=ratio,
            **params
        )

        model.fit(
            X_t_sub, y_t_sub,
            sample_weight=w_t_sub,
            eval_set=[(X_val, y_val)],
            sample_weight_eval_set=[w_val],
            verbose=False
        )
        
        preds_proba = model.predict_proba(X_test)[:, 1]
        preds = (preds_proba >= 0.5).astype(int) 
        
        m = calculate_year_metrics(preds, y_test)
        
        # 【Optuna 剪枝逻辑】
        # 安全红线：任何一年出现灾难性亏损，立刻判断为不合格
        if m['pf'] < 0.8 or m['mar'] < 0.5:
            return False, 0.0
            
        cumulative_pnl_stream.extend(m['pnl_stream'])

    # WFA 全部走完，计算总 PF
    total_gross_profit = sum([x for x in cumulative_pnl_stream if x > 0])
    total_gross_loss = abs(sum([x for x in cumulative_pnl_stream if x < 0]))
    cum_pf = total_gross_profit / total_gross_loss if total_gross_loss > 0 else 0.0
    
    return True, cum_pf

# --- Optuna 目标函数 ---
def objective(trial, df):
    # 1. 定义搜索空间 (解除约束，治愈欠拟合)
    params = {
        "n_estimators": trial.suggest_int("n_estimators", 500, 2000, step=100),
        "learning_rate": trial.suggest_float("learning_rate", 1e-3, 5e-2, log=True),
        "max_depth": trial.suggest_int("max_depth", 3, 7),
        "min_child_weight": trial.suggest_int("min_child_weight", 1, 5),
        "gamma": trial.suggest_float("gamma", 0.0, 0.2),
        "subsample": trial.suggest_float("subsample", 0.6, 0.9),
        "colsample_bytree": trial.suggest_float("colsample_bytree", 0.6, 1.0),
        "early_stopping_rounds": 50
    }
    
    # 2. 运行 WFA 验证
    passed, cum_pf = run_wfa_for_optuna(df, params)
    
    # 3. 剪枝处理
    if not passed:
        # 如果未通过安全红线，抛出异常告诉 Optuna 放弃这个分支
        raise optuna.TrialPruned()
        
    return cum_pf

def main():
    print("=== QUANTBRAIN OPTUNA HYPERPARAMETER TUNING ===")
    
    # 由于环境可能未安装 optuna，请确保提前运行 `pip install optuna`
    
    # 加载全量数据
    df = load_and_engineer_data()
    if df.empty: return
    
    print(f"\n[*] Data Loaded: {len(df)} samples. Starting Optuna Optimization...")
    print("[*] Objective: Maximize WFA Cumulative Profit Factor (2021-2025)")
    print("[*] Note: Trials failing the safety net (PF < 0.8 in any year) will be pruned.\n")
    
    # 创建 Optuna Study
    study = optuna.create_study(
        direction="maximize", 
        sampler=TPESampler(seed=42),
        pruner=optuna.pruners.MedianPruner(n_warmup_steps=10)
    )
    
    # 执行优化，推荐跑 150 次
    # 将 df 通过 lambda 表达式传入 objective
    study.optimize(lambda trial: objective(trial, df), n_trials=150)
    
    print("\n" + "="*50)
    print("🏆 OPTIMIZATION COMPLETE 🏆")
    print("="*50)
    
    best_trial = study.best_trial
    print(f"Best Cumulative PF: {best_trial.value:.3f}")
    print("Best Parameters:")
    for key, value in best_trial.params.items():
        print(f"    '{key}': {value},")
    print("="*50)
    
    # --- 执行最终的全周期 Audit ---
    print("\n[*] Training Master Brain with Best Parameters for Final Audit...")
    
    best_params = best_trial.params
    best_params["early_stopping_rounds"] = 50
    
    X_full = df[FEATURE_WHITELIST]
    y_full = df['LABEL']
    dates_full = df['raw_date']
    weights_full = calculate_institutional_weights(dates_full)
    
    val_size = int(len(X_full) * 0.15)
    train_size = len(X_full) - val_size
    
    X_t = X_full.iloc[:train_size]
    X_v = X_full.iloc[train_size:]
    y_t = y_full.iloc[:train_size]
    y_v = y_full.iloc[train_size:]
    w_t = weights_full.iloc[:train_size]
    w_v = weights_full.iloc[train_size:]
    
    ratio = float(np.sum(y_t == 0)) / np.sum(y_t == 1) if np.sum(y_t == 1) > 0 else 1.0
    
    master_model = xgb.XGBClassifier(
        eval_metric='logloss',
        scale_pos_weight=ratio,
        **best_params
    )
    
    master_model.fit(
        X_t, y_t,
        sample_weight=w_t,
        eval_set=[(X_v, y_v)],
        sample_weight_eval_set=[w_v],
        verbose=False
    )
    
    print("\n")
    # 调用原有的性能审计函数输出最终全周期表现
    audit_master_brain_performance(master_model, df)

if __name__ == "__main__":
    main()