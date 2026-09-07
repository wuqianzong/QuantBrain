//+------------------------------------------------------------------+
//|       Strategy Profile 1: Follow Uptrend (Uptrend Continue)      |
//|------------------------------------------------------------------+
//| Description: This is a core trend-following strategy for         |
//| entering LONG trades during a confirmed, continuing uptrend.     |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"
#include "..\regime_filter.mq5"
#include "..\TradeFrequencyManager.mqh"

//+------------------------------------------------------------------+
//| Defines and checks the entry conditions for Profile 1            |
//+------------------------------------------------------------------+
strategyProfile DefineStrategy_Profile_1(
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
    //profile.timeframe = PERIOD_H4;
    profile.magic=10; //trend following rule based
    profile.request.magic=73834;
    profile.misc = false; // Default to not matched
    
    if (!IsEntryAllowed(profile.request.magic, PERIOD_H4, true)) return profile;
    


    // --- LOGIC CHECK (Coarse Filter from original initializeStrategyProfiles) ---
    // This is the initial check. If it passes, misc is set to true.
    // The fine-grained check is handled by isStrategyProfileMatched in the main file.
    if
    (
        (
            //Scenarios
            (
                //New ADX based strategy
                (
                    1==1 &&
                    //Prerequisite
                    trendMS.adx_plus_di[candleBufferCount-2]>trendMS.adx_minus_di[candleBufferCount-2] &&
                    //trend
                    (
                        trendMS.histogram_trend[0].trend_type==TREND_UPWARD ||
                        (
                            trendMS.macd[candleBufferCount-1]>trendMS.macd_signal[candleBufferCount-1] &&
                            trendMS.macd[candleBufferCount-2]>trendMS.macd_signal[candleBufferCount-2] &&
                            trendMS.macd[candleBufferCount-3]>trendMS.macd_signal[candleBufferCount-3]
                        )
                    ) &&
                    //filter
                    (
                        (
                            trendMS.ema_50[candleBufferCount-1]>=trendMS.lwa_240[candleBufferCount-1] &&
                            trendMS.adx_minus_di[candleBufferCount-2]>10 &&
                            (
                                (
                                    trendMS.macd[candleBufferCount-1]>0 &&
                                    trendMS.ema_50_trend[0].trend_type==TREND_UPWARD &&
                                    trendMS.macd_trend[0].trend_type==TREND_UPWARD
                                ) ||
                                (
                                    trendMS.ema_100_trend[0].trend_type!=TREND_UPWARD &&
                                    trendMS.adx_plus_di_trend[0].trend_type==TREND_UPWARD &&
                                    trendMS.macd_histogram[candleBufferCount-2]>0 &&
                                    trendMS.macd_trend[0].trend_type==TREND_UPWARD
                                )
                            )
                        ) ||
                        (
                            trendMS.ema_50[candleBufferCount-1]<trendMS.lwa_240[candleBufferCount-1] &&
                            trendMS.rsi[candleBufferCount-2]<50 &&
                            (SymbolInfoDouble(Symbol(),SYMBOL_ASK)-trendMS.candles[3].low)/trendMS.atr[candleBufferCount-2]<=1.5 &&
                            (
                                (
                                    trendMS.ema_100_trend[0].trend_type==TREND_UPWARD
                                ) ||
                                (
                                    trendMS.ema_100_trend[0].trend_type!=TREND_UPWARD &&
                                    trendMS.ema_100[candleBufferCount-2]<trendMS.lwa_240[candleBufferCount-2] &&
                                    trendMS.macd_histogram[candleBufferCount-2]>0 &&
                                    trendMS.macd_trend[0].trend_type==TREND_UPWARD &&
                                    trendMS.rsi[candleBufferCount-2]<50
                                )
                            )
                        )
                    )
                )
            ) &&
            //Price Trend requirements
            (
                //Price uptrend
                (
                    SymbolInfoDouble(Symbol(),SYMBOL_ASK)>trendMS.sma_25[candleBufferCount-1]
                ) ||
                //Price downtrend
                (
                    SymbolInfoDouble(Symbol(),SYMBOL_ASK)<trendMS.sma_25[candleBufferCount-1]
                )
            ) &&
            //Scope requirements
            (
                (
                    trendMS.ema_50[candleBufferCount-1]>trendMS.lwa_240[candleBufferCount-1]
                ) ||
                (
                    trendMS.ema_50[candleBufferCount-1]<trendMS.lwa_240[candleBufferCount-1]
                )
            )
        )
    )
    {
        profile.misc = true; // Coarse filter passed!
    }

    // --- CONFIGURE THE PROFILE PARAMETERS & TRADE REQUEST ---
    // This information is always populated, but the trade is only triggered
    // if profile.misc is true AND isStrategyProfileMatched passes.
    
    profile.name="profile 1: Follow uptrend (uptrend continue)";
    profile.scope="[PERIOD_H4][PERIOD_M30]";
    profile.trendTRD="[Potential uptrend][uptrend][Potential downtrend][downtrend]";
    profile.trendSTF="[Potential uptrend][uptrend][Potential downtrend][downtrend]";
    profile.entry="[Entry uptrend]";
    
    profile.rsiPatternSwitchTRD=false;
    profile.rsiPatternSwitchSTF=false;
    profile.rsiPatternTRD="[RSI uptrend][RSI continue uptrend]";
    profile.rsiPatternSTF="[RSI uptrend][RSI continue uptrend]";
    
    profile.rsiRangeSwitch[0]=true;  //TTF
    profile.rsiRangeSwitch[1]=true;  //CTF
    profile.rsiRangeSwitch[2]=true;  //STF
    profile.rsiRangeSwitch[3]=true;  //TRD
    profile.rsiRangeMin[0]=0;
    profile.rsiRangeMax[0]=100;
    profile.rsiRangeMin[1]=0;
    profile.rsiRangeMax[1]=100;
    profile.rsiRangeMin[2]=0;
    profile.rsiRangeMax[2]=100;
    profile.rsiRangeMin[3]=30;
    profile.rsiRangeMax[3]=68;
    
    profile.request.action = TRADE_ACTION_DEAL;
    profile.request.type = ORDER_TYPE_BUY;
    profile.request.price = SymbolInfoDouble(Symbol(),SYMBOL_ASK);
    profile.request.symbol = Symbol();
    profile.request.volume = basicLot*riskMultiplier;
    profile.request.sl = profile.request.price - MathMax(trendMS.atr[candleBufferCount-1]*1.5,0.003);
    profile.request.tp = SymbolInfoDouble(Symbol(),SYMBOL_ASK)+0.05000;
    profile.request.expiration = TimeCurrent() + 60*960;
    profile.request.deviation = 10;
    profile.request.type_time = ORDER_TIME_SPECIFIED;
    profile.request.magic = 73834;
    profile.request.comment = "["+StringSubstr(EnumToString(scopeTimeframe),StringLen(EnumToString(scopeTimeframe))-2)+"]U"+IntegerToString(1)+"2:"+rsiComment;

    return profile;
}

