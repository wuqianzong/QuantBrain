// [DEBUG VERSION] AIDataManager.mqh
#include "DataDumper.mqh" 
#include "structs.mq5"

struct PendingAIContext
{
   ulong    ticket;
   datetime entryTime;
   strategyProfile profile; 
};

PendingAIContext ContextBuffer[];

// --- Cache Entry ---
void AI_Cache_Entry(ulong ticket, const strategyProfile &p)
{
   if (!MQLInfoInteger(MQL_TESTER)) return;

   int size = ArraySize(ContextBuffer);
   ArrayResize(ContextBuffer, size + 1);
   
   ContextBuffer[size].ticket = ticket;
   ContextBuffer[size].entryTime = TimeCurrent();
   ContextBuffer[size].profile = p;
   
   Print("AI BUFFER: Added Ticket ", ticket, " at ", TimeToString(TimeCurrent()));
}

// --- Helper: Fetch Future Data (Range Fix) ---
// [FIXED] AIDataManager.mqh - CollectFutureWindow

void CollectFutureWindow(datetime entryTime, ENUM_TIMEFRAMES tf, MarketSnapshot &outSnapshot)
{
   outSnapshot.timeframe = tf;
   outSnapshot.time = entryTime;
   
   // 1. Find the specific index of the Entry Candle relative to NOW
   // iBarShift returns the index offset (0 = Current, 10 = Past).
   int entryIndex = iBarShift(Symbol(), tf, entryTime);
   
   // 2. Define the Target Window (Correction applied)
   // We want 24 bars TOTAL.
   // Bar 1: The Entry Candle (Index: entryIndex)
   // Bar 24: The 23rd Future Candle (Index: entryIndex - 23)
   //
   // MQL5 CopyRates(start_pos, count) grabs indices: [start_pos] to [start_pos + count - 1].
   // To include the Entry Candle as the "Oldest" bar in this set, 
   // the "End" of the copy range must be 'entryIndex'.
   // Therefore, 'start_pos' (the Newest Index) must be: entryIndex - 23.
   
   int startIndex = entryIndex - 59; 
   
   // Safety Check: Ensure we haven't shifted into negative indices (future that doesn't exist yet)
   if (startIndex < 0) 
   {
      Print("AI ERROR: Not enough history for TF ", tf, ". Waiting for more bars...");
      return; 
   }
   
   MqlRates rates[];
   // Copy exactly 24 bars.
   // This grabs indices [startIndex] to [startIndex + 23]
   // e.g., if entryIndex=24: Grabs [1] to [24].
   // Result: rates[0] = Index 24 (Entry Candle, Oldest). rates[23] = Index 1 (Newest).
   int copied = CopyRates(Symbol(), tf, startIndex, 60, rates);
   
   if (copied == 60)
   {
      ArrayResize(outSnapshot.candles, copied);
      
      // Transfer to Snapshot (Preserving Chronological Order from CopyRates)
      // rates[0] is the Entry Candle. rates[23] is the furthest future candle.
      for(int i=0; i<copied; i++)
      {
         outSnapshot.candles[i].time  = rates[i].time;
         outSnapshot.candles[i].open  = rates[i].open;
         outSnapshot.candles[i].high  = rates[i].high;
         outSnapshot.candles[i].low   = rates[i].low;
         outSnapshot.candles[i].close = rates[i].close;
         outSnapshot.candles[i].volume= (double)rates[i].tick_volume;
      }
   }
   else
   {
      Print("AI ERROR: Failed to copy future rates for TF ", tf, " Copied: ", copied);
   }
}


// --- Check & Dump (Debug Enabled) ---
// [FIXED] AI_Check_Pending_Futures - Bar Counting Logic

void AI_Check_Pending_Futures()
{
   if (ArraySize(ContextBuffer) == 0) return;

   // Loop Backwards
   for(int i = ArraySize(ContextBuffer) - 1; i >= 0; i--)
   {
      strategyProfile p = ContextBuffer[i].profile;
      bool isReady = true;
      
      // Check every timeframe in the profile
      int countContexts = ArraySize(p.contextSnapshots);
      for(int k=0; k<countContexts; k++)
      {
         ENUM_TIMEFRAMES tf = p.contextSnapshots[k].timeframe;
         
         // [FIX] Use iBars to count actual candles available AFTER entry
         // We verify if there are bars available later than the Entry Time
         
         datetime entryTime = ContextBuffer[i].entryTime;
         
         // Count bars from EntryTime to Current Time
         int barsAvailable = Bars(Symbol(), tf, entryTime, TimeCurrent());
         
         // Bars() includes the entry bar, so we need > 24 to ensure 24 FUTURE bars exist.
         // Ideally: Entry Bar + 24 Future Bars = 25 Bars Total
         if (barsAvailable < 61) 
         {
            isReady = false;
            break;
         }
      }
      
      if (isReady)
      {
         // [NO CHANGE BELOW] Data Collection Logic ...
         ArrayResize(p.futureSnapshots, countContexts);
         for(int k=0; k<countContexts; k++)
         {
            ENUM_TIMEFRAMES tf = p.contextSnapshots[k].timeframe;
            CollectFutureWindow(ContextBuffer[i].entryTime, tf, p.futureSnapshots[k]);
         }
         
         DumpProfileToJSON(p); // Assuming you updated DumpProfile to remove extra args
         
         // Remove from Buffer
         for(int j=i; j<ArraySize(ContextBuffer)-1; j++)
         {
            ContextBuffer[j] = ContextBuffer[j+1];
         }
         ArrayResize(ContextBuffer, ArraySize(ContextBuffer)-1);
      }
   }
}