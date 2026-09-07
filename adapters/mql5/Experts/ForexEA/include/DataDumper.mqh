// File: DataDumper.mqh
// Purpose: Serializes Strategy Profiles and MarketSnapshots to JSON for AI Training

#include "structs.mq5" // Ensure structs are visible

// Helper: Quote a string
string Q(string val) { return "\"" + val + "\""; }
// Helper: Key-Value Pair (String)
string KV(string key, string val) { return Q(key) + ":" + Q(val); }
// Helper: Key-Value Pair (Number)
string KVN(string key, double val) { return Q(key) + ":" + DoubleToString(val, 5); }
string KVI(string key, int val) { return Q(key) + ":" + IntegerToString(val); }

// --- Serializers for Nested Structs ---

string TrendResultToJSON(const TrendAnalysisResult &res)
{
   string json = "{";
   json += KVN("slope", res.slope) + ",";
   json += KVN("angle", res.angle) + ",";
   json += KVI("trend_type", (int)res.trend_type) + ",";
   json += KVN("intensity", res.intensityDegree) + ",";
   json += KVI("direction", res.direction) + ",";
   json += KVN("strength", res.strength) + ",";
   json += KVN("confidence", res.confidence);
   json += "}";
   return json;
}

string CandleToJSON(const Candlestick &c)
{
   string json = "{";
   json += KV("time", TimeToString(c.time)) + ",";
   json += KVN("o", c.open) + ",";
   json += KVN("h", c.high) + ",";
   json += KVN("l", c.low) + ",";
   json += KVN("c", c.close) + ",";
   json += KVN("v", c.volume);
   json += "}";
   return json;
}

// --- Array Serializers ---

string ArrayDoubleToJSON(const double &arr[])
{
   string json = "[";
   int size = ArraySize(arr);
   for(int i=0; i<size; i++) {
      json += DoubleToString(arr[i], 5);
      if(i < size-1) json += ",";
   }
   json += "]";
   return json;
}

string ArrayTrendToJSON(const TrendAnalysisResult &arr[])
{
   string json = "[";
   int size = ArraySize(arr);
   for(int i=0; i<size; i++) {
      json += TrendResultToJSON(arr[i]);
      if(i < size-1) json += ",";
   }
   json += "]";
   return json;
}

// [UPDATED] Added reverseOrder flag
string ArrayCandleToJSON(const Candlestick &arr[], bool reverseOrder)
{
   string json = "[";
   int size = ArraySize(arr);
   
   if (reverseOrder)
   {
      // Iterate Backwards: Size-1 (Oldest) -> 0 (Newest)
      // Turns [Newest...Oldest] into [Oldest...Newest]
      for(int i=size-1; i>=0; i--) {
         json += CandleToJSON(arr[i]);
         if(i > 0) json += ",";
      }
   }
   else
   {
      // Iterate Forwards: 0 -> Size-1
      for(int i=0; i<size; i++) {
         json += CandleToJSON(arr[i]);
         if(i < size-1) json += ",";
      }
   }
   
   json += "]";
   return json;
}

// --- Core Snapshot Serializer ---
// [UPDATED] DataDumper.mqh - SnapshotToJSON

