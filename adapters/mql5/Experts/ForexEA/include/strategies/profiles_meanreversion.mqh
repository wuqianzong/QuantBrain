//+------------------------------------------------------------------+
//|         Strategy Profiles 8 & 9: Mean-Reversion                  |
//|------------------------------------------------------------------+
//| Defines the "Sidewalks" strategy.                                |
//| - profile 8: Buy at Lower BB + RSI Oversold                      |
//| - profile 9: Sell at Upper BB + RSI Overbought                   |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"
#include "..\regime_filter.mq5" // We need this to check the regime

//+------------------------------------------------------------------+
//| Defines and checks conditions for Profile 8 (MR Long)            |
//+------------------------------------------------------------------+
strategyProfile DefineStrategy_Profile_8(
    MarketSnapshot &tradeMS,
    MarketSnapshot &comparedMS,
    MarketSnapshot &scopeMS,
    MarketSnapshot &trendMS,
    double basicLot,
    double riskMultiplier,
    string rsiComment
)
{
    strategyProfile profile;
    profile.misc = false; // Default to not matched

    // --- 1. REGIME FILTER ---
    // This strategy is ONLY allowed to trade if the market is in a confirmed sideways regime.
    ENUM_MARKET_REGIME regime = GetMarketRegime2(trendMS);
    if (regime != REGIME_TRENDING)
    {
        return profile; // Not a sideways market, do not trade.
    }

    // --- 2. ENTRY SIGNALS (Buy Low) ---
    bool priceAtSupport = SymbolInfoDouble(Symbol(), SYMBOL_ASK) <= trendMS.ibb_lower[candleBufferCount-1];
    bool rsiIsOversold = scopeMS.rsi[candleBufferCount-1] < 30;

    if (priceAtSupport && rsiIsOversold)
    {
        profile.misc = true;

        // --- CONFIGURE THE PROFILE ---
        profile.name = "profile 8: Mean-Reversion LONG";
        profile.scope = "[PERIOD_H4][PERIOD_M30]"; // Operates on H4
        profile.trendTRD = "[uptrend][Potential downtrend][downtrend][Potential uptrend]"; // All trends ok
        profile.trendSTF = "[Potential uptrend][uptrend][Potential downtrend][downtrend]"; // All trends ok
        profile.entry = "[Entry downtrend]"; // Must match a valid entry type
        profile.rsiPatternSwitchTRD = false;
        profile.rsiPatternSwitchSTF = false;
        profile.rsiPatternTRD="";
        profile.rsiPatternSTF="";

        profile.rsiRangeSwitch[0]=false;  //TTF
        profile.rsiRangeSwitch[1]=false;  //CTF
        profile.rsiRangeSwitch[2]=false;  //STF
        profile.rsiRangeSwitch[3]=true;  //TRD
        profile.rsiRangeMin[0]=0;
        profile.rsiRangeMax[0]=100;
        profile.rsiRangeMin[1]=30;
        profile.rsiRangeMax[1]=100;
        profile.rsiRangeMin[2]=30;
        profile.rsiRangeMax[2]=100;        
        profile.rsiRangeMin[3] = 35;   // H4 RSI
        profile.rsiRangeMax[3] = 40;  // Must be < 30

        // --- CONFIGURE THE TRADE REQUEST ---
        profile.request.action = TRADE_ACTION_DEAL;
        profile.request.type = ORDER_TYPE_BUY;
        profile.request.magic = 738348; // *** NEW, UNIQUE MAGIC NUMBER ***
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.price = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
        
        // Structural SL: 2 * ATR below the entry price
        profile.request.sl = profile.request.price - (trendMS.atr[candleBufferCount-1] * 2.0);
        
        // Take Profit: The "mean" (Middle Bollinger Band)
        profile.request.tp = trendMS.ibb_middle[candleBufferCount-1]; 
        
        profile.request.expiration = TimeCurrent() + 60 * 960;
        profile.request.deviation = 10;
        profile.request.type_time = ORDER_TIME_SPECIFIED;
        profile.request.comment = "[" + StringSubstr(EnumToString(scopeTimeframe), StringLen(EnumToString(scopeTimeframe)) - 2) + "]MR-L8:" + rsiComment;
        profile.request.comment = EnumToString(regime)+"RSI"+MathRound(trendMS.rsi[candleBufferCount-1])+"ADX"+MathRound(trendMS.adx_main[candleBufferCount-1]);
    }

    return profile;
}


//+------------------------------------------------------------------+
//| Defines and checks conditions for Profile 9 (MR Short)           |
//+------------------------------------------------------------------+
strategyProfile DefineStrategy_Profile_9(
    MarketSnapshot &tradeMS,
    MarketSnapshot &comparedMS,
    MarketSnapshot &scopeMS,
    MarketSnapshot &trendMS,
    double basicLot,
    double riskMultiplier,
    string rsiComment
)
{
    strategyProfile profile;
    profile.misc = false; // Default to not matched

    // --- 1. REGIME FILTER ---
    ENUM_MARKET_REGIME regime = GetMarketRegime2(trendMS);
    //if (regime != REGIME_SIDEWAYS_CONFIRMED)
    //{
        //return profile; // Not a sideways market, do not trade.
    //}

    // --- 2. ENTRY SIGNALS (Sell High) ---
    bool priceAtResistance = SymbolInfoDouble(Symbol(), SYMBOL_BID) >= trendMS.ibb_upper[candleBufferCount-1];
    bool rsiIsOverbought = trendMS.rsi[candleBufferCount-1] > 70;

    if (priceAtResistance && rsiIsOverbought)
    {
        profile.misc = true;

        // --- CONFIGURE THE PROFILE ---
        profile.name = "profile 9: Mean-Reversion SHORT";
        profile.scope = "[PERIOD_H4][PERIOD_M30]"; // Operates on H4
        profile.trendTRD = "[uptrend][Potential downtrend][downtrend][Potential uptrend]"; // All trends ok
        profile.trendSTF = "[Potential uptrend][uptrend][Potential downtrend][downtrend]"; // All trends ok
        profile.entry = "[Entry uptrend]"; // Must match a valid entry type
        
        profile.rsiRangeMin[3] = 70;  // H4 RSI
        profile.rsiRangeMax[3] = 100; // Must be > 70

        // --- CONFIGURE THE TRADE REQUEST ---
        profile.request.action = TRADE_ACTION_DEAL;
        profile.request.type = ORDER_TYPE_SELL;
        profile.request.magic = 638348; // *** NEW, UNIQUE MAGIC NUMBER ***
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.price = SymbolInfoDouble(Symbol(), SYMBOL_BID);
        
        // Structural SL: 2 * ATR above the entry price
        profile.request.sl = profile.request.price + (trendMS.atr[candleBufferCount-1] * 2.0);
        
        // Take Profit: The "mean" (Middle Bollinger Band)
        profile.request.tp = trendMS.ibb_middle[candleBufferCount-1];
        
        profile.request.expiration = TimeCurrent() + 60 * 960;
        profile.request.deviation = 10;
        profile.request.type_time = ORDER_TIME_SPECIFIED;
        profile.request.comment = "[" + StringSubstr(EnumToString(scopeTimeframe), StringLen(EnumToString(scopeTimeframe)) - 2) + "]MR-S9:" + rsiComment;
    }

    return profile;
}
