// Version: 3.6 (Hybrid Guard Implemented)
//+------------------------------------------------------------------+
//|        Strategy Profile 4: The Recycler (Execution Alpha)        |
//+------------------------------------------------------------------+
//| Description: Recycles valid Profile 3 signals with poor R:R      |
//| by placing Limit Orders to force a Target R:R.                   |
//| Update v3.6:                                                     |
//| 1. Implemented Hybrid Volatility Guard.                          |
//|    - Checks risk based on Limit Price vs SL.                     |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"

// [NEW INPUTS] Hybrid Volatility Guard for Profile 4
// Optimization Range: Dyn(0.5-1.5), MaxPoints(300-700)
double inp_P4_DynamicRiskPercent = 2.0; 
double inp_P4_MaxRiskPoints      = 700.0;

strategyProfile DefineStrategy_Profile_4(
    MarketSnapshot &h1_ms,   // Generic H1 Snapshot
    MarketSnapshot &trendMS, // H4 Snapshot (Macro Filter)
    double basicLot,
    double riskMultiplier,
    double Recycle_Target_RR // [OPTIMIZATION INPUT] Passed from Main EA
)
{
    strategyProfile profile;
    profile.misc = false; 

    // --- 0. Index Setup ---
    int iCurrent = candleBufferCount - 1;
    int iSignal  = candleBufferCount - 2;

    // --- 1. Inherit "Sniper" Safety Filters ---
    double adxValue = h1_ms.adx_main[iSignal];
    if (adxValue >= 30 && adxValue <= 40) return profile;
    
    double atrValue = h1_ms.atr[iSignal];
    if (atrValue < 0.0010 || atrValue > 0.0050) return profile;
    
    double rsiH4 = trendMS.rsi[iSignal];
    //if (rsiH4 < 40) return profile;

    double rsiH1 = h1_ms.rsi[iSignal];

    double upperSignal = h1_ms.ibb_upper[iSignal];
    double lowerSignal = h1_ms.ibb_lower[iSignal];
    double openSignal  = h1_ms.candles[iSignal].open;
    double closeSignal = h1_ms.candles[iSignal].close;
    double highSignal  = h1_ms.candles[iSignal].high;
    double lowSignal   = h1_ms.candles[iSignal].low;

    double upperCurrent = h1_ms.ibb_upper[iCurrent];
    double lowerCurrent = h1_ms.ibb_lower[iCurrent];

    // --- 2. Base Signal Identification ---
    bool isLongSignal = (lowSignal <= lowerSignal) && (closeSignal > openSignal);
    bool isShortSignal = (highSignal >= upperSignal) && (closeSignal < openSignal);

    if (!isLongSignal && !isShortSignal) return profile;

    // --- 3. The "Recycle" Trigger & Pricing Logic ---

    double ask = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
    double bid = SymbolInfoDouble(Symbol(), SYMBOL_BID);
    double atrCurrent = h1_ms.atr[iCurrent];

    double marketEntry = 0;
    double hardSL = 0;
    double hardTP = 0;
    ENUM_ORDER_TYPE orderType = ORDER_TYPE_BUY_LIMIT;

    if (isLongSignal) {
        marketEntry = ask;
        hardSL = lowSignal - (0.2 * atrCurrent);
        hardTP = upperCurrent;
        orderType = ORDER_TYPE_BUY_LIMIT;
    } else {
        marketEntry = bid;
        hardSL = highSignal + (0.2 * atrCurrent);
        hardTP = lowerCurrent;
        orderType = ORDER_TYPE_SELL_LIMIT;
    }

    if (MathAbs(hardTP - hardSL) < 0.0050) return profile;
    
    double distReward = MathAbs(hardTP - marketEntry);
    double distRisk   = MathAbs(marketEntry - hardSL);
    if (distRisk < 0.00001) distRisk = 0.00001; 
    double rawRatio = distReward / distRisk;

    if (rawRatio > 0.6 && rawRatio <= 0.7)
    {
        double limitPrice = (hardTP + (Recycle_Target_RR * hardSL)) / (1.0 + Recycle_Target_RR);
        
        long digits = SymbolInfoInteger(Symbol(), SYMBOL_DIGITS);
        limitPrice = NormalizeDouble(limitPrice, (int)digits);

        double candleRange = highSignal - lowSignal;
        double tolerance = candleRange * 0.10;
        bool isStructurallySafe = false;

        if (orderType == ORDER_TYPE_BUY_LIMIT) {
            if (limitPrice >= (lowSignal - tolerance)) isStructurallySafe = true;
        } else {
            if (limitPrice <= (highSignal + tolerance)) isStructurallySafe = true;
        }

        if (isStructurallySafe)
        {
            // [HYBRID VOLATILITY GUARD - P4 IMPLEMENTATION]
            // ---------------------------------------------------------
            // 1. Calculate Risk Distance (Limit Price vs Hard SL)
            double riskDistance = MathAbs(limitPrice - hardSL);
            
            // 2. Prepare Valuation Constants
            double accountBalance = AccountInfoDouble(ACCOUNT_BALANCE);
            double tickValue = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_VALUE);
            double tickSize  = SymbolInfoDouble(Symbol(), SYMBOL_TRADE_TICK_SIZE);
            double point     = SymbolInfoDouble(Symbol(), SYMBOL_POINT);
            double minLot    = 0.01; 
            
            // 3. Step A (Dynamic): Budget based on Account Balance
            double budgetDynamic = accountBalance * (inp_P4_DynamicRiskPercent / 100.0);
            
            // 4. Step B (Ceiling): Max Risk Points converted to Money
            double valuePerPointAtMinLot = tickValue * (point / tickSize) * minLot;
            double ceilingUSD = inp_P4_MaxRiskPoints * valuePerPointAtMinLot;

            // 5. Step C (Hybrid Limit)
            double allowedRiskUSD = MathMin(budgetDynamic, ceilingUSD);
            
            // 6. Calculate Actual Trade Risk in USD (at Min Lot)
            double tradeRiskPoints = riskDistance / point;
            double tradeRiskUSD = tradeRiskPoints * valuePerPointAtMinLot;

            // 7. The Check
            if (tradeRiskUSD > allowedRiskUSD)
            {
                if (tradeRiskUSD > allowedRiskUSD + 0.01) {
                    Print("Profile 4 Signal Blocked: Hybrid Volatility Guard.",
                          " Risk($): ", DoubleToString(tradeRiskUSD, 2),
                          " > Limit($): ", DoubleToString(allowedRiskUSD, 2));
                }
                return profile; // ABORT
            }
            // ---------------------------------------------------------

            // --- 4. Execution ---
            profile.misc = true;
            profile.request.action = TRADE_ACTION_PENDING;
            profile.request.type = orderType;
            profile.request.symbol = Symbol();
            profile.request.volume = basicLot * riskMultiplier;
            profile.request.price = limitPrice;
            profile.request.sl = hardSL;
            profile.request.tp = hardTP;
            profile.request.deviation = 10;
            profile.request.magic = 55504; 
            
            profile.request.type_time = ORDER_TIME_SPECIFIED; 
            profile.request.expiration = TimeCurrent() + 3600*2; 

            // Telemetry
            double discountPips = MathAbs(marketEntry - limitPrice) * 10000;
            string logComment = StringFormat("R:%.2f W:%.0f A:%.0f H1:%.0f H4:%.0f", 
                                rawRatio, MathAbs(hardTP-hardSL)*10000, atrValue*10000, rsiH1, rsiH4);
            profile.request.comment = logComment;
            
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
            
            Print("Profile 4 (Recycler) Activated. Raw:", rawRatio, " Target:", Recycle_Target_RR, " Limit:", limitPrice);
        }
    }

    return profile;
}