import socket
import json
import struct
try:
    from production.inference_engine import get_configured_engine
except ModuleNotFoundError:
    from inference_engine import get_configured_engine

HOST = '127.0.0.1'
PORT = 5555
BUFFER_SIZE = 1024 * 1024  # 1MB Buffer for large snapshots

def start_server():
    # 1. Load the AI Brain
    engine = get_configured_engine()
    
    # 2. Setup Native TCP Socket
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_socket.bind((HOST, PORT))
    server_socket.listen(5)
    
    print(f"\n>>> AI ORACLE (NATIVE TCP) READY. Listening on {HOST}:{PORT} <<<\n")
    
    while True:
        try:
            # Accept Connection from MQL5
            client_socket, addr = server_socket.accept()
            # print(f"Connection from {addr}") # Optional logging
            
            # Read Data (Simple approach: Read once with large buffer)
            # In production, you might implement a length-prefix protocol
            data = client_socket.recv(BUFFER_SIZE)
            
            if data:
                # Decode
                request_str = data.decode('utf-8').strip()
                # Remove any null terminators MQL5 might send
                request_str = request_str.replace('\x00', '')
                
                if not request_str:
                    client_socket.close()
                    continue

                try:
                    request_json = json.loads(request_str)
                    
                    # Process
                    response = engine.process_request(request_json)
                    
                    # Send Response
                    response_str = json.dumps(response)
                    client_socket.sendall(response_str.encode('utf-8'))
                    
                    # Log
                    if response["status"] == "OK":
                        res = response["result"]
                        sid = response["correlation_id"]
                        print(f"[{sid}] Prob: {res['probability']} -> {res['verdict']}")
                        
                except json.JSONDecodeError as e:
                    err = {"status": "ERROR", "error": "Invalid JSON format"}
                    client_socket.sendall(json.dumps(err).encode('utf-8'))
                    print(f"JSON Error: {e}")
            
            # Close connection (Short-lived connection pattern is safer for MQL5)
            client_socket.close()
            
        except Exception as e:
            print(f"Server Error: {e}")

if __name__ == "__main__":
    start_server()
