import socket
import json
import os
import traceback # Added for detailed error tracing
try:
    from production.inference_engine import get_configured_engine
except ModuleNotFoundError:
    from inference_engine import get_configured_engine

# Configuration
HOST = '127.0.0.1'
PORT = 5555
LOG_FILE = "Live_Inference_Dump.jsonl"

# Dedup Cache: Stores "StrategyID_SignalCandleTime"
SEEN_TRADES = set()

def recv_full_json(client_socket):
    """
    Helper to accumulate data until a valid JSON is formed.
    Includes CRASH DUMP for incomplete packets.
    """
    buffer = b""
    # INCREASED TIMEOUT: Large payloads need more time
    client_socket.settimeout(10.0) 
    
    while True:
        try:
            # INCREASED CHUNK SIZE: Read more data per cycle (4KB -> 32KB)
            chunk = client_socket.recv(32768)
            
            if not chunk:
                # Client closed connection unexpectedly
                if len(buffer) > 0:
                    print(f"[DEBUG WARN] Client disconnected with incomplete buffer: {len(buffer)} bytes")
                break
            
            buffer += chunk
            
            # Try to decode
            try:
                # Fast check: Do we even look like we are done? 
                # (Optimization to avoid expensive json.loads on partial data)
                decoded_str = buffer.decode('utf-8').strip().replace('\x00', '')
                if not decoded_str.endswith('}'):
                    continue
                
                json_obj = json.loads(decoded_str)
                return json_obj
                
            except json.JSONDecodeError:
                # JSON not complete yet, keep reading...
                continue
                
        except socket.timeout:
            print(f"\n[CRITICAL ERROR] Socket Timeout! Total bytes received: {len(buffer)}")
            
            # --- CRASH DUMP ANALYSIS ---
            try:
                partial_str = buffer.decode('utf-8', errors='replace')
                print(f"Start of data: {partial_str[:100]}")
                print(f"End of data:   {partial_str[-100:]}")
                
                # Save to file for inspection
                dump_filename = "ERROR_packet_dump.txt"
                with open(dump_filename, "w", encoding='utf-8') as f:
                    f.write(partial_str)
                print(f"DUMPED FAILED REQUEST TO: {dump_filename}")
                print("ACTION: Open this file. Scroll to the end. See which array is cutting off.\n")
            except Exception as e:
                print(f"Could not dump buffer: {e}")
                
            return None
            
        except Exception as e:
            print(f"[DEBUG ERROR] Unexpected socket error: {e}")
            return None
            
    return None
def log_inference_data(request, response):
    """
    Transforms the Live Request format back into Training Data format
    """
    try:
        if response.get('result', {}).get('verdict') is not True:
            return

        header = request.get('header', {})
        payload = request.get('payload', {})
        strat_id = header.get('strategy_id')
        
        contexts = payload.get('contexts', [])
        h1_snap = next((c for c in contexts if c['timeframe'] == 16385), None)
        
        unique_key = ""
        if h1_snap and 'candles' in h1_snap and len(h1_snap['candles']) > 1:
            signal_time = h1_snap['candles'][1]['time']
            unique_key = f"{strat_id}_{signal_time}"
        else:
            unique_key = f"{strat_id}_{header.get('timestamp')}"

        if unique_key in SEEN_TRADES:
            return 
        
        SEEN_TRADES.add(unique_key)

        log_entry = {
            "profile": strat_id,
            "magic": header.get('magic_number'),
            "timestamp": header.get('timestamp'),
            "entry_logic": "[AI_INFERENCE_APPROVED]",
            "outcome": -1,
            "contexts": contexts,
            "futures": [] 
        }

        with open(LOG_FILE, 'a') as f:
            f.write(json.dumps(log_entry) + "\n")
            
        print(f"   [LOGGER] Dumped Approved Trade: {unique_key}")

    except Exception as e:
        print(f"   [LOGGER ERROR] Failed to log: {e}")

def start_server():
    try:
        engine = get_configured_engine()
    except Exception as e:
        print(f"CRITICAL: Failed to load AI Engine. {e}")
        return

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind((HOST, PORT))
    except OSError as e:
        print(f"CRITICAL: Port {PORT} is occupied. Is server already running? {e}")
        return

    server.listen(5)
    
    if not os.path.exists(LOG_FILE):
        print(f"Creating new debug log: {LOG_FILE}")
    
    print(f"\n>>> AI ORACLE (Logger & Debug Enabled) READY. Listening on {HOST}:{PORT} <<<\n")
    
    while True:
        client_socket = None
        try:
            client_socket, addr = server.accept()
            
            # --- DEBUG: Connection Accepted ---
            # print(f"[DEBUG] Connection from {addr}") 

            request_json = recv_full_json(client_socket)
            
            if request_json:
                try:
                    # A. Process
                    response = engine.process_request(request_json)
                    
                    # B. Reply to MQL5
                    response_data = json.dumps(response).encode('utf-8')
                    client_socket.sendall(response_data)
                    
                    # C. Logging Hook
                    if response.get("status") == "OK":
                        sid = response.get("correlation_id")
                        res = response.get("result")
                        # Reduce log spam: Only print VERDICTS or ERRORS
                        # print(f"[{sid}] Prob: {res['probability']} -> {res['verdict']}")
                        if res['verdict']:
                             print(f"[{sid}] *** APPROVED *** Prob: {res['probability']}")

                        #log_inference_data(request_json, response)
                except Exception as e:
                     print(f"[ENGINE ERROR] Processing failed: {e}")
                     traceback.print_exc() # Print full stack trace
            else:
                # This catches the 'Empty Response' cause on the Python side
                print("[WARN] Received Empty or Invalid Request from MT5. Closing connection.")

        except Exception as e:
            print(f"CRITICAL SERVER ERROR: {e}")
            traceback.print_exc()
        finally:
            if client_socket:
                client_socket.close()

if __name__ == "__main__":
    start_server()
