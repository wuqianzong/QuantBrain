//+------------------------------------------------------------------+
//|                  Regime Filter Module (v3.0)                     |
//|------------------------------------------------------------------+
//| Identifies the current market regime based on ADX and BBW.       |
//| This is the 3-stage filter design.                               |
//+------------------------------------------------------------------+

#include "marketSnapshots.mq5" // Assumes this is in the Include folder

// --- Enum for Market States ---
enum ENUM_MARKET_REGIME
{
    REGIME_TRENDING,             // Strong trend: ADX > 25
    REGIME_TRANSITION_TO_TREND,  // "The Coil": ADX is low but rising
    REGIME_TRANSITION_TO_SIDEWAYS, // Trend is fading: ADX > 22 but is falling
    REGIME_SIDEWAYS_CONFIRMED    // Confirmed chop: ADX is low and not rising
};

//+------------------------------------------------------------------+
//| Calculates Bollinger Band Width normalized by ATR                |
//+------------------------------------------------------------------+
double GetNormalizedBBW(MarketSnapshot &snapshot)
{
    if(snapshot.atr[candleBufferCount-1] == 0) return 0; // Avoid divide-by-zero
    
    double bbw = snapshot.ibb_upper[candleBufferCount-1] - snapshot.ibb_lower[candleBufferCount-1];
    return bbw / snapshot.atr[candleBufferCount-1];
}

//+------------------------------------------------------------------+
//| Main function to get the current market regime                   |
//+------------------------------------------------------------------+
ENUM_MARKET_REGIME GetMarketRegime2(MarketSnapshot &snapshot)
{
    double current_adx = snapshot.adx_main[candleBufferCount-1];
    TREND_TYPE adx_trend = snapshot.adx_main_trend[0].trend_type;
    
    // --- Define Thresholds ---
    double adx_trending_threshold = 25.0; // Above this is a strong trend
    double adx_sideways_threshold = 22.0; // Below this is a weak trend
    
    // --- STAGE 1: REGIME_TRENDING ---
    if(current_adx >= adx_trending_threshold)
    {
        return REGIME_TRENDING;
    }

    // --- STAGE 3: REGIME_TRANSITION_TO_TREND (The "Coil") ---
    // ADX is low, but it's rising (energy is building)
    if(current_adx < adx_sideways_threshold && adx_trend == TREND_UPWARD)
    {
        return REGIME_TRANSITION_TO_TREND;
    }

    // --- STAGE 1 (Part 2): REGIME_TRANSITION_TO_SIDEWAYS ---
    // ADX is in a mid-range (or high) and is clearly falling
    if(current_adx >= adx_sideways_threshold && adx_trend == TREND_DOWNWARD)
    {
        return REGIME_TRANSITION_TO_SIDEWAYS;
    }

    // --- STAGE 2: REGIME_SIDEWAYS_CONFIRMED ---
    // ADX is low and is NOT rising (i.e., it's flat or falling)
    if(current_adx < adx_sideways_threshold && (adx_trend != TREND_UPWARD))
    {
        // Secondary Check: Is volatility also low?
        double bbw_ratio = GetNormalizedBBW(snapshot);
        if (bbw_ratio < 3.0) // If bands are narrow
        {
             return REGIME_SIDEWAYS_CONFIRMED;
        }
    }

    // Default case if no other condition is met
    // (e.g., ADX is between 22-25 and rising, we'll consider this "trending")
    return REGIME_TRENDING; 
}

