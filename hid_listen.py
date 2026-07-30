#!/usr/bin/env python3
"""
Read raw HID input reports from the J09 ring via IOHIDManager (through the
`hid` package / hidapi), bypassing BLE GATT entirely. This taps the same
decoded HID report stream that Karabiner-Elements sees.

Usage: DYLD_LIBRARY_PATH=/opt/homebrew/Cellar/hidapi/0.15.0/lib python hid_listen.py
"""
import sys
import time
from datetime import datetime

import hid

VENDOR_ID = 0x248A
PRODUCT_ID = 0x8251


def main():
    devices = [d for d in hid.enumerate() if d["vendor_id"] == VENDOR_ID]
    if not devices:
        print("No J09 HID device found. Is it connected?")
        return

    for d in devices:
        print(f"usage_page={d['usage_page']} usage={d['usage']} path={d['path']}")

    # Open every distinct path we see (usually one, sometimes one per usage page).
    paths = sorted({d["path"] for d in devices})
    handles = []
    for p in paths:
        h = hid.Device(path=p)
        h.nonblocking = True
        handles.append((p, h))
        print(f"Opened {p}")

    print("Listening for raw HID reports. Ctrl+C to stop.\n")
    try:
        while True:
            for p, h in handles:
                try:
                    data = h.read(64, timeout=0)
                except Exception as e:
                    continue
                if data:
                    ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                    print(f"[{ts}] path={p} len={len(data)} hex={data.hex()} bytes={list(data)}")
            time.sleep(0.005)
    except KeyboardInterrupt:
        pass
    finally:
        for _, h in handles:
            h.close()


if __name__ == "__main__":
    main()
