import socket
import json
import os
try:
    from production.inference_engine import get_configured_engine
except ModuleNotFoundError:
    from inference_engine import get_configured_engine

# Configuration
HOST = '127.0.0.1'
PORT = 5555
LOG_FILE = "Live_Inference_Dump.jsonl"

# Dedup Cache: Stores "StrategyID_SignalCandleTime"
# Prevents logging the same approved trade multiple times per candle
SEEN_TRADES = set()

def recv_full_json(client_socket):
    """
    Helper to accumulate data until a valid JSON is formed.
    """
    buffer = b""
    client_socket.settimeout(5.0)
    
    while True:
        try:
            chunk = client_socket.recv(4096)
            if not chunk:
                break
            buffer += chunk
            try:
                decoded_str = buffer.decode('utf-8').strip().replace('\x00', '')
                if not decoded_str: continue
                json_obj = json.loads(decoded_str)
                return json_obj
            except json.JSONDecodeError:
                continue
        except socket.timeout:
            return None
        except Exception as e:
            return None
    return None

def log_inference_data(request, response):
    """
    Transforms the Live Request format back into Training Data format
    and saves it to disk if it meets criteria.
    """
    try:
        # 1. CRITERIA CHECK: Only log Approved trades
        if response.get('result', {}).get('verdict') is not True:
            return

        header = request.get('header', {})
        payload = request.get('payload', {})
        strat_id = header.get('strategy_id')
        
        # 2. DEDUP CHECK: Inspect H1 Context to find Signal Candle Time
        contexts = payload.get('contexts', [])
        h1_snap = next((c for c in contexts if c['timeframe'] == 16385), None)
        
        unique_key = ""
        if h1_snap and 'candles' in h1_snap and len(h1_snap['candles']) > 1:
            # We use the SIGNAL CANDLE time (Index 1) as the unique ID for this trade event
            # This ensures we don't log the same trade 50 times in the same hour
            signal_time = h1_snap['candles'][1]['time']
            unique_key = f"{strat_id}_{signal_time}"
        else:
            # Fallback if structure is weird
            unique_key = f"{strat_id}_{header.get('timestamp')}"

        if unique_key in SEEN_TRADES:
            return # Skip duplicate
        
        SEEN_TRADES.add(unique_key)

        # 3. RECONSTRUCT TRAINING FORMAT
        # Map the Request (Header/Payload) -> Training Schema (Flat Root)
        log_entry = {
            "profile": strat_id,
            "magic": header.get('magic_number'),
            "timestamp": header.get('timestamp'), # This is the Request Time
            "entry_logic": "[AI_INFERENCE_APPROVED]",
            "outcome": -1, # Unknown at this stage
            "contexts": contexts,
            "futures": []  # Empty array to strictly match schema (no future peeking)
        }

        # 4. WRITE TO FILE (Append Mode)
        with open(LOG_FILE, 'a') as f:
            f.write(json.dumps(log_entry) + "\n")
            
        print(f"   [LOGGER] Dumped Approved Trade: {unique_key}")

    except Exception as e:
        print(f"   [LOGGER ERROR] Failed to log: {e}")

def start_server():
    engine = get_configured_engine()
    
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, PORT))
    server.listen(5)
    
    # Create/Clear log file header if new
    if not os.path.exists(LOG_FILE):
        print(f"Creating new debug log: {LOG_FILE}")
    
    print(f"\n>>> AI ORACLE (Logger Enabled) READY. Listening on {HOST}:{PORT} <<<\n")
    
    while True:
        client_socket = None
        try:
            client_socket, addr = server.accept()
            request_json = recv_full_json(client_socket)
            
            if request_json:
                # A. Process
                response = engine.process_request(request_json)
                
                # B. Reply to MQL5
                response_data = json.dumps(response).encode('utf-8')
                client_socket.sendall(response_data)
                
                # C. Logging Hook
                if response.get("status") == "OK":
                    sid = response.get("correlation_id")
                    res = response.get("result")
                    print(f"[{sid}] Prob: {res['probability']} -> {res['verdict']}")
                    
                    # Call the logger
                    log_inference_data(request_json, response)
            
        except Exception as e:
            print(f"CRITICAL ERROR: {e}")
        finally:
            if client_socket:
                client_socket.close()

if __name__ == "__main__":
    start_server()
