"""Main daemon loop: connect to the ring over BLE HID (via IOHIDManager /
the `hid` package), parse reports, and dispatch them into the gesture and
button state machines. Auto-reconnects if the ring drops or was never
found.

Requires: DYLD_LIBRARY_PATH pointing at libhidapi (see venv/bin/activate).
"""
import time

import hid

from app_switcher import AppSwitcher
from buttons import ButtonState
from gesture import GestureState
from hid_protocol import ConsumerReport, DigitizerReport, find_path, parse_report
from logging_utils import DEBUG, log
from profiles import ActionRegistry
from system_events import move_mouse_by

RECONNECT_POLL_SEC = 2.0


def run(cursor=False):
    app_switcher = AppSwitcher()
    action_registry = ActionRegistry(app_switcher)
    gesture = GestureState(action_registry, app_switcher)
    buttons = ButtonState(action_registry)
    consumer_buttons = 0

    while True:
        path = find_path()
        if path is None:
            log("Ring not found; waiting...")
            time.sleep(RECONNECT_POLL_SEC)
            continue

        try:
            device = hid.Device(path=path)
        except Exception as e:
            log(f"Failed to open {path}: {e}; retrying...")
            time.sleep(RECONNECT_POLL_SEC)
            continue

        log(f"Connected to ring at {path}")
        previous_position = None
        try:
            while True:
                data = device.read(64, timeout=50)
                if cursor:
                    if data:
                        previous_position = update_cursor(parse_report(data), previous_position)
                    continue
                gesture.check_pending_tap()
                if DEBUG and (gesture.touching or data):
                    log(f"tick touching={gesture.touching} mode={gesture.mode} "
                        f"drift={gesture.max_drift} data={data.hex() if data else None}")
                if not data:
                    continue

                report = parse_report(data)
                if isinstance(report, DigitizerReport):
                    if report.touching:
                        gesture.on_touch_move(report.x, report.y)
                    else:
                        gesture.on_touch_up()

                elif isinstance(report, ConsumerReport):
                    pressed = report.buttons & ~consumer_buttons
                    log(f"Consumer report new_buttons={report.buttons:#04x} "
                        f"pressed_edge={pressed:#04x}")
                    if pressed & 0x01:
                        buttons.on_o_press()
                    if pressed & 0x08:
                        buttons.on_ii_press()
                    consumer_buttons = report.buttons

        except Exception as e:
            log(f"Read loop error: {e}; reconnecting...")
        finally:
            try:
                device.close()
            except Exception:
                pass
        time.sleep(RECONNECT_POLL_SEC)


def update_cursor(report, previous_position):
    if not isinstance(report, DigitizerReport):
        return previous_position
    if not report.touching:
        return None

    position = (report.x, report.y)
    if previous_position is not None:
        dx = report.x - previous_position[0]
        dy = report.y - previous_position[1]
        if dx or dy:
            if DEBUG:
                log(f"Cursor movement dx={dx} dy={dy}")
            move_mouse_by(dx, dy)
    return position
