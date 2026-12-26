import threading
from .engine import run_worker

def start_worker():
    t = threading.Thread(target=run_worker, name="deribit-websocket-worker", daemon=True)
    t.start()
    return t
