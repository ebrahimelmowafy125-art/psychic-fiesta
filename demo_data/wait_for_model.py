"""Waits until the model service answers on /health (loading PyTorch + the weights can take a while)."""
import sys
import time
import urllib.request

URL = "http://localhost:8000/health"
deadline = time.time() + 240
while time.time() < deadline:
    try:
        urllib.request.urlopen(URL, timeout=2)
        print("Model service is up.")
        sys.exit(0)
    except Exception:  # noqa: BLE001
        time.sleep(2)
print("Model service did not start in time (see its window for the error).")
sys.exit(0)
