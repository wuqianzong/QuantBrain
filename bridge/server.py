import zmq
import json
try:
    from production.inference_engine import get_configured_engine
except ModuleNotFoundError:
    from inference_engine import get_configured_engine

def start_server():
    # Load the Engine (and all strategy models)
    engine = get_configured_engine()
    
    context = zmq.Context()
    socket = context.socket(zmq.REP)
    socket.bind("tcp://127.0.0.1:5555")
    
    print("\n>>> AI ORACLE READY. Listening on Port 5555 <<<\n")
    
    while True:
        try:
            message = socket.recv()
            print(">>> Message Received! Processing...")
            request_json = json.loads(message.decode('utf-8'))
            
            # Route to Engine
            response = engine.process_request(request_json)
            
            socket.send(json.dumps(response).encode('utf-8'))
            
            # Log successful predictions
            if response.get("status") == "OK":
                sid = response.get("correlation_id")
                res = response.get("result")
                print(f"[{sid}] Prob: {res['probability']} -> {res['verdict']}")

        except Exception as e:
            error_resp = {"status": "ERROR", "error": str(e)}
            socket.send(json.dumps(error_resp).encode('utf-8'))

if __name__ == "__main__":
    start_server()
