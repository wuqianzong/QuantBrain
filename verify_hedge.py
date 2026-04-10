import json
import pandas as pd
import numpy as np

# --- CONFIG ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
PRIMARY_TF = 16385
MAX_HOLD_BARS = 48 

TRIGGER = 1.0       
HEDGE_SL = 1.6      
MAIN_SL = -1.0      

def get_snapshot(context_list, tf_id):
    if not context_list: return None
    for snap in context_list:
        if snap.get('timeframe') == tf_id: return snap
    return None

def simulate_with_expiry(trades, expiry_limit):
    """
    trades: list of trade data
    expiry_limit: int, 对冲单在第几根K线后过期 (1 to 48)
    """
    total_pnl = 0.0
    
    # 统计指标
    stats = {
        "missed_reversal": 0, # 因为过期，没抓到反转 (亏)
        "avoided_dk": 0,      # 因为过期，躲过了双杀 (赚)
        "saved_cost": 0,      # 因为过期，趋势单没付保费 (赚)
        "normal_hedge": 0     # 正常触发对冲
    }
    
    for t in trades:
        entry = t['entry']
        direction = t['dir']
        atr = t['atr']
        candles = t['candles']
        limit = min(len(candles), MAX_HOLD_BARS)
        
        # 价格点位
        price_trigger = entry + (TRIGGER * atr * direction)
        price_hedge_sl = entry + (HEDGE_SL * atr * direction)
        price_main_sl = entry + (MAIN_SL * atr * direction)
        
        hedge_active = False
        hedge_closed = False
        hedge_pnl = 0.0
        
        # 标记这笔交易是否因为过期而改变了命运
        hedge_expired = False 
        
        trade_pnl = 0.0
        status = "Open"
        
        for i in range(limit):
            c = candles[i]
            
            # 1. 主单监控 (始终在线)
            main_died = False
            if direction == 1:
                if c['l'] <= price_main_sl: main_died = True
            else:
                if c['h'] >= price_main_sl: main_died = True
            
            if main_died:
                # 主单死，结算
                main_base = -1.0
                
                if hedge_active:
                    # 对冲活着 -> Reversal Win
                    hedge_pnl = 2.0 
                    trade_pnl = main_base + hedge_pnl
                    stats["normal_hedge"] += 1
                elif hedge_closed:
                    # 对冲已死 -> Double Kill
                    # hedge_pnl 已经是 -0.6
                    trade_pnl = main_base + hedge_pnl 
                    stats["normal_hedge"] += 1
                else:
                    # 对冲没激活 (可能是因为过期了，也可能是没到)
                    # 这里无法区分是因为 expire 还是从未到，但在外部统计
                    trade_pnl = -1.0
                
                status = "Closed"
                break

            # 2. 对冲单挂单逻辑
            if not hedge_active and not hedge_closed:
                # 关键：检查是否过期
                if i >= expiry_limit:
                    hedge_expired = True # 标记：挂单已撤销
                
                # 检查是否触发 Trigger
                triggered = False
                if direction == 1:
                    if c['h'] >= price_trigger: triggered = True
                else:
                    if c['l'] <= price_trigger: triggered = True
                
                if triggered:
                    if not hedge_expired:
                        hedge_active = True # 正常激活
                    else:
                        # 触发了，但单子已经撤了 -> 这就是"改变命运"的时刻
                        pass 
            
            # 3. 对冲单持仓逻辑
            if hedge_active:
                # Check Hedge SL
                hedge_died = False
                if direction == 1:
                    if c['h'] >= price_hedge_sl: hedge_died = True
                else:
                    if c['l'] <= price_hedge_sl: hedge_died = True
                
                if hedge_died:
                    hedge_pnl = -0.6
                    hedge_active = False
                    hedge_closed = True

        # Time Exit
        if status == "Open":
            final_price = candles[limit-1]['c']
            main_base = (final_price - entry) * direction / atr
            if hedge_active:
                hedge_pnl = (price_trigger - final_price) * direction / atr
            
            trade_pnl = main_base + hedge_pnl
            
            # 统计 Saved Cost (趋势单省钱)
            # 如果触发了 trigger，但是因为 expired 没开对冲，且最后赚了大钱
            # 这里简化处理，直接看总 PnL
            
        total_pnl += trade_pnl
        
    return total_pnl

def run_optimization():
    print("Loading data...")
    trades = []
    with open(FILE_PATH, 'r') as f:
        for line in f:
            try:
                event = json.loads(line)
                raw_dir = event.get('signal_direction')
                entry = event.get('signal_price')
                if raw_dir is None or entry is None: continue
                direction = 1 if raw_dir == 0 else -1
                h1_ctx = get_snapshot(event.get('contexts', []), PRIMARY_TF)
                if not h1_ctx: continue
                atr = h1_ctx.get('atr', [])[-2]
                if atr <= 0: continue
                h1_fut = get_snapshot(event.get('futures', []), PRIMARY_TF)
                if not h1_fut: continue
                candles = h1_fut.get('candles', [])
                trades.append({'entry': entry, 'dir': direction, 'atr': atr, 'candles': candles})
            except: continue
            
    print(f"Loaded {len(trades)} trades. Optimizing Expiry Time (n)...\n")
    
    # 这里的 Baseline 是 48 小时 (全覆盖)
    # 我们看看缩短时间能不能提高收益
    
    print(f"{'Expiry (Hrs)':<12} | {'Total Net PnL':<15} | {'Diff vs 48h':<12}")
    print("-" * 45)
    
    baseline_pnl = simulate_with_expiry(trades, 48)
    
    # 测试关键时间点
    test_hours = [1, 2, 3, 4, 6, 8, 10, 12, 16, 20, 24, 32, 36, 40, 48]
    
    best_pnl = -99999
    best_h = 0
    
    for h in test_hours:
        pnl = simulate_with_expiry(trades, h)
        diff = pnl - baseline_pnl
        
        mark = ""
        if pnl > best_pnl:
            best_pnl = pnl
            best_h = h
            if diff > 5: mark = "⭐" # 显著提升
            
        print(f"{h:<12} | {pnl:<15.1f} | {diff:<+12.1f} {mark}")

    print("-" * 45)
    print(f"BEST EXPIRY: {best_h} Hours")
    print(f"IMPROVEMENT: {best_pnl - baseline_pnl:+.1f} ATR")
    
    if best_h == 48:
        print("VERDICT: Keep it simple. Coverage is better than timing.")
    elif best_h < 12:
        print("VERDICT: Speed is everything. Only hedge the initial breakout.")
    else:
        print("VERDICT: Balanced approach.")

if __name__ == "__main__":
    run_optimization()