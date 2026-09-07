//+------------------------------------------------------------------+
//|      Exit Strategy for Mean-Reversion (Profiles 8 & 9)           |
//|------------------------------------------------------------------+
//| This is a simple exit manager. It does not apply any complex     |
//| trailing stops. It lets trades hit their pre-defined TP (the     |
//| middle band) or their structural SL.                             |
//+------------------------------------------------------------------+

// We only need the structs for the 'action' enum
#include "..\structs.mq5" 

ulong TPstrategyMeanReversion2(strategyAction action)
{
    // Define the magic numbers for this module
    ulong magicLong = 738348;
    ulong magicShort = 638348;
    
    ulong ticket = 0;

    if(action == exit)
    {
        if(PositionsTotal() > 0)
        {
            // Loop backwards by index, get ticket, then select
            for(int i = PositionsTotal() - 1; i >= 0; i--)
            {
                // --- THIS IS THE CORRECTED LOGIC ---
                ulong positionTicket = PositionGetTicket(i);
                if(positionTicket == 0) continue;
                if(!PositionSelectByTicket(positionTicket)) continue;
                // --- END CORRECTION ---
                
                ulong positionMagic = PositionGetInteger(POSITION_MAGIC);
                
                // Check if this position belongs to our MR strategies
                if(positionMagic == magicLong || positionMagic == magicShort)
                {
                    // --- This strategy is intentionally simple ---
                    // We do not apply any trailing stops.
                    // We let the trade hit its original, structural
                    // Take Profit (the Middle Band) or its
                    // initial Stop Loss (ATR-based).
                    
                    // We can add logic here later if needed (e.g., "timeout" after X bars)
                    
                    ticket = positionTicket; // Report we're "managing" it
                }
            }
        }
    }
    return ticket;
}

