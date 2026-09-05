import json
import pandas as pd
import numpy as np
from strategies.mean_reversion_engine import MeanReversionEngine

# CONFIGURATION
FILE_PATH = 'AI_Training_Data.jsonl'
TRAIN_CONFIG = { "primary_tf": 16385, "secondary_tf": 16388, "atr_multiplier": 1.0, "time_limit": 12 }

def find_reversion_gold():
    engine = MeanReversionEngine(config=TRAIN_CONFIG)
    reversion_wins = []
    reversion_losses = []
    
    print("Mining Data for Reversion Signals...")
    with open(FILE_PATH, 'r') as f:
        for line in f:
            try:
                event = json.loads(line)
                
                # 1. Extract Features
                res = engine.extract_features(event)
                if not res: continue
                feat, direction, price, atr = res
                
                # 2. Check Reversion Outcome (Standard Logic)
                # We use the OLD Profile 3 logic (Reversion) to check outcome
                # Win = Hit +1.0 ATR (Revert), Loss = Hit -0.75 ATR (Continue)
                is_win = engine.generate_label(event, direction, price, atr)
                
                if is_win:
                    reversion_wins.append(feat)
                else:
                    reversion_losses.append(feat)
            except: continue

    df_win = pd.DataFrame(reversion_wins)
    df_loss = pd.DataFrame(reversion_losses)
    
    if df_win.empty:
        print("No Reversion Wins found.")
        return

    print(f"\nANALYSIS: {len(df_win)} Wins vs {len(df_loss)} Losses")
    print("-" * 60)
    print(f"{'FEATURE':<20} | {'WINNER AVG':<10} | {'LOSER AVG':<10} | {'DELTA %':<10}")
    print("-" * 60)
    
    # Compare Key "Exhaustion" Features
    key_features = [
        'Dist_MA_ZScore',     # Is the stretch more extreme?
        'Wick_Ratio',         # Is the rejection wick larger?
        'Volume_Ratio',       # Is volume higher?
        'RSI_Velocity',       # Is RSI slowing down?
        'BB_Width_Ratio',     # Is volatility high?
        'Range_Expansion_Idx' # Was the move explosive?
    ]
    
    for feat in key_features:
        if feat in df_win.columns:
            mean_win = df_win[feat].mean()
            mean_loss = df_loss[feat].mean()
            delta = ((mean_win - mean_loss) / mean_loss) * 100 if mean_loss != 0 else 0
            
            print(f"{feat:<20} | {mean_win:<10.4f} | {mean_loss:<10.4f} | {delta:>+8.1f}%")

    print("-" * 60)
    
    # 3. Z-Score Hypothesis Test
    # Check if Wins cluster above Z=3.0
    wins_z3 = len(df_win[df_win['Dist_MA_ZScore'].abs() > 3.0])
    loss_z3 = len(df_loss[df_loss['Dist_MA_ZScore'].abs() > 3.0])
    
    total_z3 = wins_z3 + loss_z3
    if total_z3 > 0:
        win_rate_z3 = (wins_z3 / total_z3) * 100
        print(f"\nHYPOTHESIS CHECK: Z-Score > 3.0")
        print(f"Total Trades: {total_z3}")
        print(f"Win Rate:     {win_rate_z3:.2f}% (Baseline is ~38%)")
        if win_rate_z3 > 50:
            print(">> SUCCESS: Extreme Z-Score is a valid new trigger!")
        else:
            print(">> FAILURE: Even extreme Z-Scores do not revert reliably.")

if __name__ == "__main__":
    find_reversion_gold()