import json
import pandas as pd
import numpy as np
import scipy.stats as stats
from strategies.trend_following_engine import TrendFollowingEngine

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
TRAIN_CONFIG = {
    "primary_tf": 16385,    # H1
    "secondary_tf": 16388,  # H4
    "atr_multiplier": 2.0,  # Trend Target
    "time_limit": 48
}

# Define the list of features you want to see in the report.
# These MUST match the keys returned by your Engine's extract_features()
FEATURE_LIST = [
    'H1_Vol_Change',
    'H1_ATR',
    'H4_ATR',
    'H1_Candle_Change',
    'H1_Trend_Start',
    'H1_Trend_Brake',
    'H1_IBB_Breach',
    'H1_IBB_Breach2',
    'MTF_Elasticity',
    'H4_DI_Cap',
    'H4_DI_Diff',
    'H4_Price_Change',
    'H4_Hist_Velocity',
    'H1_Hist_Velocity',          # Your New Feature
    'H4_DI_Floor',      # The Vacuum
    'H4_ADX_Main',      # The Regime
    'Flow_Alignment',   # The Guardrail
    'MTF_Trend_H4',     # Macro Context
    'H1_RSI_Raw',        # Micro Timing
# --- 新增的 Phase 2 时空特征 ---
    'MTF_Spatial_Deviation',         # 空间约束 (均值回归防守)
    'H4_Trend_Persistence',          # 时间约束 (趋势衰老度量)
    'H1_Spatiotemporal_Efficiency',  # 时空做功效率 (KER变体)
    'H1_Momentum_Acceleration'       # 动能二阶导数 (加速度衰减)
]

def load_data():
    """
    AUTO-EXTRACTOR: Uses the live TrendFollowingEngine logic.
    """
    # Initialize YOUR Engine Class
    engine = TrendFollowingEngine(config=TRAIN_CONFIG)
    data = []
    
    print(f"Loading data from {FILE_PATH}...")
    print("Using feature logic from TrendFollowingEngine...")
    
    try:
        with open(FILE_PATH, 'r') as f:
            for line in f:
                try:
                    event = json.loads(line)
                    
                    # --- CALL THE ENGINE ---
                    # This guarantees we audit exactly what the bot sees
                    result = engine.extract_features(event)
                    
                    if not result: continue
                    
                    # Unpack result (feat, direction, price, atr)
                    feat, direction, entry_price, atr = result
                    
                    # Check if all requested features exist in the extraction
                    if not all(k in feat for k in FEATURE_LIST):
                        # Optional: Print warning if a specific feature is missing
                        # missing = [k for k in FEATURE_LIST if k not in feat]
                        # print(f"Missing keys: {missing}") 
                        continue

                    # Generate Label
                    label = engine.generate_label(event, direction, entry_price, atr)
                    
                    # Extract Timestamp for Year-by-Year analysis
                    ts_str = event.get('timestamp')
                    # Fallback if timestamp not at root
                    if not ts_str: 
                        ts_str = event['contexts'][0]['candles'][-2]['time']
                    
                    # Pack the row
                    row = {k: feat[k] for k in FEATURE_LIST}
                    row['LABEL'] = label
                    row['Year'] = pd.to_datetime(ts_str).year
                    
                    data.append(row)

                except (KeyError, IndexError, ValueError, AttributeError):
                    continue
                    
    except FileNotFoundError:
        print(f"Error: {FILE_PATH} not found.")
        return pd.DataFrame()

    df = pd.DataFrame(data)
    if not df.empty:
        df.dropna(inplace=True)
        # Clean infinite values (division by zero protection)
        df.replace([np.inf, -np.inf], np.nan, inplace=True)
        df.dropna(inplace=True)
        
    print(f"Successfully extracted {len(df)} rows.")
    return df

def calculate_ic(df, feature):
    """Spearman Rank Correlation"""
    if len(df) < 10: return 0, 1.0
    # We use Spearman because features might be non-linear
    return stats.spearmanr(df[feature], df['LABEL'])

