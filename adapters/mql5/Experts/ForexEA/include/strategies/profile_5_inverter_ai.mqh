// Version: 4.22 (AI Data Generation Mode - Fresh Breakouts Only)
//+------------------------------------------------------------------+
//|        Strategy Profile 5: The Inverter (Trend Following)        |
//+------------------------------------------------------------------+
//| CONFIGURATION: AI DATA GENERATION MODE                           |
//| 1. Filters Disabled: RSI, Squeeze, Crisis, R:R.                  |
//| 2. Logic: Fresh Crossover (Open Inside -> Close Outside).        |
//| 3. Risk: Hybrid Guard Bypassed for data completeness.            |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"
#include "..\TradeFrequencyManager.mqh"

// [INPUTS - PROFILE 5]
input double inp_P5_CrisisATR    = 0.0015; 
input double inp_P5_SqueezeWidth = 0.0030; 
input double inp_P5_TrailMult    = 4.5;    
input double inp_P5_RExtreme        = 4.15;   
input double inp_P5_FixedRR_Target  = 1.5;
// [NEW INPUTS] Hybrid Volatility Guard
input double inp_P5_DynamicRiskPercent = 5; 
input double inp_P5_MaxRiskPoints      = 600.0; 
//input int inp_Brain_id=1;
input double inp_P5_ai_probability_floor=0.45;