string SnapshotToJSON(const MarketSnapshot &ms, bool reverseCandles)
{
   string json = "{";
   json += KV("time", TimeToString(ms.time)) + ",";
   json += KVI("timeframe", (int)ms.timeframe) + ",";
   
   // 1. Price Data
   json += Q("candles") + ":" + ArrayCandleToJSON(ms.candles, reverseCandles) + ",";
   json += KVN("recent_high", ms.recent_high) + ",";
   json += KVN("recent_low", ms.recent_low) + ",";
   
   // 2. Moving Averages
   json += Q("ma_5") + ":" + ArrayDoubleToJSON(ms.ma_5) + ",";
   json += Q("ma_5_trend") + ":" + ArrayTrendToJSON(ms.ma_5_trend) + ",";
   
   json += Q("sma_25") + ":" + ArrayDoubleToJSON(ms.sma_25) + ",";
   json += Q("sma_25_trend") + ":" + ArrayTrendToJSON(ms.sma_25_trend) + ",";
   
   json += Q("ema_50") + ":" + ArrayDoubleToJSON(ms.ema_50) + ",";
   json += Q("ema_50_trend") + ":" + ArrayTrendToJSON(ms.ema_50_trend) + ",";

   json += Q("ema_100") + ":" + ArrayDoubleToJSON(ms.ema_100) + ",";
   json += Q("ema_100_trend") + ":" + ArrayTrendToJSON(ms.ema_100_trend) + ",";

   json += Q("ema_200") + ":" + ArrayDoubleToJSON(ms.ema_200) + ",";
   json += Q("ema_200_trend") + ":" + ArrayTrendToJSON(ms.ema_200_trend) + ",";
   
   json += Q("lwa_240") + ":" + ArrayDoubleToJSON(ms.lwa_240) + ",";
   json += Q("lwa_240_trend") + ":" + ArrayTrendToJSON(ms.lwa_240_trend) + ",";
   
   // 3. Oscillators
   json += Q("rsi") + ":" + ArrayDoubleToJSON(ms.rsi) + ",";
   json += Q("rsi_trend") + ":" + ArrayTrendToJSON(ms.rsi_trend) + ",";
   
   json += Q("macd") + ":" + ArrayDoubleToJSON(ms.macd) + ",";
   json += Q("macd_signal") + ":" + ArrayDoubleToJSON(ms.macd_signal) + ",";
   json += Q("macd_histogram") + ":" + ArrayDoubleToJSON(ms.macd_histogram) + ",";
   json += Q("macd_trend") + ":" + ArrayTrendToJSON(ms.macd_trend) + ",";
   
   // 4. Trend Indicators (ADX + DMI)
   json += Q("adx_main") + ":" + ArrayDoubleToJSON(ms.adx_main) + ",";
   json += Q("adx_main_trend") + ":" + ArrayTrendToJSON(ms.adx_main_trend) + ",";
   
   // [NEW] Exporting DI+ and DI- for Trend Engine v1.0
   json += Q("di_plus") + ":" + ArrayDoubleToJSON(ms.adx_plus_di) + ",";
   json += Q("di_minus") + ":" + ArrayDoubleToJSON(ms.adx_minus_di) + ",";
   
   //json += Q("obv") + ":" + ArrayDoubleToJSON(ms.obv) + ",";
   //json += Q("obv_trend") + ":" + ArrayTrendToJSON(ms.obv_trend) + ",";
   
   // 5. Bollinger Bands
   json += Q("ibb_upper") + ":" + ArrayDoubleToJSON(ms.ibb_upper) + ",";
   json += Q("ibb_middle") + ":" + ArrayDoubleToJSON(ms.ibb_middle) + ",";
   json += Q("ibb_lower") + ":" + ArrayDoubleToJSON(ms.ibb_lower) + ",";
   
   // 6. ATR
   json += Q("atr") + ":" + ArrayDoubleToJSON(ms.atr);
   
   json += "}";
   return json;
}


// [UPDATED] DataDumper.mqh

void DumpProfileToJSON(const strategyProfile &profile)
{
   // 1. Sanitize Name
   string cleanName = profile.name;
   StringReplace(cleanName, ":", ""); 
   StringReplace(cleanName, "/", "");
   
   string filename = "AI_Training_Data_" + cleanName + ".jsonl";
   int file_handle = FileOpen(filename, FILE_WRITE | FILE_READ | FILE_TXT | FILE_ANSI);
   
   if (file_handle != INVALID_HANDLE)
   {
      FileSeek(file_handle, 0, SEEK_END);
      
      string json = "{";
      json += KV("profile", profile.name) + ",";
      json += KVI("magic", (int)profile.magic) + ",";
      
      json += KV("entry_logic", profile.entry) + ",";
      //json += KV("timestamp", TimeToString(TimeCurrent())) + ","; // Dump Time
      
      // --- [NEW] GROUND TRUTH DATA ---
      // 1. Explicit Direction (0=BUY, 1=SELL)
      // We check the specific enum to ensure accuracy.
      int dir = -1;
      if (profile.request.type == ORDER_TYPE_BUY) dir = 0;
      else if (profile.request.type == ORDER_TYPE_SELL) dir = 1;
      
      json += KVI("signal_direction", dir) + ",";

      // 2. Explicit Signal Price (The exact Ask/Bid)
      // This allows Python to calculate R:R including Spread costs.
      json += KVN("signal_price", profile.request.price) + ",";
      // -----------------------------      

      // [UPDATE 2] Signal Timestamp (From Context, not Wall Clock)
      // We use the timestamp of the first snapshot (usually TTF/H1) to represent signal time.
      datetime signalTime = TimeCurrent(); 
      if(ArraySize(profile.contextSnapshots) > 0)
      {
         signalTime = profile.contextSnapshots[0].time; 
      }
      json += KV("timestamp", TimeToString(signalTime)) + ",";
      
      // --- 1. HISTORY CONTEXTS ---
      // [CRITICAL UPDATE] Reverse Candles = TRUE
      // This flips the History (Newest...Oldest) to Chronological (Oldest...Newest)
      json += Q("contexts") + ":[";
      int countC = ArraySize(profile.contextSnapshots);
      for(int i=0; i<countC; i++)
      {
         json += SnapshotToJSON(profile.contextSnapshots[i], true); 
         if(i < countC-1) json += ",";
      }
      json += "],"; 
      
      // --- 2. FUTURE HORIZONS ---
      // [CRITICAL UPDATE] Reverse Candles = FALSE
      // Future data is already chronological (from CopyRates index)
      json += Q("futures") + ":[";
      int countF = ArraySize(profile.futureSnapshots);
      for(int i=0; i<countF; i++)
      {
         json += SnapshotToJSON(profile.futureSnapshots[i], false);
         if(i < countF-1) json += ",";
      }
      json += "]";
      
      json += "}";
      
      FileWrite(file_handle, json);
      FileClose(file_handle);
   }
}