def run_audit_v2_3():
    df = load_data()
    if df.empty: return

    print("\n" + "="*120)
    print(f"{'INSTITUTIONAL FACTOR AUDIT (v2.3 - Engine Linked)':^120}")
    print("="*120 + "\n")

    results = []
    years = sorted(df['Year'].unique())
    
    for feature in FEATURE_LIST:
        # 1. Global Metrics
        global_ic, _ = calculate_ic(df, feature)
        
        # 2. Year-by-Year IC (Stability Check)
        yearly_ics = []
        for y in years:
            df_y = df[df['Year'] == y]
            if len(df_y) > 10:
                ic_y, _ = calculate_ic(df_y, feature)
            else:
                ic_y = 0.0
            yearly_ics.append(ic_y)
            
        ic_mean = np.mean(yearly_ics)
        ic_std = np.std(yearly_ics)
        ic_ir = ic_mean / (ic_std + 1e-9)
        
        # 3. Monotonicity (Bin Test)
        try:
            # Drop duplicates handles cases where many values are 0
            df['bin'] = pd.qcut(df[feature], 5, labels=False, duplicates='drop')
            bin_stats = df.groupby('bin')['LABEL'].mean()
            if len(bin_stats) > 1:
                monotonicity, _ = stats.pearsonr(bin_stats.index, bin_stats.values)
            else:
                monotonicity = 0.0
        except:
            monotonicity = 0.0

        # 4. Classification
        f_type = "NOISE"
        if abs(ic_mean) > 0.02:
            if abs(ic_ir) > 0.5: f_type = "ALPHA (Stable)"
            else: f_type = "ALPHA (Volatile)"
        elif abs(monotonicity) > 0.8:
            f_type = "GATE CANDIDATE"

        results.append({
            'Feature': feature,
            'Type': f_type,
            'IC Mean': ic_mean,
            'IC IR': ic_ir,
            'Mono': monotonicity,
            'Yearly ICs': yearly_ics
        })

    # Sort by Stability (IC IR)
    results_df = pd.DataFrame(results).sort_values(by='IC IR', key=abs, ascending=False)

    print(f"{'Feature':<20} | {'Type':<18} | {'IC Mean':<8} | {'IC IR':<6} | {'Mono':<6} | {'Yearly IC (2021 -> 2025)':<35}")
    print("-" * 120)

    for _, row in results_df.iterrows():
        y_str = "  ".join([f"{x:+.2f}" for x in row['Yearly ICs']])
        print(f"{row['Feature']:<20} | {row['Type']:<18} | {row['IC Mean']:>6.3f}   | {row['IC IR']:>6.2f} | {row['Mono']:>5.2f}  | {y_str}")

    print("\n" + "="*120)
    print("INTERPRETATION GUIDE:")
    print("1. H4_Diff: We expect POSITIVE IC (Higher Diff/ADX = Stronger Trend = Better Win Rate).")
    print("2. H4_DI_Floor: We expect NEGATIVE IC (Lower Floor = Vacuum = Better Win Rate).")

# ... [End of your existing table print loop] ...

    # --- NEW: REDUNDANCY CHECK (Feature vs Feature) ---
    print("\n" + "="*120)
    print(f"{'REDUNDANCY CHECK (Correlation > 0.75)':^120}")
    print("="*120 + "\n")
    
    # Calculate Correlation Matrix of features only
    corr_matrix = df[FEATURE_LIST].corr(method='pearson').abs()
    
    # Create a mask to ignore self-correlation and duplicates
    # (We only look at the upper triangle of the matrix)
    mask = np.triu(np.ones(corr_matrix.shape), k=1).astype(bool)
    upper_tri = corr_matrix.where(mask)
    
    redundancy_found = False
    
    # Check for high correlation pairs
    for column in upper_tri.columns:
        for index in upper_tri.index:
            val = upper_tri.loc[index, column]
            if val > 0.75: # Threshold for "Too Similar"
                print(f"⚠️  ALERT: {index:<20} <--> {column:<20} are {val:.1%} correlated.")
                redundancy_found = True
                
    if not redundancy_found:
        print("✅ CLEAN: No significant feature redundancy found.")
    else:
        print("\nACTION: Remove the weaker feature (lower IC IR) from any pair above.")

    print("\n" + "="*120)


if __name__ == "__main__":
    run_audit_v2_3()