// [UPDATE THIS FUNCTION]
// Profile 3 is using this TP
ulong TPstrategyMeanReversion(strategyAction action, MarketSnapshot &h1_ms)
{
    ulong magicNumber = 55501;
    ulong ticket = 0;
    int maxHoldBars = 8; // [NEW] 6 Hours Time Limit
    
    if (action == exit)
    {
        for (int i = 0; i < PositionsTotal(); i++)
        {
            ulong currentTicket = PositionGetTicket(i);
            if (PositionSelectByTicket(currentTicket))
            {
                if (PositionGetInteger(POSITION_MAGIC) == magicNumber)
                {
                    // --- 1. Time Decay Check ---
                    datetime openTime = (datetime)PositionGetInteger(POSITION_TIME);
                    double currentProfit = PositionGetDouble(POSITION_PROFIT);
                    
                    // Calculate bars elapsed on H1 since entry
                    int barsSinceEntry = iBarShift(Symbol(), h1_ms.timeframe, openTime);
                    
                    // If held too long AND failing/stagnant -> Cut it.
                    if (barsSinceEntry >= maxHoldBars && currentProfit < 0)
                    {
                        Print("Time Decay Exit triggered for Ticket ", currentTicket, ". Held ", barsSinceEntry, " bars. Profit: ", currentProfit);
                        ClosePosition(currentTicket, "TimeDecay_Exit");
                        continue; // Move to next position
                    }

                    // --- 2. Dynamic Take Profit Update ---
                    // Target is Opposite Bollinger Band (H1)
                    double upperCurrent = h1_ms.ibb_upper[candleBufferCount-1];
                    double lowerCurrent = h1_ms.ibb_lower[candleBufferCount-1];
                    
                    ENUM_POSITION_TYPE type = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
                    double dynamicTarget = (type == POSITION_TYPE_BUY) ? upperCurrent : lowerCurrent;
                    
                    double currentTP = PositionGetDouble(POSITION_TP);
                    double currentSL = PositionGetDouble(POSITION_SL);
                    
                    // Use Hotfix v2 Threshold Logic to update TP
                    string comment = "Squeeze Dynamic TP";
                    ModifyPositionSLTP(currentTicket, currentSL, dynamicTarget, comment);
                    ticket = currentTicket;
                }
            }
        }
    }
    return ticket;
}