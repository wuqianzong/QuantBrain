//File: MQL5\Include\AIOracleService.mqh
//+------------------------------------------------------------------+
//|                                              AIOracleService.mqh |
//|                   AI Oracle (Native TCP Version)                 |
//+------------------------------------------------------------------+
#include "DataDumper.mqh" 
#include <NativeSocket.mqh> 

input string inp_AI_IP   = "127.0.0.1";
input int    inp_AI_Port = 5555;

class AIOracleService
{
private:
   CNativeSocket *socket; 
   bool isInitialized;

public:
   AIOracleService() { isInitialized = false; }
   ~AIOracleService() { Shutdown(); }

   bool Initialize()
   {
      socket = new CNativeSocket();
      isInitialized = true;
      return true;
   }

   void Shutdown()
   {
      if (CheckPointer(socket) == POINTER_DYNAMIC) {
         socket.Close();
         delete socket;
         socket = NULL;
      }
      isInitialized = false;
   }

   // --- Protocol Packet Builder (UPDATED) ---
   string PreparePacket(string strategyID, long magic, MarketSnapshot &snapshots[], double signalPrice, int signalDirection)
   {
      string jsonHeader = "{";
      jsonHeader += "\"request_type\":\"PREDICT\",";
      jsonHeader += "\"strategy_id\":\"" + strategyID + "\",";
      jsonHeader += "\"magic_number\":" + IntegerToString(magic) + ",";
      jsonHeader += "\"timestamp\":\"" + TimeToString(TimeCurrent()) + "\"";
      jsonHeader += "}";

      string jsonContexts = "[";
      int size = ArraySize(snapshots);
      for(int i=0; i<size; i++) {
         jsonContexts += SnapshotToJSON(snapshots[i], true); 
         if (i < size - 1) jsonContexts += ",";
      }
      jsonContexts += "]";

      // [CRITICAL UPDATE] Injecting Signal Price & Direction into Payload
      string packet = "{";
      packet += "\"header\":" + jsonHeader + ",";
      packet += "\"payload\": {";
      packet += "\"signal_price\":" + DoubleToString(signalPrice, 5) + ",";
      packet += "\"signal_direction\":" + IntegerToString(signalDirection) + ",";
      packet += "\"contexts\":" + jsonContexts;
      packet += "}"; // End payload
      packet += "}"; // End packet
      
      return packet;
   }

   // --- Main Interface (UPDATED SIGNATURE) ---
   bool AskOracle(string strategyID, long magic, MarketSnapshot &snapshots[], double signalPrice, int signalDirection, double &outProbability)
   {
      if (!isInitialized) Initialize();

      // 1. Prepare Data
      string requestPacket = PreparePacket(strategyID, magic, snapshots, signalPrice, signalDirection);
      
      // 2. Connect
      if (!socket.Connect(inp_AI_IP, inp_AI_Port)) {
         Print("AI ORACLE: Connection Failed");
         return false;
      }
      Print("Oracle connected!");

      // 3. Send
      if (!socket.Send(requestPacket)) {
         Print("AI ORACLE: Send Failed");
         socket.Close();
         return false;
      }
      Print("Oracle Sent:"+requestPacket);

      // 4. Receive
      string response = socket.Receive();
      socket.Close(); 
      
      if (response == "") {
         Print("AI ORACLE: Empty Response");
         return false;
      }
      Print("Oracle response:"+response);     

      // 5. Parse
      bool oracleVerdict = (StringFind(response, "\"verdict\": true") > 0 || StringFind(response, "\"verdict\":true") > 0);
      
      int pIndex = StringFind(response, "\"probability\":");
      if (pIndex > 0) {
         string temp = StringSubstr(response, pIndex + 14); 
         int comma = StringFind(temp, ",");
         if (comma == -1) comma = StringFind(temp, "}");
         if (comma > 0) outProbability = StringToDouble(StringSubstr(temp, 0, comma));
      }

      return oracleVerdict;
   }
};

AIOracleService AI_Oracle;