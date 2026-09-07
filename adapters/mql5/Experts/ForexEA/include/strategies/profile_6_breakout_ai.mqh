// Version: 2.5 (AI Training Mode - Data Frozen)
//+------------------------------------------------------------------+
//|        Strategy Profile 6: Breakout |
//+------------------------------------------------------------------+
//| Logic Updates:                                                   |
//| 1. "Data Freezing": Creates a local copy of MarketSnapshots at   |
//|    start of execution to ensure Decision and AI Data match 100%. |
//| 2. Context Capture: Saves the FROZEN snapshot to the profile.    |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"
#include "..\AIOracleService.mqh" // [NEW] Include the Native TCP Service
#include "..\TradeFrequencyManager.mqh"
// [NEW INPUTS] Hybrid Volatility Guard for Profile 3
// Optimization Range: Dyn(0.5-1.5), MaxPoints(300-700)
input double inp_P6_DynamicRiskPercent = 5; 
input double inp_P6_MaxRiskPoints      = 600.0; 
input double inp_P6_AI_MinProbability=0.5;

strategyProfile DefineStrategy_Profile_6_AI(
    MarketSnapshot &h1_ms_ref, // Generic H1 Snapshot
    MarketSnapshot &trendMS_ref,
    double basicLot,
    double riskMultiplier
)
{
    strategyProfile profile;
    profile.magic=31;//3:breakout;1:AI enchanced
    profile.request.magic=6660101;
    profile.misc = false; 
    //printf("check profile 6");
    if (!IsEntryAllowed(profile.request.magic, PERIOD_H1, true)) return profile;// frequency mananger cares about the magic of request, not the magic of profile
    // --- 0. DATA FREEZE (CRITICAL FOR AI INTEGRITY) ---
    // We create a local DEEP COPY of the snapshots immediately.
    // This isolates the strategy from any external updates during execution.
    MarketSnapshot h1_ms = h1_ms_ref;       // The "Frozen" H1 Snapshot
    MarketSnapshot trendMS = trendMS_ref;   // The "Frozen" Trend Snapshot
      //printf("check profile 6");
    // Note: From this point on, we ONLY use 'h1_ms' and 'trendMS', 
    // never the reference variables '_ref'.


    // --- 0. Index Setup ---
    int iCurrent = candleBufferCount - 1;
    int iSignal  = candleBufferCount - 2;

    // --- 1. Regime Filter (Keep ADX < 30) ---
    double adxValue = h1_ms.adx_main[iSignal];
    //if (adxValue >= 30 && adxValue<=40) return profile;
    double atrValue =h1_ms.atr[iSignal];
    //if (atrValue <0.0010 || atrValue > 0.0050) return profile;
    if (atrValue < 0.0005) return profile;
    double rsiH1 = h1_ms.rsi[iSignal];
    double rsiH4 = trendMS.rsi[iSignal];
    //if (rsiH4 < 40) return profile;

    // --- 2. Data Prep ---
    // RSI Calculation
    double rsiValue = 50.0;
    double rsiBuffer[];
    int rsiHandle = iRSI(Symbol(), h1_ms.timeframe, 10, PRICE_CLOSE);
    if(rsiHandle != INVALID_HANDLE) {
        if(CopyBuffer(rsiHandle, 1, 0, 1, rsiBuffer) > 0) rsiValue = rsiBuffer[0];
        IndicatorRelease(rsiHandle);
    }

    // Bollinger Bands Data at Signal Candle
    double upperSignal = h1_ms.ibb_upper[iSignal];
    double lowerSignal = h1_ms.ibb_lower[iSignal];
    
    // Bollinger Bands Data at Current Candle
    double upperCurrent = h1_ms.ibb_upper[iCurrent];
    double lowerCurrent = h1_ms.ibb_lower[iCurrent];

    // Candle Data at Signal Candle
    double openSignal  = h1_ms.candles[1].open;
    double closeSignal = h1_ms.candles[1].close;
    double highSignal  = h1_ms.candles[1].high;
    double lowSignal   = h1_ms.candles[1].low;

    // Current Market Data
    double ask = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
    double bid = SymbolInfoDouble(Symbol(), SYMBOL_BID);
    
    // ATR for Buffer
    //double atrCurrent = h1_ms.atr[iCurrent]; 
    double atrCurrent = h1_ms.atr[iSignal]; 

    // --- 3. Entry Logic (Confirmed Reversal) ---

    // --- 3. Entry Logic (The "Quant Standard" Reversion) ---

    // LONG SIGNAL: Touched Low Band + Green Body + Closed Inside
    bool isLongSignal = (lowSignal <= lowerSignal) 
                     && (closeSignal > openSignal)
                     && (closeSignal > lowerSignal); 

    // SHORT SIGNAL: Touched High Band + Red Body + Closed Inside
    bool isShortSignal = (highSignal >= upperSignal) 
                      && (closeSignal < openSignal)
                      && (closeSignal < upperSignal);

    // --- 4. Execution Logic with R:R Pre-Flight Check ---
    
    double potentialEntry = 0;
    double potentialSL = 0;
    double potentialTP = 0;
    bool signalValid = false;
    ENUM_ORDER_TYPE orderType = ORDER_TYPE_BUY; 
      
    //if (isLongSignal && !(rsiH4 >= 50 && rsiH4 <= 60 && rsiH1 >= 30 && rsiH1 <= 40))
    if (isShortSignal)
    {
        potentialEntry = ask;
        //potentialSL = lowSignal - (0.2 * atrCurrent);      // Tight PA Stop
        //potentialTP = upperCurrent; 
        potentialSL = h1_ms_ref.candles[0].open-atrCurrent*0.75;//lowSignal - (0.2 * atrCurrent);      // Tight PA Stop
        potentialTP = h1_ms_ref.candles[0].open+atrCurrent;//upperCurrent;                        // Target Opposite Band
        orderType = ORDER_TYPE_BUY;
        signalValid = true;
    }
    //else if (isShortSignal && !(rsiH1>=50 && rsiH1<=70))
    else if (isLongSignal)
    {
        potentialEntry = bid;
        //potentialSL = highSignal + (0.2 * atrCurrent);     // Tight PA Stop
        //potentialTP = lowerCurrent;                        // Target Opposite Band
        potentialSL = h1_ms_ref.candles[0].open+atrCurrent*0.75;//highSignal + (0.2 * atrCurrent);     // Tight PA Stop
        potentialTP = h1_ms_ref.candles[0].open-atrCurrent;//lowerCurrent;                        // Target Opposite Band
        orderType = ORDER_TYPE_SELL;
        signalValid = true;
    }

    if (signalValid)
    {
        // --- 5. The "Fair Game" Filter ---
        double distReward = MathAbs(potentialTP - potentialEntry);
        double distRisk   = MathAbs(potentialEntry - potentialSL);
        
        // Safety check for zero risk
        if (distRisk == 0) distRisk = 0.00001;
        double rr = MathRound((distReward/distRisk)*100)/100;

        //if ( rr>1.2 && rr<=1.5)
        if ( rr > 0 )
        {
            // [HYBRID VOLATILITY GUARD - P3 IMPLEMENTATION]
            // ---------------------------------------------------------
            // 1. Prepare Valuation Constants
            double accountBalance = AccountInfoDouble(ACCOUNT_BALANCE);
            double tickValue = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_VALUE);
            double tickSize  = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_SIZE);
            double point     = SymbolInfoDouble(Symbol(), SYMBOL_POINT);
            double minLot    = 0.01; 
            
            // 2. Step A (Dynamic): Budget based on Account Balance
            double budgetDynamic = accountBalance * (inp_P6_DynamicRiskPercent / 100.0);
            
            // 3. Step B (Ceiling): Max Risk Points converted to Money
            // Formula: ValueOfOnePoint * MinLot
            double valuePerPointAtMinLot = tickValue * (point / tickSize) * minLot;
            double ceilingUSD = inp_P6_MaxRiskPoints * valuePerPointAtMinLot;

            // 4. Step C (Hybrid Limit): Take the tighter constraint
            double allowedRiskUSD = MathMin(budgetDynamic, ceilingUSD);
            
            // 5. Calculate Actual Trade Risk in USD (at Min Lot)
            double tradeRiskPoints = distRisk / point; // distRisk calculated above
            double tradeRiskUSD = tradeRiskPoints * valuePerPointAtMinLot;

            // 6. The Check
            if (tradeRiskUSD > allowedRiskUSD)
            {
                if (tradeRiskUSD > allowedRiskUSD + 0.01) {
                    Print("Profile 6AI Signal Blocked: Hybrid Volatility Guard.",
                          " Risk($): ", DoubleToString(tradeRiskUSD, 2),
                          " > Limit($): ", DoubleToString(allowedRiskUSD, 2));
                }
                return profile; // ABORT
            }
            // ---------------------------------------------------------
            // --- 4. THE AI ORACLE GATE (Native TCP) ---
            
            // 4a. Prepare Contexts
            MarketSnapshot snapshots[];
            ArrayResize(snapshots, 2);
            snapshots[0] = h1_ms;   // H1
            snapshots[1] = trendMS; // H4
            
            // 4b. Ask The Brain
            double aiProbability = 0.0;
            long aiMagic = 6660101;
            string strategyID = "prod_brain_breakout_001"; // Exact ID match
            
            // ... inside valid signal logic ...
            
            // 1. Determine Signal Direction (0=Buy, 1=Sell)
            int signalDir = (orderType == ORDER_TYPE_BUY) ? 0 : 1;
            
            // 2. Determine Signal Price (Your calculated potentialEntry)
            double signalPrice = potentialEntry;
            
            // 3. Call Oracle with new arguments
            bool oracleApproved = AI_Oracle.AskOracle(
                strategyID, 
                aiMagic, 
                snapshots, 
                signalPrice,   // <--- NEW ARGUMENT
                signalDir,     // <--- NEW ARGUMENT
                aiProbability
            );
            //printf("check profile 6");
            //bool oracleApproved = true;
            // 4c. The Final Verdict
            if (oracleApproved && aiProbability >= inp_P6_AI_MinProbability)
            {
               // Log Verdict
               //string rrStr = DoubleToString(rr, 2);
               string probStr = DoubleToString(aiProbability, 2);
               Print("AI ORACLE APPROVED: ", strategyID, " | Prob: ", probStr);
               // Passed R:R & Volatility Check - Authorize Profile
               profile.misc = true;
               profile.request.type = orderType;
               profile.request.price = potentialEntry;
               profile.request.sl = potentialSL;
               profile.request.tp = potentialTP;
               
               // Logging
               string rrStr = DoubleToString(distReward/distRisk, 2);
               profile.request.comment = "P:"+aiProbability+" R:" + rrStr + " A:" + DoubleToString(adxValue, 0)+" R1:"+DoubleToString(rsiH1,0)+" R2:"+DoubleToString(rsiH4,0)+" T:"+DoubleToString(h1_ms.atr[0]*10000,2);
            }
            else
            {
               // REJECTED
               //Print("AI ORACLE REJECTED: ", strategyID, " | Verdict: ", oracleApproved, " | Prob: ", aiProbability);
               // profile.misc remains false            
            }
            //Print("SnapBack(ai) v2.5 Signal Accepted. R:R = ", rrStr);
        }
        else
        {
            // Failed R:R Check - Reject
            //Print("SnapBack(ai) Signal SKIPPED (Poor R:R). Risk: ", DoubleToString(distRisk, 5), " Reward: ", DoubleToString(distReward, 5));
            return profile;
        }
    }

    // --- 6. Profile Configuration (Standard) ---
    if (profile.misc)
    {
        profile.name = "Profile 6: Breakout (H1) AI";
        profile.request.action = TRADE_ACTION_DEAL;
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.deviation = 10;
        profile.request.magic = 6660101; 
        profile.request.type_time = ORDER_TIME_GTC;
        
        // [WILDCARDS]
        profile.scope = "[PERIOD_M30][PERIOD_H4]"; 
        profile.trendTRD = "[uptrend][Potential downtrend][downtrend][Potential uptrend][unknown]";
        profile.trendSTF = "[uptrend][downtrend][Potential uptrend][Potential downtrend][unknown]";
        profile.entry = "[Entry uptrend][Entry downtrend][unknown]";
        profile.rsiPatternSwitchTRD = false;
        profile.rsiPatternSwitchSTF = false;
        
        profile.rsiRangeSwitch[0]=true; profile.rsiRangeMin[0]=0; profile.rsiRangeMax[0]=100;
        profile.rsiRangeSwitch[1]=true; profile.rsiRangeMin[1]=0; profile.rsiRangeMax[1]=100;
        profile.rsiRangeSwitch[2]=true; profile.rsiRangeMin[2]=0; profile.rsiRangeMax[2]=100;
        profile.rsiRangeSwitch[3]=true; profile.rsiRangeMin[3]=0; profile.rsiRangeMax[3]=100;
        
        // [CRITICAL] AI Context Capture
        // We save the FROZEN snapshots. This guarantees the AI sees 
        // exactly the data that passed the logic above.
        ArrayResize(profile.contextSnapshots, 2);
        profile.contextSnapshots[0] = h1_ms;   // The exact H1 copy used
        profile.contextSnapshots[1] = trendMS; // The exact H4 copy used
    }

    return profile;
}

