// Version: 4.20 (BT 6.8 - Hybrid Guard Bugfix)
//+------------------------------------------------------------------+
//|        Strategy Profile 5: The Inverter (Trend Following)        |
//+------------------------------------------------------------------+
//| Logic Updates (BT 6.8 Fix):                                      |
//| 1. Fixed Math Bug in Hybrid Volatility Guard.                    |
//|    - Previous formula calculated value of 1.0 price change       |
//|      instead of 1.0 Point change.                                |
//|    - New Formula: tickValue * (point / tickSize) * minLot.       |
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
input double inp_P5_DynamicRiskPercent = 1.5; 
input double inp_P5_MaxRiskPoints      = 500.0; 

strategyProfile DefineStrategy_Profile_5(
    MarketSnapshot &h1_ms,   // Generic H1 Snapshot
    MarketSnapshot &trendMS, // H4 Snapshot
    double basicLot,
    double riskMultiplier    
)
{
    strategyProfile profile;
    //profile.timeframe = PERIOD_H1;
    profile.misc = false; 
    profile.magic=10; //trend following rule based
    profile.request.magic = 6383401 || 7383401;
    if (!IsEntryAllowed(profile.request.magic, PERIOD_H1, true)) return profile;
    
    // --- 0. Index Setup ---
    int iSignal  = candleBufferCount - 2;
    int iCurrent = candleBufferCount - 1;

    // --- 1. Data Prep ---
    double openSignal  = h1_ms.candles[iSignal].open;
    double closeSignal = h1_ms.candles[iSignal].close;
    double highSignal  = h1_ms.candles[iSignal].high;
    double lowSignal   = h1_ms.candles[iSignal].low;
    
    double upperSignal = h1_ms.ibb_upper[iSignal];
    double lowerSignal = h1_ms.ibb_lower[iSignal];
    double bandWidth   = upperSignal - lowerSignal;

    double atrSignal = h1_ms.atr[iSignal];
    double rsiH1 = h1_ms.rsi[iSignal];
    double rsiH4 = trendMS.rsi[iSignal];
    
    // Execution Data
    double currentAsk = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
    double currentBid = SymbolInfoDouble(Symbol(), SYMBOL_BID);
    double currentATR = h1_ms.atr[iCurrent];
    
    // --- 2. Regime Conditions ---
    bool isCrisis   = (atrSignal > inp_P5_CrisisATR);
    bool isSqueeze  = (bandWidth < inp_P5_SqueezeWidth);
    bool isGrindLong  = (rsiH4 > 60); 
    bool isGrindShort = (rsiH4 < 40); 

    // --- 3. RSI Guards ---
    bool isRSI_SafeBuy  = (rsiH1 > 40 && rsiH1 < 60); 
    bool isRSI_SafeSell = (rsiH1 > 30 && rsiH1 < 60); 

    // --- 4. R:R Calculation ---
    double marketEntry = (closeSignal > upperSignal) ? currentAsk : currentBid;
    double hardSL = (closeSignal > upperSignal) ? (lowSignal - (0.2 * currentATR)) : (highSignal + (0.2 * currentATR));
    double hardTP = (closeSignal > upperSignal) ? upperSignal : lowerSignal; 

    double distReward = MathAbs(hardTP - marketEntry);
    double distRisk   = MathAbs(marketEntry - hardSL);
    if (distRisk < 0.00001) distRisk = 0.00001;
    double rawRatio = distReward / distRisk;
    
    // Fixed Reward Calculation
    double fixedRewardSize = distRisk * inp_P5_FixedRR_Target;

    // Dual R-Value Logic
    bool validR_Standard = (rawRatio > 0.60 && rawRatio < 1.20) || (rawRatio > inp_P5_RExtreme);
    bool validR_Crisis   = (rawRatio > 0.60 && rawRatio < 1.20); 

    // --- 5. Entry Logic ---
    bool signalLong  = false;
    bool signalShort = false;

    // LONG ENTRY
    if (highSignal >= upperSignal && closeSignal > openSignal)
    {
        if (isCrisis && validR_Crisis) signalLong = true;
        else if (validR_Standard && isRSI_SafeBuy && (isSqueeze || isGrindLong)) signalLong = true;
    }

    // SHORT ENTRY
    else if (lowSignal <= lowerSignal && closeSignal < openSignal)
    {
        if (isCrisis && validR_Crisis) 
        {
            if (rsiH1 < 60) signalShort = true;
        }
        else if (validR_Standard && isRSI_SafeSell && (isSqueeze || isGrindShort)) signalShort = true;
    }

    // --- 6. Execution ---
    if (signalLong || signalShort)
    {
        // [HYBRID VOLATILITY GUARD - FIXED]
        
        // 1. Calculate Risk Distance (SL Distance)
        double entryPrice = (signalLong) ? currentAsk : currentBid;
        double proposedSL = (signalLong) ? (currentAsk - (currentATR * inp_P5_TrailMult)) : (currentBid + (currentATR * inp_P5_TrailMult));
        double riskDistance = MathAbs(entryPrice - proposedSL);
        
        // 2. Prepare Valuation Constants
        double accountBalance = AccountInfoDouble(ACCOUNT_BALANCE);
        double tickValue = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_VALUE);
        double tickSize  = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_SIZE);
        double point     = SymbolInfoDouble(Symbol(), SYMBOL_POINT);
        double minLot    = 0.01; 
        
        // 3. Step A (Dynamic): Budget based on Account Balance
        double budgetDynamic = accountBalance * (inp_P5_DynamicRiskPercent / 100.0);
        
        // 4. Step B (Ceiling): Max Risk Points converted to Money
        // [BUG FIX]: Added (point / tickSize) to scale correctly from Ticks to Points.
        // Formula: ValueOfOnePoint * MinLot
        double valuePerPointAtMinLot = tickValue * (point / tickSize) * minLot;
        double ceilingUSD = inp_P5_MaxRiskPoints * valuePerPointAtMinLot;

        // 5. Step C (Hybrid Limit): Take the tighter constraint
        double allowedRiskUSD = MathMin(budgetDynamic, ceilingUSD);
        
        // 6. Calculate Actual Trade Risk in USD (at Min Lot)
        double tradeRiskPoints = riskDistance / point;
        double tradeRiskUSD = tradeRiskPoints * valuePerPointAtMinLot;

        // 7. The Check
        if (tradeRiskUSD > allowedRiskUSD)
        {
            // Only print if significant mismatch (avoiding float noise)
            if (tradeRiskUSD > allowedRiskUSD + 0.01) {
               Print("Profile 5 Signal Blocked: Hybrid Volatility Guard.",
                     " Trade Risk($): ", DoubleToString(tradeRiskUSD, 2),
                     " > Limit($): ", DoubleToString(allowedRiskUSD, 2),
                     " (Dyn: ", DoubleToString(budgetDynamic, 2), 
                     " | ceil: ", DoubleToString(ceilingUSD, 2), ")");
            }
            return profile; // ABORT
        }

        // --- Proceed to Order ---
        profile.misc = true;
        profile.request.action = TRADE_ACTION_DEAL; 
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.deviation = 10;
        profile.request.type_time = ORDER_TIME_GTC;

        if (signalLong)
        {
            profile.request.type = ORDER_TYPE_BUY;
            profile.request.price = currentAsk;
            profile.request.magic = 7383401; 
            profile.request.sl = proposedSL;
            profile.request.tp = 0;//currentAsk + fixedRewardSize; 
        }
        else
        {
            profile.request.type = ORDER_TYPE_SELL;
            profile.request.price = currentBid;
            profile.request.magic = 6383401; 
            profile.request.sl = proposedSL;
            profile.request.tp = 0;//currentBid - fixedRewardSize; 
        }

        // Telemetry
        string Trigger_Type = "N";
        if (isCrisis) Trigger_Type = "K";       
        else if (isSqueeze) Trigger_Type = "S"; 
        else if (isGrindLong || isGrindShort) Trigger_Type = "G"; 
        
        profile.request.comment = StringFormat("R:%.2f C:%s R1:%.0f R4:%.0f A:%.0f W:%.0f", 
                                          rawRatio, 
                                          Trigger_Type, 
                                          rsiH1,
                                          rsiH4, 
                                          atrSignal*10000, 
                                          bandWidth*10000);
        
        // Wildcards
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

        Print("Profile 5 (Inverter) Signal. Raw R:R: ", rawRatio);
    }

    return profile;
}