strategyProfile DefineStrategy_Profile_5_ai(
    MarketSnapshot &h1_ms_ref,   // Generic H1 Snapshot
    MarketSnapshot &trendMS_ref, // H4 Snapshot
    double basicLot,
    double riskMultiplier    
)
{
    strategyProfile profile;
    //profile.timeframe = PERIOD_H1;
    profile.misc = false; 
    profile.magic=11; //trend following ai
    profile.request.magic = 9383401; // Default Magic
    
    // Bypass Frequency Check for Data Generation? 
    // Usually we keep it to prevent 100 trades on one candle, but for raw signals 
    // we might want every distinct setup. Let's keep it to prevent log spam.
    if (!IsEntryAllowed(profile.request.magic, PERIOD_H1, true)) return profile;
    
    // --- 0. DATA FREEZE (CRITICAL FOR AI INTEGRITY) ---
    MarketSnapshot h1_ms = h1_ms_ref;       
    MarketSnapshot trendMS = trendMS_ref;

    // --- 1. Index Setup ---
    int iSignal  = candleBufferCount - 2;
    int iCurrent = candleBufferCount - 1;

    // --- 2. Data Prep ---
    double openSignal  = h1_ms.candles[1].open;
    double closeSignal = h1_ms.candles[1].close;
    double highSignal  = h1_ms.candles[1].high;
    double lowSignal   = h1_ms.candles[1].low;
    
    double upperSignal = h1_ms.ibb_upper[iSignal];
    double lowerSignal = h1_ms.ibb_lower[iSignal];
    // double bandWidth   = upperSignal - lowerSignal; // Unused in Raw Mode

    // double atrSignal = h1_ms.atr[iSignal];
    // double rsiH1 = h1_ms.rsi[iSignal];
    // double rsiH4 = trendMS.rsi[iSignal];
    
    // Execution Data
    double currentAsk = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
    double currentBid = SymbolInfoDouble(Symbol(), SYMBOL_BID);
    double currentATR = h1_ms.atr[iCurrent];
    
    // --- 3. Entry Logic (DATA GEN MODE: FRESH BREAKOUTS ONLY) ---
    // bypass all filters (Crisis, Squeeze, RSI, R:R)
    
    bool signalLong  = false;
    bool signalShort = false;

    // RAW LONG TRIGGER (Must Cross Up)
    // 1. Open was below the Upper Band (Inside)
    // 2. Close is above the Upper Band (Outside)
    if (openSignal < upperSignal && closeSignal > upperSignal)
    {
        signalLong = true;
    }

    // RAW SHORT TRIGGER (Must Cross Down)
    // 1. Open was above the Lower Band (Inside)
    // 2. Close is below the Lower Band (Outside)
    else if (openSignal > lowerSignal && closeSignal < lowerSignal)
    {
        signalShort = true;
    }

// --- 4. Execution ---
    if (signalLong || signalShort)
    {
        // ==================================================================
        // [HYBRID VOLATILITY GUARD - RESTORED & ACTIVE]
        // ==================================================================
        
        // 1. Calculate Risk Distance (SL Distance) using standard trail math
        double entryPriceCheck = (signalLong) ? currentAsk : currentBid;
        double proposedSLCheck = (signalLong) ? (currentAsk - (currentATR * inp_P5_TrailMult)) : (currentBid + (currentATR * inp_P5_TrailMult));
        double riskDistance    = MathAbs(entryPriceCheck - proposedSLCheck);
        
        // 2. Prepare Valuation Constants
        double accountBalance = AccountInfoDouble(ACCOUNT_BALANCE);
        double tickValue      = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_VALUE);
        double tickSize       = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_SIZE);
        double point          = SymbolInfoDouble(Symbol(), SYMBOL_POINT);
        double minLot         = 0.01; 
        
        // 3. Step A (Dynamic): Budget based on Account Balance
        double budgetDynamic = accountBalance * (inp_P5_DynamicRiskPercent / 100.0);
        
        // 4. Step B (Ceiling): Max Risk Points converted to Money
        // Formula: ValueOfOnePoint * MinLot
        double valuePerPointAtMinLot = tickValue * (point / tickSize) * minLot;
        double ceilingUSD            = inp_P5_MaxRiskPoints * valuePerPointAtMinLot;

        // 5. Step C (Hybrid Limit): Take the tighter constraint
        double allowedRiskUSD = MathMin(budgetDynamic, ceilingUSD);
        
        // 6. Calculate Actual Trade Risk in USD (at Min Lot)
        double tradeRiskPoints = riskDistance / point;
        double tradeRiskUSD    = tradeRiskPoints * valuePerPointAtMinLot;

        // 7. The Check (ABORT if risk is too high)
        if (tradeRiskUSD > allowedRiskUSD)
        {
            // Only print if significant mismatch to avoid log spam
            if (tradeRiskUSD > allowedRiskUSD + 0.01) {
               Print("Profile 5 Blocked: Hybrid Guard. Risk($): ", DoubleToString(tradeRiskUSD, 2), 
                     " > Limit: ", DoubleToString(allowedRiskUSD, 2));
            }
            //return profile; // EXIT STRATEGY - DO NOT TRADE
        }
        // ==================================================================

        // --- Proceed to Order Setup ---
        profile.request.action = TRADE_ACTION_DEAL; 
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.deviation = 10;
        profile.request.type_time = ORDER_TIME_GTC;

        // Standardize SL for Order
        double proposedSL = 0;

        if (signalLong)
        {
            profile.request.type = ORDER_TYPE_BUY;
            profile.request.price = currentAsk;
            profile.request.magic = 97383401; 
            proposedSL = currentAsk - (currentATR * inp_P5_TrailMult);
            profile.request.sl = profile.request.price - trendMS.atr[candleBufferCount-1]*1.5;
            profile.request.tp = profile.request.price + trendMS.atr[candleBufferCount-1]*2;
        }
        else
        {
            profile.request.type = ORDER_TYPE_SELL;
            profile.request.price = currentBid;
            profile.request.magic = 96383401; 
            proposedSL = currentBid + (currentATR * inp_P5_TrailMult);
            profile.request.sl = profile.request.price + trendMS.atr[candleBufferCount-1]*1.5;
            profile.request.tp = profile.request.price - trendMS.atr[candleBufferCount-1]*2;
        }

        // 4a. Prepare Contexts
        MarketSnapshot snapshots[];
        ArrayResize(snapshots, 2);
        snapshots[0] = h1_ms;   // H1
        snapshots[1] = trendMS; // H4
        
        // 4b. Ask The Brain
        double aiProbability = 0.0;
        long aiMagic = profile.request.magic;
        string strategyID = "prod_brain_trend_002"; // Exact ID match
        
        // 1. Determine Signal Direction (0=Buy, 1=Sell)
        int signalDir = (profile.request.type == ORDER_TYPE_BUY) ? 0 : 1;
        
        // 2. Determine Signal Price
        double signalPrice = profile.request.price;
        
        // 3. Call Oracle
        bool oracleApproved = AI_Oracle.AskOracle(
            strategyID, 
            aiMagic, 
            snapshots, 
            signalPrice,   
            signalDir,     
            aiProbability
        );
        
        //bool oracleApproved=true;

        if (oracleApproved == true && aiProbability >= inp_P5_ai_probability_floor) 
        {
            profile.misc = true; // VALID SIGNAL
        }
        else
        {
            return profile; // AI REJECTED
        }
        
        // [CRITICAL] AI Context Capture
        ArrayResize(profile.contextSnapshots, 2);
        profile.contextSnapshots[0] = h1_ms;   
        profile.contextSnapshots[1] = trendMS; 

        // Telemetry
        profile.request.comment = "P5_Prob:"+DoubleToString(aiProbability,4);
        
        // Wildcards (Standard)
        profile.scope = "[PERIOD_M30][PERIOD_H4]"; 
        profile.trendTRD = "[uptrend][Potential downtrend][downtrend][Potential uptrend][unknown]";
        profile.trendSTF = "[uptrend][downtrend][Potential uptrend][Potential downtrend][unknown]";
        profile.entry = "[Entry uptrend][Entry downtrend][unknown]";
        profile.rsiPatternSwitchTRD = false;
        profile.rsiPatternSwitchSTF = false;
        for(int i=0; i<4; i++) {
            profile.rsiRangeSwitch[i]=true; 
            profile.rsiRangeMin[i]=0; 
            profile.rsiRangeMax[i]=100;
        }

        Print("Profile 5 AI probability:", aiProbability);
    }

    return profile;
}