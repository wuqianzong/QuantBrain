// Version: 2.6 ("Sweet Spot" Optimization)
//+------------------------------------------------------------------+
//|        Strategy Profile 3: Volatility Snap-Back (Mean Reversion) |
//+------------------------------------------------------------------+
//| Logic Updates v2.6:                                              |
//| 1. Reverted to Aggressive Entry (Green/Red candle touch).        |
//| 2. Added "Crash Guard": Blocks if > 3.0 ATR from Mean.           |
//| 3. Added "Profit Space Guard": Blocks if > 0.5 ATR retrace.      |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"
#include "..\TradeFrequencyManager.mqh"

// [INPUTS] Hybrid Volatility Guard
input double inp_P3_DynamicRiskPercent = 1.75; 
input double inp_P3_MaxRiskPoints      = 600.0; 

strategyProfile DefineStrategy_Profile_3(
    MarketSnapshot &h1_ms, 
    MarketSnapshot &trendMS,
    double basicLot,
    double riskMultiplier
)
{
    strategyProfile profile;
    profile.misc = false; 
    profile.magic = 20; 
    profile.request.magic = 55502;
    
    // Frequency Check
    if (!IsEntryAllowed(profile.request.magic, PERIOD_H1, true)) return profile;

    // --- 0. Index Setup ---
    int iSignal  = candleBufferCount - 2;
    int iCurrent = candleBufferCount - 1;

    // --- 1. Regime Filter (Standard) ---
    double adxValue = h1_ms.adx_main[iSignal];
    if (adxValue >= 30 && adxValue <= 40) return profile;
    
    double atrValue = h1_ms.atr[iSignal];
    if (atrValue < 0.0010 || atrValue > 0.0050) return profile;
    
    double rsiH4 = trendMS.rsi[iSignal];
    if (rsiH4 < 40) return profile;

    // --- 2. Data Prep ---
    // Bollinger Bands
    double upperSignal = h1_ms.ibb_upper[iSignal];
    double middleSignal = h1_ms.ibb_middle[iSignal]; // Need Middle for Crash Guard
    double lowerSignal = h1_ms.ibb_lower[iSignal];
    
    double upperCurrent = h1_ms.ibb_upper[iCurrent];
    double lowerCurrent = h1_ms.ibb_lower[iCurrent];

    // Candle Data
    double openSignal  = h1_ms.candles[iSignal].open;
    double closeSignal = h1_ms.candles[iSignal].close;
    double highSignal  = h1_ms.candles[iSignal].high;
    double lowSignal   = h1_ms.candles[iSignal].low;

    // ATR for Limits
    double atrCurrent = h1_ms.atr[iCurrent]; 
    double atrSignal  = h1_ms.atr[iSignal]; // Use signal candle ATR for guards

    // --- 3. Entry Logic (Aggressive "Early Bird") ---
    // Requirement 1: Touch Band + Color Rejection
    
    bool isLongSignal = (lowSignal <= lowerSignal)      // Touched Lower
                     && (closeSignal > openSignal);     // Green Candle

    bool isShortSignal = (highSignal >= upperSignal)    // Touched Upper
                      && (closeSignal < openSignal);    // Red Candle

    // --- 4. "Sweet Spot" Filters (New v2.6) ---
    if (isLongSignal || isShortSignal)
    {
        // A. Crash Guard (The Ceiling)
        // If price is too far from mean (> 3.0 ATR), it's likely a breakout/crash.
        double distFromMean = MathAbs(closeSignal - middleSignal);
        if (distFromMean > (3.0 * atrSignal)) return profile;

        // B. Profit Space Guard (The Floor)
        // If price already retraced too much (> 0.5 ATR), the edge is gone.
        if (isLongSignal)
        {
            // If Close is > 0.5 ATR above the Lower Band
            if ((closeSignal - lowerSignal) > (0.5 * atrSignal)) return profile;
        }
        else if (isShortSignal)
        {
            // If Close is > 0.5 ATR below the Upper Band
            // (Upper - Close) > 0.5 ATR
            if ((upperSignal - closeSignal) > (0.5 * atrSignal)) return profile;
        }
    }

    // --- 5. Execution Logic ---
    double potentialEntry = 0;
    double potentialSL = 0;
    double potentialTP = 0;
    bool signalValid = false;
    ENUM_ORDER_TYPE orderType = ORDER_TYPE_BUY; 

    // Current Market Prices
    double ask = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
    double bid = SymbolInfoDouble(Symbol(), SYMBOL_BID);

    if (isLongSignal && !(rsiH4 >= 50 && rsiH4 <= 60)) 
    {
        potentialEntry = ask;
        potentialSL = lowSignal - (0.2 * atrCurrent);      
        potentialTP = upperCurrent;                        
        orderType = ORDER_TYPE_BUY;
        signalValid = true;
    }
    else if (isShortSignal) 
    {
        potentialEntry = bid;
        potentialSL = highSignal + (0.2 * atrCurrent);     
        potentialTP = lowerCurrent;                        
        orderType = ORDER_TYPE_SELL;
        signalValid = true;
    }

    if (signalValid)
    {
        // R:R Check
        double distReward = MathAbs(potentialTP - potentialEntry);
        double distRisk   = MathAbs(potentialEntry - potentialSL);
        if (distRisk == 0) distRisk = 0.00001;
        double rr = MathRound((distReward/distRisk)*100)/100;

        if (rr > 1.2 && rr <= 1.5)
        {
            // Hybrid Volatility Guard
            double accountBalance = AccountInfoDouble(ACCOUNT_BALANCE);
            double tickValue = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_VALUE);
            double tickSize  = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_SIZE);
            double point     = SymbolInfoDouble(Symbol(), SYMBOL_POINT);
            double minLot    = 0.01; 
            
            double budgetDynamic = accountBalance * (inp_P3_DynamicRiskPercent / 100.0);
            double valuePerPointAtMinLot = tickValue * (point / tickSize) * minLot;
            double ceilingUSD = inp_P3_MaxRiskPoints * valuePerPointAtMinLot;
            double allowedRiskUSD = MathMin(budgetDynamic, ceilingUSD);
            
            double tradeRiskPoints = distRisk / point; 
            double tradeRiskUSD = tradeRiskPoints * valuePerPointAtMinLot;

            if (tradeRiskUSD > allowedRiskUSD) return profile; 

            // AUTHORIZE TRADE
            profile.misc = true;
            profile.request.type = orderType;
            profile.request.price = potentialEntry;
            profile.request.sl = potentialSL;
            profile.request.tp = potentialTP;
            
            // Log "Sweet Spot" Metrics
            string spotType = (isLongSignal) ? "L" : "S";
            profile.request.comment = StringFormat("P3-%s R:%.2f SweetSpot", spotType, rr);
            
            Print("SnapBack v2.6 Signal. Type:", spotType, " R:R:", rr);
        }
    }

    // --- 6. Profile Configuration ---
    if (profile.misc)
    {
        profile.name = "Profile 3: Snap-Back (H1) SweetSpot";
        profile.request.action = TRADE_ACTION_DEAL;
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.deviation = 10;
        profile.request.type_time = ORDER_TIME_GTC;
        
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
    }

    return profile;
}