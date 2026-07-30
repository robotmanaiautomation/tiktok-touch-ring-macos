#!/usr/bin/env python3
"""
BLE sniffer for the TikTok Touch Ring J09 (zhuhai_jieli, VID 0x248A / PID 0x8251).

Usage:
    python sniffer.py scan            # find the ring's BLE address/name
    python sniffer.py dump [ADDR]     # connect, enumerate all services/characteristics
    python sniffer.py listen [ADDR]   # connect, subscribe to every notify/indicate
                                       # characteristic, and log raw bytes with
                                       # timestamps to stdout + a log file

Before running `dump`/`listen`, forget/unpair the ring in
System Settings -> Bluetooth, so bleak can do a raw GATT connection
instead of macOS treating it as a paired HID mouse.
"""
import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

# Raw CoreBluetooth access (pyobjc) so we can grab a peripheral that macOS's
# own HID stack already holds a connection to, instead of racing bluetoothd
# for a fresh advertisement-based connection (which it wins almost every time).
from CoreBluetooth import CBUUID
from Foundation import NSArray
from bleak.backends.corebluetooth.CentralManagerDelegate import CentralManagerDelegate

KNOWN_SERVICE_UUIDS = [
    "00001812-0000-1000-8000-00805f9b34fb",  # HID (claimed by macOS)
    "0000180a-0000-1000-8000-00805f9b34fb",  # Device Information
    "0000180f-0000-1000-8000-00805f9b34fb",  # Battery
    "0000ae30-0000-1000-8000-00805f9b34fb",  # Vendor specific
    "0000ae40-0000-1000-8000-00805f9b34fb",  # Vendor specific
]

TARGET_NAME_HINTS = ("J09", "TikTok", "Touch Ring", "Ring")
VENDOR_ID = 0x248A
PRODUCT_ID = 0x8251

LOG_PATH = Path(__file__).parent / "capture.log"


def log(msg: str, fh=None):
    line = f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {msg}"
    print(line)
    if fh:
        fh.write(line + "\n")
        fh.flush()


async def scan():
    print("Scanning for 10s... put the ring in range and make sure it's NOT")
    print("paired as a system Bluetooth device (forget it first if it is).\n")
    devices = await BleakScanner.discover(timeout=10.0, return_adv=True)
    found = []
    for d, adv in devices.values():
        name = d.name or adv.local_name or ""
        is_hint = any(h.lower() in name.lower() for h in TARGET_NAME_HINTS)
        if is_hint or VENDOR_ID in (adv.manufacturer_data or {}):
            found.append((d, adv))
        print(f"{d.address}  rssi={adv.rssi:>4}  name={name!r}  "
              f"mfg_data={dict(adv.manufacturer_data or {})}  "
              f"service_uuids={adv.service_uuids}")
    print("\nLikely matches:")
    for d, adv in found:
        print(f"  -> {d.address}  {d.name or adv.local_name}")
    if not found:
        print("  (none matched by name/vendor id — look through the full list above)")


async def resolve_device(name_hint: str = "J09"):
    """CoreBluetooth UUIDs for BLE peripherals are ephemeral per-session on
    macOS, so re-scan fresh right before connecting instead of trusting a
    previously captured address."""
    print(f"Scanning for a device matching {name_hint!r}...")
    dev = await BleakScanner.find_device_by_filter(
        lambda d, adv: (d.name or adv.local_name or "").find(name_hint) != -1,
        timeout=10.0,
    )
    if dev is None:
        raise SystemExit(f"Could not find a device matching {name_hint!r}. "
                          f"Is the ring on and in range?")
    print(f"Found {dev.address} ({dev.name})")
    return dev


async def takeover_connect(name_hint: str = "J09") -> "BleakClient | None":
    """Once macOS's own Bluetooth HID stack has claimed the ring, it stops
    general-advertising, so BleakScanner will never see it again and we can
    never win a fresh connect race. But CoreBluetooth on macOS multiplexes
    multiple app connections onto the *same* physical link — an app can grab
    a peripheral that's already connected system-wide via
    retrieveConnectedPeripheralsWithServices_, without disturbing the
    existing connection. This tries that path first.
    """
    manager = CentralManagerDelegate()
    await manager.wait_until_ready()

    cbuuids = NSArray.alloc().initWithArray_(
        [CBUUID.UUIDWithString_(u) for u in KNOWN_SERVICE_UUIDS]
    )
    peripherals = manager.central_manager.retrieveConnectedPeripheralsWithServices_(cbuuids)

    match = None
    for p in peripherals:
        if name_hint in (p.name() or ""):
            match = p
            break

    if match is None:
        return None

    address = match.identifier().UUIDString()
    print(f"Found already-connected peripheral: {address} ({match.name()})")
    device = BLEDevice(address=address, name=match.name(), details=(match, manager))
    client = BleakClient(device)
    try:
        await asyncio.wait_for(client.connect(), timeout=8.0)
    except Exception as e:
        print(f"Takeover connect failed: {e}")
        return None

    if client.is_connected:
        print(f"Connected via takeover to {address}")
        return client
    return None


