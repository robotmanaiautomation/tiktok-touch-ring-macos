import os
import time

DEBUG = os.environ.get("RING_DEBUG") == "1"


def log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)
