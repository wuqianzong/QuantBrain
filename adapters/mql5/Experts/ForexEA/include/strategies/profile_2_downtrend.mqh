//+------------------------------------------------------------------+
//|                 Strategy Profile 2: Follow Downtrend             |
//|------------------------------------------------------------------+
//| Description: This is the core trend-following strategy for       |
//| entering SHORT trades at the start or continuation of a          |
//| confirmed downtrend.                                             |
//+------------------------------------------------------------------+

#include "..\structs.mq5"
#include "..\marketSnapshots.mq5"
#include "..\regime_filter.mq5"
#include "..\TradeFrequencyManager.mqh"

//+------------------------------------------------------------------+
//| Defines and checks the entry conditions for Profile 2            |
//| This function contains all the logic formerly in the main        |
//| initializeStrategyProfiles function for id=2.                    |
//+------------------------------------------------------------------+
strategyProfile DefineStrategy_Profile_2(
    MarketSnapshot &tradeMS,
    MarketSnapshot &comparedMS,
    MarketSnapshot &scopeMS,
    MarketSnapshot &trendMS,
    double basicLot,
    double riskMultiplier,
    string rsiComment
)
{
    //Print("check");
    strategyProfile profile;
    //profile.timeframe = PERIOD_H4;
    profile.misc = false; // Default to not matched
    profile.magic=10; //trend following rule based
    profile.request.magic = 63834;
    if (!IsEntryAllowed(profile.request.magic, PERIOD_H4, true)) return profile;

    // --- This is the original complex IF condition for profile id=2 ---
    if
    (
        (
            //Scenarios
            (
                //Downtrend start
                (
                    1==1 &&
                    //Prerequisite
                    trendMS.adx_plus_di[candleBufferCount-2]<trendMS.adx_minus_di[candleBufferCount-2]+0 &&
                    //Trend
                    (
                        (
                            trendMS.histogram_trend[0].trend_type==TREND_DOWNWARD
                        ) ||
                        (
                            trendMS.macd[candleBufferCount-1]<trendMS.macd_signal[candleBufferCount-1] &&
                            trendMS.macd[candleBufferCount-2]<trendMS.macd_signal[candleBufferCount-2] &&
                            trendMS.rsi[candleBufferCount-1]>40 &&
                            trendMS.macd_trend[0].trend_type==TREND_DOWNWARD &&
                            SymbolInfoDouble(Symbol(),SYMBOL_BID)<trendMS.lwa_240[candleBufferCount-1]
                        )
                    ) &&
                    //Filter
                    (
                        (
                            (
                                //trendMS.adx_plus_di[candleBufferCount-2]<trendMS.adx_minus_di[candleBufferCount-2]+0 &&
                                (
                                    (
                                        trendMS.ema_50[candleBufferCount-1]>trendMS.lwa_240[candleBufferCount-1] &&
                                        trendMS.adx_plus_di[candleBufferCount-1]>10 &&
                                        trendMS.ibb_lower_trend[1].trend_type!=TREND_DOWNWARD
                                    ) ||
                                    (
                                        trendMS.ema_50[candleBufferCount-1]<trendMS.lwa_240[candleBufferCount-1] &&
                                        trendMS.adx_minus_di[candleBufferCount-2]-trendMS.adx_plus_di[candleBufferCount-2]<=13
                                    )
                                )
                            )
                        ) //||
                    )
                )
            ) &&
            //Trend requirements
            (
                //During downtrend
                (
                    trendMS.ema_50[candleBufferCount-1]<trendMS.lwa_240[candleBufferCount-1] &&
                    (
                        (
                            //trendMS.macd_signal[candleBufferCount-2]<0 &&
                            trendMS.sma_25_trend[0].trend_type==TREND_DOWNWARD
                        ) ||
                        (
                            //trendMS.macd_signal[candleBufferCount-2]>=0 &&
                            (
                                trendMS.macd_signal[candleBufferCount-2]<trendMS.atr[candleBufferCount-2]*0.1 ||
                                SymbolInfoDouble(Symbol(),SYMBOL_BID)>trendMS.lwa_240[candleBufferCount-1]
                            )
                        )
                    )
                ) ||
                //During uptrend (pullback)
                (
                    trendMS.ema_50[candleBufferCount-1]>trendMS.lwa_240[candleBufferCount-1] &&
                    (
                        (
                            trendMS.ema_100_trend[0].trend_type==TREND_UPWARD &&
                            trendMS.ema_100[candleBufferCount-2]>trendMS.lwa_240[candleBufferCount-2] &&
                            trendMS.macd_trend[0].trend_type==TREND_DOWNWARD &&
                            trendMS.macd_histogram[candleBufferCount-2]<0 &&
                            trendMS.rsi[candleBufferCount-2]>40
                        ) ||
                        (
                            trendMS.ema_100_trend[0].trend_type!=TREND_UPWARD &&
                            trendMS.rsi[candleBufferCount-2]>50
                        )
                    )
                )
            )
        )
    )
    {
        // --- CONDITIONS MET! ---
        //Print("check");
        profile.misc = true;

        // --- CONFIGURE THE PROFILE PARAMETERS ---
        profile.name = "profile 2: Follow downtrend (downtrend start)";
        profile.scope = "[PERIOD_H4][PERIOD_M30]";
        profile.trendTRD = "[uptrend][Potential downtrend][downtrend]";
        profile.trendSTF = "[Potential uptrend][uptrend][Potential downtrend][downtrend]";
        profile.entry = "[Entry downtrend]";
        profile.rsiPatternSwitchTRD = false;
        profile.rsiPatternSwitchSTF = false;
        profile.rsiPatternTRD="";
        profile.rsiPatternSTF="";

        profile.rsiRangeSwitch[0]=true;  //TTF
        profile.rsiRangeSwitch[1]=true;  //CTF
        profile.rsiRangeSwitch[2]=true;  //STF
        profile.rsiRangeSwitch[3]=true;  //TRD
        profile.rsiRangeMin[0]=0;
        profile.rsiRangeMax[0]=100;
        profile.rsiRangeMin[1]=30;
        profile.rsiRangeMax[1]=100;
        profile.rsiRangeMin[2]=30;
        profile.rsiRangeMax[2]=100;
        profile.rsiRangeMin[3]=32;  //35
        profile.rsiRangeMax[3]=75;  //65,RSI uptrend is not strong enough to keep going up if RSI is already above 60, especially in case of H4 potential uptrend

        // --- CONFIGURE THE TRADE REQUEST ---
        profile.request.magic = 63834;
        profile.request.symbol = Symbol();
        profile.request.volume = basicLot * riskMultiplier;
        profile.request.deviation = 10;
        profile.request.type_time = ORDER_TIME_SPECIFIED;
        profile.request.comment = "[" + StringSubstr(EnumToString(scopeTimeframe), StringLen(EnumToString(scopeTimeframe)) - 2) + "]D2:" + rsiComment;

        double atrNumber = 10 * trendMS.adx_main[candleBufferCount - 1] / 22;
        atrNumber = MathMax(atrNumber, 7);
        atrNumber = MathMin(atrNumber, 15);

        if (
            (SymbolInfoDouble(Symbol(), SYMBOL_BID) > trendMS.ema_200[candleBufferCount - 1] - trendMS.atr[candleBufferCount - 1] * 1.0 &&
             SymbolInfoDouble(Symbol(), SYMBOL_BID) < trendMS.ema_200[candleBufferCount - 1] + trendMS.atr[candleBufferCount - 1] * 1.0) &&
            trendMS.ema_100[candleBufferCount - 1] > trendMS.lwa_240[candleBufferCount - 1]
        )
        {
            profile.request.action = TRADE_ACTION_PENDING;
            profile.request.type = ORDER_TYPE_SELL_LIMIT;
            profile.request.price = SymbolInfoDouble(Symbol(), SYMBOL_BID) + trendMS.atr[candleBufferCount - 1] * 1.5;
            profile.request.expiration = TimeCurrent() + 60 * 960 * 5;
        }
        else if (trendMS.ibb_middle_trend[1].trend_type == TREND_UPWARD && (trendMS.ema_50[candleBufferCount-1] > trendMS.lwa_240[candleBufferCount-1] && trendMS.adx_main[candleBufferCount-2] < 22))
        {
            profile.request.action = TRADE_ACTION_PENDING;
            profile.request.type = ORDER_TYPE_SELL_LIMIT;
            profile.request.price = SymbolInfoDouble(Symbol(), SYMBOL_BID) + trendMS.atr[candleBufferCount - 1] * 0.5;
            profile.request.expiration = TimeCurrent() + 60 * 960 * 5;
        }
        else
        {
            profile.request.action = TRADE_ACTION_DEAL;
            profile.request.type = ORDER_TYPE_SELL;
            profile.request.price = SymbolInfoDouble(Symbol(), SYMBOL_BID);
            profile.request.expiration = TimeCurrent() + 60 * 960 * 1;
        }

        profile.request.sl = profile.request.price + trendMS.atr[candleBufferCount - 1] * 1.5;
        profile.request.tp = profile.request.price - 0.02;
    }

    return profile; // Return the configured (or empty) profile
}