async def race_connect(name_hint: str = "J09", overall_timeout: float = 120.0) -> BleakClient:
    """The ring can only hold one BLE connection at a time, and macOS's own
    HID stack will auto-claim it the moment it starts advertising (often
    within a second or two). So instead of scan-then-connect as two slow
    phases, connect the instant we see the FIRST advertisement, and keep
    retrying fast in case macOS wins the first heat. Before racing at all,
    though, try to take over an already-established macOS connection.
    """
    client = await takeover_connect(name_hint)
    if client is not None:
        return client

    print("No existing macOS connection to take over; falling back to scan race...")
    deadline = time.monotonic() + overall_timeout
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        found = asyncio.Event()
        box = {}

        def cb(device, adv):
            name = device.name or adv.local_name or ""
            if name_hint in name and not found.is_set():
                box["device"] = device
                found.set()

        async with BleakScanner(detection_callback=cb) as scanner:
            try:
                await asyncio.wait_for(found.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                continue

        device = box["device"]
        client = BleakClient(device)
        try:
            await asyncio.wait_for(client.connect(), timeout=12.0)
        except Exception as e:
            print(f"  attempt {attempt}: connect failed ({e!r}); retrying...")
            # The underlying CoreBluetooth connect may still complete after
            # our timeout gave up on it; disconnect to avoid an orphaned
            # delegate whose futures get torn down while callbacks are still
            # in flight (crashes with AttributeError from PeripheralDelegate).
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5.0)
            except Exception:
                pass
            continue

        if client.is_connected:
            print(f"  attempt {attempt}: connected to {device.address}")
            return client

    raise SystemExit(
        f"Could not win the connection race after {overall_timeout:.0f}s. "
        f"macOS keeps grabbing it first — try power-cycling the ring so it "
        f"starts advertising fresh right after this script starts scanning."
    )


async def dump(address: str):
    client = await race_connect()
    try:
        print(f"Connected: {client.is_connected}\n")
        for s in client.services:
            print(f"Service: {s.uuid}  ({s.description})")
            for c in s.characteristics:
                props = ", ".join(c.properties)
                print(f"  Char: {c.uuid}  [{props}]  handle={c.handle}")
                for desc in c.descriptors:
                    print(f"    Desc: {desc.uuid} handle={desc.handle}")
                if "read" in c.properties:
                    try:
                        val = await client.read_gatt_char(c.uuid)
                        print(f"    -> read value: {val.hex()} ({val!r})")
                    except Exception as e:
                        print(f"    -> read failed: {e}")
        print("\nDone. Copy this output so we can pick which characteristics to subscribe to.")
    finally:
        await client.disconnect()


async def listen(address: str):
    fh = open(LOG_PATH, "a")
    client = await race_connect()
    try:
        log(f"Connected: {client.is_connected}", fh)

        notify_chars = []
        for s in client.services:
            for c in s.characteristics:
                if "notify" in c.properties or "indicate" in c.properties:
                    notify_chars.append(c)

        if not notify_chars:
            log("No notify/indicate characteristics found!", fh)
            return

        def make_handler(char_uuid, service_uuid):
            def handler(_, data: bytearray):
                log(f"NOTIFY svc={service_uuid} char={char_uuid} "
                    f"len={len(data)} hex={data.hex()} bytes={list(data)}", fh)
            return handler

        for c in notify_chars:
            svc_uuid = c.service_uuid if hasattr(c, "service_uuid") else "?"
            try:
                await client.start_notify(c.uuid, make_handler(c.uuid, svc_uuid))
                log(f"Subscribed: {c.uuid} (svc {svc_uuid}) props={list(c.properties)}", fh)
            except Exception as e:
                log(f"Subscribe failed for {c.uuid}: {e}", fh)

        log("Listening. Perform gestures/button presses now. Ctrl+C to stop.", fh)
        try:
            while True:
                await asyncio.sleep(1)
                if not client.is_connected:
                    log("Disconnected.", fh)
                    break
        except KeyboardInterrupt:
            pass
        finally:
            for c in notify_chars:
                try:
                    await client.stop_notify(c.uuid)
                except Exception:
                    pass
            log("=== session end ===\n", fh)
            fh.close()
    finally:
        await client.disconnect()


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    addr = sys.argv[2] if len(sys.argv) > 2 else None

    if cmd == "scan":
        asyncio.run(scan())
    elif cmd == "dump":
        asyncio.run(dump(addr))
    elif cmd == "listen":
        asyncio.run(listen(addr))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
