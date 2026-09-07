//+------------------------------------------------------------------+
//|                                        TradeFrequencyManager.mqh |
//|      Professional Trade Frequency & Cool-down Logic (Debug Mode) |
//+------------------------------------------------------------------+
#property strict

//+------------------------------------------------------------------+
//| TradeFrequencyManager.mqh                                        |
//+------------------------------------------------------------------+
bool IsEntryAllowed2(ulong magicNumber, ENUM_TIMEFRAMES controlTF, bool blockIfJustExited)
{
   // 1. Remove the temporary bypass
   // return true; 

   datetime currentBarTime = iTime(Symbol(), controlTF, 0);
   datetime now = TimeCurrent();
   
   // --- LOCK 1: CHECK ACTIVE POSITIONS (Prevent multiple entries on same bar) ---
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if (PositionGetInteger(POSITION_MAGIC) == magicNumber)
      {
         datetime openTime = (datetime)PositionGetInteger(POSITION_TIME);
         
         // FIXED: If position opened on this bar, BLOCK entry.
         if (openTime >= currentBarTime)
         {
            return false; 
         }
      }
   }

   // --- LOCK 2: CHECK PENDING ORDERS (Prevent stacking pending orders on same bar) ---
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if (OrderGetInteger(ORDER_MAGIC) == magicNumber)
      {
         datetime setupTime = (datetime)OrderGetInteger(ORDER_TIME_SETUP);
         if (setupTime >= currentBarTime)
         {
            return false; 
         }
      }
   }

   // --- LOCK 3: CHECK HISTORY (Prevent re-entry if SL/TP hit on same bar) ---
   if (HistorySelect(currentBarTime, now)) 
   {
      int deals = HistoryDealsTotal();
      for(int i = 0; i < deals; i++)
      {
         ulong ticket = HistoryDealGetTicket(i);
         long dealMagic = HistoryDealGetInteger(ticket, DEAL_MAGIC);
         
         if (dealMagic == magicNumber)
         {
            long entryType = HistoryDealGetInteger(ticket, DEAL_ENTRY);
            datetime dealTime = (datetime)HistoryDealGetInteger(ticket, DEAL_TIME);

            // Check if we already entered on this bar
            if (entryType == DEAL_ENTRY_IN)
            {
               if (dealTime >= currentBarTime) 
               {
                  return false; 
               }
            }
         }
      }
   }
   
   return true; // No activity on this bar -> Green Light
}



// Core Function: Returns TRUE if we are allowed to trade， Real one
bool IsEntryAllowed(ulong magicNumber, ENUM_TIMEFRAMES controlTF, bool blockIfJustExited)  
{
   //return true; //temporairy for AI data collection 
   datetime currentBarTime = iTime(Symbol(), controlTF, 0);
   datetime now = TimeCurrent();
   
   // [DEBUG] Identify what we are checking
   // Print("Checking Frequency: Magic ", magicNumber, " TF ", EnumToString(controlTF), " BarTime ", TimeToString(currentBarTime));

   // --- LOCK 1: CHECK ACTIVE POSITIONS ---
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if (PositionGetInteger(POSITION_MAGIC) == magicNumber)
      {
         datetime openTime = (datetime)PositionGetInteger(POSITION_TIME);
         if (openTime >= currentBarTime)
         {
            //Print("BLOCK: Active Position ", ticket, " exists on this candle. (Magic: ", magicNumber, ")");
            //return true;
            return false; 
         }
      }
   }

   // --- LOCK 2: CHECK PENDING ORDERS ---
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if (OrderGetInteger(ORDER_MAGIC) == magicNumber)
      {
         datetime setupTime = (datetime)OrderGetInteger(ORDER_TIME_SETUP);
         if (setupTime >= currentBarTime)
         {
            //Print("BLOCK: Pending Order ", ticket, " exists on this candle. (Magic: ", magicNumber, ")");
            return false; 
         }
      }
   }

   // --- LOCK 3: CHECK HISTORY (Closed Trades) ---
   if (HistorySelect(currentBarTime, now)) 
   {
      int deals = HistoryDealsTotal();
      for(int i = 0; i < deals; i++)
      {
         ulong ticket = HistoryDealGetTicket(i);
         long dealMagic = HistoryDealGetInteger(ticket, DEAL_MAGIC);
         
         // [CRITICAL] Check if this deal belongs to our Magic
         if (dealMagic == magicNumber)
         {
            long entryType = HistoryDealGetInteger(ticket, DEAL_ENTRY);
            datetime dealTime = (datetime)HistoryDealGetInteger(ticket, DEAL_TIME);

            // A. Check for Entry (prevent double entry)
            if (entryType == DEAL_ENTRY_IN)
            {
               if (dealTime >= currentBarTime) 
               {
                  //Print("BLOCK: Already entered (Deal ", ticket, ") on this candle. (Magic: ", magicNumber, ")");
                  return false; 
               }
            }
            
            // B. Check for Exit (Cool-down Logic)
            if (blockIfJustExited)
            {
               if (entryType == DEAL_ENTRY_OUT || entryType == DEAL_ENTRY_OUT_BY)
               {
                  if (dealTime >= currentBarTime) 
                  {
                     //Print("BLOCK: Just Exited (Deal ", ticket, ") on this candle. Cooling down. (Magic: ", magicNumber, ")");
                     //return true; //temporary
                     return false;
                  }
               }
            }
         }
      }
   }
   
   return true; // Green Light
}